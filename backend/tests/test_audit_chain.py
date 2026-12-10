from app.db.models import AuditChainEntry
from app.db.session import session_scope
from app.services.audit import append_audit_entry, verify_audit_chain, write_resolution_proof_receipt


def test_audit_hash_chain_and_tamper_detection(client):
    with session_scope() as db:
        append_audit_entry(db, case_id="T-AUDIT-1", entry_type="POLICY_DECISION", payload={"clause": "§4.2"})
        receipt = write_resolution_proof_receipt(
            db,
            case_id="T-AUDIT-1",
            ticket_id="T-AUDIT-1",
            request_summary={"channel": "web_form"},
            verified_facts={"order_id": "#8842"},
            policy_decision={"clause_id": "§4.2"},
            agent_handoffs=[{"agent": "verifier"}],
            approval=None,
            tool_calls=[{"tool": "oms_create_replacement_request"}],
            state_diff={"replacement_exists": {"before": False, "after": True}},
        )
        assert receipt.receipt_id.startswith("RCP-")
        ok = verify_audit_chain(db)
        assert ok["valid"] is True

        # Simulate tampering with a historical entry payload
        entry = db.query(AuditChainEntry).filter(AuditChainEntry.case_id == "T-AUDIT-1").first()
        assert entry is not None
        tampered = dict(entry.payload)
        tampered["clause"] = "TAMPERED"
        entry.payload = tampered
        db.flush()

        broken = verify_audit_chain(db)
        assert broken["valid"] is False
        assert "tampering" in broken["reason"]

        # Restore original value so subsequent tests see a valid audit chain
        restored = dict(entry.payload)
        restored["clause"] = "§4.2"
        entry.payload = restored
        db.flush()
        assert verify_audit_chain(db)["valid"] is True
