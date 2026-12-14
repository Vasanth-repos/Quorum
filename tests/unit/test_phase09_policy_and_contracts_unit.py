from __future__ import annotations

from datetime import timedelta

import pytest
from pydantic import ValidationError
from quorum_contracts import (
    CarrierOpenInvestigationArgs,
    CRMAccountUpdateArgs,
    PolicyEvaluateRequest,
)

from policies.loader import PolicyPackSchema, PolicyRuleSchema
from quorum_api.db import utcnow
from quorum_api.policy.evaluator import evaluate_policy_deterministic


def test_expired_policy_pack_fails_closed():
    now = utcnow()
    expired_pack = PolicyPackSchema(
        policy_pack="quorum-expired-test",
        version="2025.01-expired",
        effective_from=now - timedelta(days=30),
        expires_at=now - timedelta(hours=1),
        rules=[
            PolicyRuleSchema(
                id="§4.2-damaged-product-replacement",
                title="Damaged Replacement",
                clause="§4.2",
                applies_to="damaged_item",
                eligible_when=["identity_verified == true"],
                tier={"T1_always": True},
                action="create_replacement_request",
                reversible=True,
            )
        ],
    )
    dec, _, _ = evaluate_policy_deterministic(
        tenant_id="sandbox-default",
        request=PolicyEvaluateRequest(
            case_id="CASE-EXP-POLICY",
            intent_category="damaged_item",
            proposed_action="create_replacement_request",
            facts={"identity_verified": True, "evidence_status": "COMPLETE"},
        ),
        pack=expired_pack,
        now=now,
    )
    assert dec.decision == "DENY"
    assert dec.rule_id == "policy-pack-expired"
    assert dec.clause_ids == ["§0.0-policy-expired"]
    assert dec.risk_tier == "T2"


def test_mcp_phase09_strict_schemas_reject_secrets_and_extra_fields():
    ok_inv = CarrierOpenInvestigationArgs.model_validate(
        {
            "order_id": "#8846",
            "tracking_id": "TRK-8846",
            "ticket_id": "TKT-8846",
            "reason": "Stalled parcel investigation under §2.3",
        }
    )
    assert ok_inv.order_id == "#8846"

    with pytest.raises(ValidationError):
        CarrierOpenInvestigationArgs.model_validate(
            {
                "order_id": "#8846",
                "ticket_id": "TKT-8846",
                "reason": "Stalled parcel",
                "sql_override": "DROP TABLE",
            }
        )

    ok_crm = CRMAccountUpdateArgs.model_validate(
        {
            "customer_id": "CUST-1002",
            "ticket_id": "TKT-ACC-1",
            "operation": "unlock_account",
            "reason": "Authorized unlock after OTP verification",
        }
    )
    assert ok_crm.operation == "unlock_account"

    with pytest.raises(ValidationError):
        CRMAccountUpdateArgs.model_validate(
            {
                "customer_id": "CUST-1002",
                "ticket_id": "TKT-ACC-1",
                "operation": "unlock_account",
                "reason": "Set password=1234 and otp=9999",
            }
        )
