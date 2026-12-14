from __future__ import annotations

import hashlib
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy.orm import sessionmaker

from quorum_api import db as api_db
from quorum_api.config import settings
from quorum_api.ledger_db import AuditChainCheckpointRecord, AuditChainEntryRecord
from quorum_api.sandbox_db import SandboxOMSReplacement
from quorum_api.sandbox_seed import seed_sandbox_data
from quorum_api.security.rbac import Principal
from quorum_api.security.seed import seed_security_directory
from quorum_api.verification import (
    append_ledger_entry,
    build_expected_postconditions,
    canonical_json,
    create_signed_checkpoint,
    redact_state_for_receipt,
    run_independent_verification,
    verify_ledger_integrity,
)
from quorum_api.verification.ledger import compute_entry_hash


def _setup_temp_db(tmp_path: Path):
    old_url = settings.quorum_database_url
    old_anchor = settings.quorum_audit_anchor_path
    old_interval = settings.quorum_audit_checkpoint_interval
    db_path = tmp_path / "phase10_unit.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    settings.quorum_database_url = db_url
    settings.quorum_audit_anchor_path = str(tmp_path / "audit_anchors.ndjson")
    settings.quorum_audit_checkpoint_interval = 3

    alembic_ini = Path(__file__).resolve().parents[2] / "apps" / "api" / "alembic.ini"
    command.upgrade(Config(str(alembic_ini)), "head")
    eng = api_db.create_db_engine(db_url)
    sf = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    return sf, eng, old_url, old_anchor, old_interval


def test_ledger_hash_chain_checkpoint_tamper_detection_and_limitations(tmp_path: Path):
    sf, eng, old_url, old_anchor, old_interval = _setup_temp_db(tmp_path)
    try:
        with sf() as s:
            for i in range(4):
                append_ledger_entry(
                    s,
                    tenant_id="sandbox-default",
                    case_id=f"CASE-L-{i}",
                    workflow_id=f"WF-L-{i}",
                    event_type="PROOF_RECEIPT_ISSUED",
                    actor_user_id="USR-AGENT-1",
                    actor_role="support_agent",
                    payload={"step": i, "email": "priya.nair@example.invalid"},
                )
            chk = create_signed_checkpoint(s, tenant_id="sandbox-default")
            assert chk is not None
            assert Path(settings.quorum_audit_anchor_path).exists()
            s.commit()

            # Baseline integrity is valid
            ok = verify_ledger_integrity(s, tenant_id="sandbox-default")
            assert ok["valid"] is True
            assert ok["checked_entries"] == 4
            assert ok["checked_checkpoints"] >= 1

            # Tamper scenario 1: Modify payload in place
            first_row = (
                s.query(AuditChainEntryRecord)
                .filter(AuditChainEntryRecord.tenant_id == "sandbox-default")
                .order_by(AuditChainEntryRecord.seq_id.asc())
                .first()
            )
            assert first_row is not None
            first_row.payload_redacted_json = {"step": 999, "tampered": True}
            s.commit()
            tamper1 = verify_ledger_integrity(s, tenant_id="sandbox-default")
            assert tamper1["valid"] is False
            assert tamper1["broken_at_seq_id"] == first_row.seq_id

            # Tamper scenario 2: Even if DBA recomputes all downstream hashes in SQL,
            # the separately signed checkpoint head_hash catches the database chain rewrite!
            rows = (
                s.query(AuditChainEntryRecord)
                .filter(AuditChainEntryRecord.tenant_id == "sandbox-default")
                .order_by(AuditChainEntryRecord.seq_id.asc())
                .all()
            )
            prev = "0" * 64
            for r in rows:
                r.canonical_payload_sha256 = hashlib.sha256(
                    canonical_json(r.payload_redacted_json).encode("utf-8")
                ).hexdigest()
                r.prev_hash = prev
                r.entry_hash = compute_entry_hash(
                    prev_hash=prev,
                    tenant_id=r.tenant_id,
                    entry_id=r.entry_id,
                    case_id=r.case_id,
                    event_type=r.event_type,
                    ts_iso=r.created_at_iso,
                    canonical_payload_sha256=r.canonical_payload_sha256,
                )
                prev = r.entry_hash
            s.commit()
            tamper2 = verify_ledger_integrity(s, tenant_id="sandbox-default")
            assert tamper2["valid"] is False
            assert "checkpoint" in (tamper2["reason"] or "").lower()

            # Tamper scenario 3: Invalid checkpoint HMAC signature detected
            chk_row = s.query(AuditChainCheckpointRecord).first()
            assert chk_row is not None
            chk_row.checkpoint_hmac = "0" * 64
            s.commit()
            tamper3 = verify_ledger_integrity(s, tenant_id="sandbox-default")
            assert tamper3["valid"] is False
            assert "hmac" in (tamper3["reason"] or "").lower()
    finally:
        eng.dispose()
        settings.quorum_database_url = old_url
        settings.quorum_audit_anchor_path = old_anchor
        settings.quorum_audit_checkpoint_interval = old_interval


