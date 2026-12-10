from __future__ import annotations

from typing import Any, TypedDict


class QuorumState(TypedDict, total=False):
    case_id: str
    ticket_id: str
    thread_id: str
    channel: str
    sender_email: str | None
    sender_phone: str | None
    customer_name: str | None
    subject: str
    raw_message: str
    attachments: list[str]
    new_shipping_address: str | None

    # Intake & duplicate linking
    normalized: dict[str, Any]
    is_duplicate_merged: bool
    missing_fields: list[str]
    pending_question: str | None

    # Classifier & Planner
    classification: dict[str, Any]
    plan: list[str]
    prompt_injection_detected: bool

    # Retrieval
    verified_facts: dict[str, Any]
    identity_verified: bool
    otp_required: bool
    otp_verified: bool
    otp_challenge_sent: str | None
    fraud_flagged: bool

    # Policy Verifier
    policy_decision: dict[str, Any]

    # Executor & Verifier
    before_snapshot: dict[str, Any]
    expected_post_condition: dict[str, Any]
    action_result: dict[str, Any]
    after_snapshot: dict[str, Any]
    state_diff: dict[str, Any]
    verification_passed: bool
    replan_count: int

    # Human Approval (T2)
    approval_id: str | None
    approval_token: str | None
    approval_decision: str | None
    approver_1: str | None
    approver_2: str | None

    # Outcome & Output
    status: str
    customer_reply: str
    receipt_id: str | None
    audit_head_hash: str | None

    # Telemetry
    agent_handoffs: list[dict[str, Any]]
    tool_calls: list[dict[str, Any]]
    events: list[dict[str, Any]]
