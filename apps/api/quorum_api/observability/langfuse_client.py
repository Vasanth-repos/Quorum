from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from quorum_contracts import LangfuseTraceSummaryOut, TelemetryPurgeOut
from sqlalchemy.orm import Session

from quorum_api.config import settings
from quorum_api.db import SystemEventRecord
from quorum_api.observability_db import TelemetryTraceRecord, TenantModelUsageRecord
from quorum_api.security.pii import redact_pii_dict, redact_pii_text

logger = logging.getLogger("quorum.observability.langfuse")


def _truncate_redacted(text: str, max_len: int = 240) -> str:
    redacted = redact_pii_text(text or "")
    return redacted[:max_len]


def _should_sample(correlation_id: str) -> bool:
    rate = float(settings.quorum_langfuse_sample_rate)
    if rate >= 1.0:
        return True
    if rate <= 0.0:
        return False
    digest = hashlib.sha256(correlation_id.encode("utf-8")).digest()
    fraction = int.from_bytes(digest[:4], "big") / float(0xFFFFFFFF)
    return fraction <= rate


def record_agent_trace(
    db: Session | None,
    *,
    correlation_id: str,
    tenant_id: str,
    agent_name: str,
    model_id: str,
    status: str,
    latency_ms: float,
    tokens_used: int,
    cost_usd: float,
    case_id: str | None = None,
    workflow_id: str | None = None,
    input_payload: Any = "",
    output_payload: Any = "",
) -> LangfuseTraceSummaryOut:
    """
    Create a privacy-redacted trace record for Langfuse + persistent audit trail.

    - Runs Presidio + regex PII/secret redaction BEFORE building payload previews or sending externally.
    - Never forwards raw OTPs, passwords, HMAC tokens, or unredacted customer PII.
    - Uses Langfuse's `/api/public/ingestion` batch API over httpx when configured & enabled.
    """
    trace_id = f"TRC-{uuid.uuid4().hex[:12].upper()}"
    now = datetime.now(timezone.utc)
    sampled = _should_sample(correlation_id)

    in_preview = (
        _truncate_redacted(str(redact_pii_dict(input_payload)))
        if isinstance(input_payload, dict)
        else _truncate_redacted(str(input_payload))
    )
    out_preview = (
        _truncate_redacted(str(redact_pii_dict(output_payload)))
        if isinstance(output_payload, dict)
        else _truncate_redacted(str(output_payload))
    )

    exported = False
    if (
        sampled
        and settings.quorum_langfuse_enabled
        and settings.quorum_langfuse_public_key.strip()
        and settings.quorum_langfuse_secret_key.strip()
    ):
        exported = _post_langfuse_ingestion(
            trace_id=trace_id,
            correlation_id=correlation_id,
            tenant_id=tenant_id,
            case_id=case_id,
            workflow_id=workflow_id,
            agent_name=agent_name,
            model_id=model_id,
            status=status,
            latency_ms=latency_ms,
            tokens_used=tokens_used,
            cost_usd=cost_usd,
            in_preview=in_preview,
            out_preview=out_preview,
            timestamp=now,
        )

    if db is not None:
        db.add(
            TelemetryTraceRecord(
                trace_id=trace_id,
                correlation_id=correlation_id,
                tenant_id=tenant_id,
                case_id=case_id,
                workflow_id=workflow_id,
                agent_name=agent_name,
                model_id=model_id,
                status=status,
                latency_ms=round(latency_ms, 2),
                tokens_used=tokens_used,
                cost_usd=round(cost_usd, 6),
                sampled_for_export=sampled,
                exported=exported,
                redacted_input_preview=in_preview,
                redacted_output_preview=out_preview,
                created_at=now,
            )
        )
        db.flush()

    return LangfuseTraceSummaryOut(
        trace_id=trace_id,
        correlation_id=correlation_id,
        tenant_id=tenant_id,
        case_id=case_id,
        workflow_id=workflow_id,
        agent_name=agent_name,
        model_id=model_id,
        status=status,
        latency_ms=round(latency_ms, 2),
        tokens_used=tokens_used,
        cost_usd=round(cost_usd, 6),
        sampled_for_export=sampled,
        exported=exported,
        redacted_input_preview=in_preview,
        redacted_output_preview=out_preview,
        created_at=now,
    )


def _post_langfuse_ingestion(
    *,
    trace_id: str,
    correlation_id: str,
    tenant_id: str,
    case_id: str | None,
    workflow_id: str | None,
    agent_name: str,
    model_id: str,
    status: str,
    latency_ms: float,
    tokens_used: int,
    cost_usd: float,
    in_preview: str,
    out_preview: str,
    timestamp: datetime,
) -> bool:
    host = settings.quorum_langfuse_host.rstrip("/")
    url = f"{host}/api/public/ingestion"
    ts_iso = timestamp.isoformat()
    payload = {
        "batch": [
            {
                "id": f"evt-{uuid.uuid4().hex[:12]}",
                "type": "trace-create",
                "timestamp": ts_iso,
                "body": {
                    "id": trace_id,
                    "name": f"quorum.{agent_name}",
                    "sessionId": workflow_id or case_id,
                    "metadata": {
                        "correlation_id": correlation_id,
                        "tenant_id": tenant_id,
                        "status": status,
                    },
                    "input": in_preview,
                    "output": out_preview,
                },
            },
            {
                "id": f"evt-{uuid.uuid4().hex[:12]}",
                "type": "generation-create",
                "timestamp": ts_iso,
                "body": {
                    "id": f"gen-{uuid.uuid4().hex[:12]}",
                    "traceId": trace_id,
                    "name": agent_name,
                    "model": model_id,
                    "startTime": ts_iso,
                    "endTime": (timestamp + timedelta(milliseconds=latency_ms)).isoformat(),
                    "usage": {"totalTokens": tokens_used, "totalCost": cost_usd},
                    "input": in_preview,
                    "output": out_preview,
                },
            },
        ]
    }
    try:
        with httpx.Client(timeout=2.5) as client:
            resp = client.post(
                url,
                json=payload,
                auth=(settings.quorum_langfuse_public_key, settings.quorum_langfuse_secret_key),
                headers={"X-Correlation-ID": correlation_id},
            )
        return 200 <= resp.status_code < 300
    except Exception as exc:
        logger.warning("Langfuse export deferred/failed safely: %s", exc)
        return False


def purge_expired_telemetry(
    db: Session,
    *,
    retention_days: int | None = None,
) -> TelemetryPurgeOut:
    """Enforce configurable telemetry retention policy without touching immutable audit_chain."""
    days = retention_days if retention_days is not None else int(settings.quorum_telemetry_retention_days)
    days = max(1, days)
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    cutoff_date_str = cutoff.date().isoformat()

    purged_traces = (
        db.query(TelemetryTraceRecord)
        .filter(TelemetryTraceRecord.created_at < cutoff)
        .delete(synchronize_session=False)
    )
    purged_usage = (
        db.query(TenantModelUsageRecord)
        .filter(TenantModelUsageRecord.window_date < cutoff_date_str)
        .delete(synchronize_session=False)
    )
    purged_events = (
        db.query(SystemEventRecord)
        .filter(SystemEventRecord.created_at < cutoff)
        .delete(synchronize_session=False)
    )
    db.commit()
    return TelemetryPurgeOut(
        retention_days=days,
        cutoff_iso=cutoff.isoformat(),
        purged_traces=int(purged_traces or 0),
        purged_usage_rows=int(purged_usage or 0),
        purged_system_events=int(purged_events or 0),
    )
