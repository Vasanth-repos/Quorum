from __future__ import annotations

import uuid
from datetime import datetime, timezone

from quorum_contracts import TenantBudgetStatusOut
from sqlalchemy.orm import Session

from quorum_api.config import settings
from quorum_api.observability_db import TenantModelBudgetRecord, TenantModelUsageRecord
from quorum_api.recovery_db import OperationalAlertRecord


def _today_key() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def estimate_tokens_cost_usd(model_id: str, tokens_used: int) -> float:
    if tokens_used <= 0:
        return 0.0
    lower = model_id.lower()
    rate_per_1k = 0.0035 if "pro" in lower else 0.00055
    return round((tokens_used / 1000.0) * rate_per_1k, 6)


def get_tenant_budget_limits(db: Session, tenant_id: str) -> tuple[int, float]:
    cfg = db.query(TenantModelBudgetRecord).filter(TenantModelBudgetRecord.tenant_id == tenant_id).first()
    if cfg is not None:
        return int(cfg.daily_token_limit), float(cfg.daily_cost_limit_usd)
    return (
        int(settings.quorum_tenant_daily_token_budget),
        float(settings.quorum_tenant_daily_cost_budget_usd),
    )


def set_tenant_budget_limits(
    db: Session,
    *,
    tenant_id: str,
    token_limit: int,
    cost_limit_usd: float,
    updated_by: str,
) -> TenantBudgetStatusOut:
    cfg = db.query(TenantModelBudgetRecord).filter(TenantModelBudgetRecord.tenant_id == tenant_id).first()
    now = datetime.now(timezone.utc)
    if cfg is None:
        cfg = TenantModelBudgetRecord(
            tenant_id=tenant_id,
            daily_token_limit=token_limit,
            daily_cost_limit_usd=cost_limit_usd,
            updated_by=updated_by,
            updated_at=now,
        )
        db.add(cfg)
    else:
        cfg.daily_token_limit = token_limit
        cfg.daily_cost_limit_usd = cost_limit_usd
        cfg.updated_by = updated_by
        cfg.updated_at = now
    db.commit()
    return get_tenant_budget_status(db, tenant_id=tenant_id)


def get_tenant_budget_status(db: Session, *, tenant_id: str) -> TenantBudgetStatusOut:
    day = _today_key()
    token_limit, cost_limit = get_tenant_budget_limits(db, tenant_id)
    row = (
        db.query(TenantModelUsageRecord)
        .filter(
            TenantModelUsageRecord.tenant_id == tenant_id,
            TenantModelUsageRecord.window_date == day,
        )
        .first()
    )
    tokens_used = int(row.tokens_used) if row else 0
    cost_usd = float(row.cost_usd) if row else 0.0
    updated_at = row.updated_at if row else datetime.now(timezone.utc)
    tok_ratio = tokens_used / float(max(1, token_limit))
    cost_ratio = cost_usd / float(max(0.0001, cost_limit))
    ratio = round(max(tok_ratio, cost_ratio), 4)
    if ratio >= 1.0:
        status = "EXCEEDED"
    elif ratio >= float(settings.quorum_budget_alert_ratio):
        status = "WARNING"
    else:
        status = "OK"
    return TenantBudgetStatusOut(
        tenant_id=tenant_id,
        window_date=day,
        tokens_used=tokens_used,
        token_limit=token_limit,
        cost_usd=round(cost_usd, 6),
        cost_limit_usd=cost_limit,
        utilization_ratio=ratio,
        status=status,  # type: ignore[arg-type]
        updated_at=updated_at,
    )


def record_tenant_model_usage(
    db: Session,
    *,
    tenant_id: str,
    tokens_used: int,
    cost_usd: float,
) -> TenantBudgetStatusOut:
    day = _today_key()
    now = datetime.now(timezone.utc)
    row = (
        db.query(TenantModelUsageRecord)
        .filter(
            TenantModelUsageRecord.tenant_id == tenant_id,
            TenantModelUsageRecord.window_date == day,
        )
        .first()
    )
    if row is None:
        row = TenantModelUsageRecord(
            usage_id=f"USG-{uuid.uuid4().hex[:10].upper()}",
            tenant_id=tenant_id,
            window_date=day,
            tokens_used=max(0, tokens_used),
            cost_usd=max(0.0, cost_usd),
            request_count=1,
            alert_emitted=False,
            updated_at=now,
        )
        db.add(row)
    else:
        row.tokens_used += max(0, tokens_used)
        row.cost_usd = round(row.cost_usd + max(0.0, cost_usd), 6)
        row.request_count += 1
        row.updated_at = now
    db.flush()

    status_out = get_tenant_budget_status(db, tenant_id=tenant_id)
    if status_out.status in ("WARNING", "EXCEEDED") and not row.alert_emitted:
        row.alert_emitted = True
        db.add(
            OperationalAlertRecord(
                alert_id=f"ALR-{uuid.uuid4().hex[:10].upper()}",
                tenant_id=tenant_id,
                severity="CRITICAL" if status_out.status == "EXCEEDED" else "WARN",
                component="model_budget",
                alert_type="MODEL_BUDGET_EXCEEDED"
                if status_out.status == "EXCEEDED"
                else "MODEL_BUDGET_WARNING",
                message=(
                    f"Tenant '{tenant_id}' model budget {status_out.status}: "
                    f"{status_out.tokens_used}/{status_out.token_limit} tokens, "
                    f"${status_out.cost_usd:.4f}/${status_out.cost_limit_usd:.2f}"
                ),
                metadata_json={
                    "window_date": day,
                    "utilization_ratio": status_out.utilization_ratio,
                },
                acknowledged=False,
                created_at=now,
            )
        )
    db.flush()
    return status_out