def test_expected_postconditions_redaction_and_safe_compensation(tmp_path: Path):
    redacted = redact_state_for_receipt(
        {
            "order_id": "#8841",
            "shipping_address": "42 Private Street, Bengaluru",
            "credential_token": "tok_secret_123",
            "replacement_count": 1,
        }
    )
    assert redacted["shipping_address"] == "[REDACTED]"
    assert redacted["credential_token"] == "[REDACTED]"
    assert redacted["order_id"] == "#8841"

    exp = build_expected_postconditions(
        action="create_replacement_request",
        before_snapshot={"replacement_count": 0},
        order_id="#8842",
        sku="SKU-HUB-USBC",
        new_shipping_address=None,
        account_operation=None,
    )
    assert exp["replacement_status"] == "CREATED"
    assert exp["min_replacement_count"] == 1

    # Safe compensation cancels mismatched non-dispatched replacement record
    sf, eng, old_url, old_anchor, old_interval = _setup_temp_db(tmp_path)
    try:
        with sf() as s:
            seed_security_directory(s)
            seed_sandbox_data(s)
            s.add(
                SandboxOMSReplacement(
                    replacement_id="REP-WRONG-SKU",
                    tenant_id="sandbox-default",
                    order_id="#8842",
                    ticket_id="TKT-COMP-1",
                    customer_id="CUST-1002",
                    sku="SKU-KEY-MECH",
                    quantity=1,
                    reason="Wrong SKU inserted",
                    status="CREATED",
                    tracking_id="TRK-COMP-1",
                    idempotency_key="idem-comp-1",
                    version=1,
                )
            )
            s.commit()

            principal = Principal(
                user_id="USR-AGENT-1",
                subject="sub-agent-1",
                tenant_id="sandbox-default",
                role="support_agent",
                email="agent1@quorum.local",
                customer_id=None,
                permissions=frozenset({"oms:read", "oms:write_replacement", "mcp:read", "mcp:invoke"}),
                auth_method="oidc_jwt",
            )
            eval_res, _calls = run_independent_verification(
                s,
                principal=principal,
                case_id="CASE-COMP-1",
                workflow_id="WF-COMP-1",
                order_id="#8842",
                customer_id="CUST-1002",
                action="create_replacement_request",
                intent="damaged_item",
                before_snapshot={"replacement_count": 0},
                expected_postconditions=exp,
                operation_results=[{"operation_id": "OP-1", "status": "SUCCEEDED"}],
                unresolved_dependencies=[],
                new_shipping_address=None,
                adapter_supports_reversal=True,
                force_verification_mismatch=False,
                simulate_eventual_consistency_polls=0,
                simulate_http_200_missing_record=False,
                simulate_unknown_external_outcome=False,
                tool_calls_used=1,
                tool_call_budget=10,
            )
            assert eval_res.matched is False
            assert eval_res.outcome == "STATE_MISMATCH"
            assert eval_res.compensation["status"] == "COMPENSATED"
            cancelled = (
                s.query(SandboxOMSReplacement)
                .filter(SandboxOMSReplacement.replacement_id == "REP-WRONG-SKU")
                .first()
            )
            assert cancelled is not None and cancelled.status == "CANCELLED"
    finally:
        eng.dispose()
        settings.quorum_database_url = old_url
        settings.quorum_audit_anchor_path = old_anchor
        settings.quorum_audit_checkpoint_interval = old_interval
