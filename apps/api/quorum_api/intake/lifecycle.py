from __future__ import annotations

from datetime import datetime, timedelta

from quorum_contracts.intake import PriorityLevel, TicketLifecycleStatus

from quorum_api.config import settings

VALID_LIFECYCLE_TRANSITIONS: dict[TicketLifecycleStatus, set[TicketLifecycleStatus]] = {
    "RECEIVED": {"IDENTITY_REQUIRED", "AWAITING_CUSTOMER", "INVESTIGATING", "ESCALATED"},
    "IDENTITY_REQUIRED": {"AWAITING_CUSTOMER", "INVESTIGATING", "ESCALATED", "RESOLVED"},
    "AWAITING_CUSTOMER": {"IDENTITY_REQUIRED", "INVESTIGATING", "ESCALATED", "RESOLVED"},
    "INVESTIGATING": {
        "IDENTITY_REQUIRED",
        "AWAITING_CUSTOMER",
        "AWAITING_APPROVAL",
        "EXECUTING",
        "ESCALATED",
        "RESOLVED",
    },
    "AWAITING_APPROVAL": {"INVESTIGATING", "EXECUTING", "ESCALATED", "RESOLVED"},
    "EXECUTING": {"VERIFYING", "INVESTIGATING", "ESCALATED"},
    "VERIFYING": {"RESOLVED", "INVESTIGATING", "ESCALATED"},
    "ESCALATED": {"INVESTIGATING", "AWAITING_CUSTOMER", "AWAITING_APPROVAL", "RESOLVED"},
    "RESOLVED": {"REOPENED"},
    "REOPENED": {"IDENTITY_REQUIRED", "AWAITING_CUSTOMER", "INVESTIGATING", "ESCALATED"},
}


def compute_sla_deadlines(priority: PriorityLevel, created_at: datetime) -> tuple[datetime, datetime]:
    """Compute first-response and resolution SLA deadlines from ticket priority."""
    first_response_due = created_at + timedelta(minutes=settings.quorum_sla_first_response_minutes)
    hours_by_priority = {
        "P1": settings.quorum_sla_p1_hours,
        "P2": settings.quorum_sla_p2_hours,
        "P3": settings.quorum_sla_p3_hours,
        "P4": settings.quorum_sla_p4_hours,
    }
    resolution_due = created_at + timedelta(hours=hours_by_priority[priority])
    return first_response_due, resolution_due
