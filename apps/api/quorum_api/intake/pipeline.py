from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timezone

from fastapi import HTTPException, status
from quorum_contracts.intake import (
    AttachmentReference,
    CanonicalInboundMessage,
    ClassifierAgentOutput,
    CustomerFollowUpMessageRequest,
    DuplicateCandidateOut,
    DuplicateEvaluationResult,
    DuplicateReviewDecisionRequest,
    IntakeAgentOutput,
    IntakeChannel,
    LifecycleEventOut,
    OmnichannelIngestResponse,
    OmnichannelTicketOut,
    TicketChannelMessageOut,
    TicketLifecycleStatus,
    TicketLifecycleTransitionRequest,
)
from sqlalchemy import update
from sqlalchemy.orm import Session

from quorum_api.db import utcnow
from quorum_api.intake.classifier_agent import run_classifier_agent
from quorum_api.intake.duplicate_detector import evaluate_duplicate_candidate
from quorum_api.intake.intake_agent import hash_sender_ref, normalize_order_id, run_intake_agent
from quorum_api.intake.lifecycle import VALID_LIFECYCLE_TRANSITIONS, compute_sla_deadlines
from quorum_api.intake_db import (
    DuplicateCandidateRecord,
    InboundMessageRecord,
    IntakeTicketRecord,
    TicketLifecycleEventRecord,
)
from quorum_api.security.audit import record_security_event
from quorum_api.security.pii import redact_pii_text
from quorum_api.security.rbac import Principal


def _to_ticket_out(db: Session, ticket: IntakeTicketRecord) -> OmnichannelTicketOut:
    msgs = (
        db.query(InboundMessageRecord)
        .filter(
            InboundMessageRecord.tenant_id == ticket.tenant_id,
            InboundMessageRecord.ticket_id == ticket.ticket_id,
        )
        .order_by(InboundMessageRecord.received_at.asc(), InboundMessageRecord.created_at.asc())
        .all()
    )
    events = (
        db.query(TicketLifecycleEventRecord)
        .filter(
            TicketLifecycleEventRecord.tenant_id == ticket.tenant_id,
            TicketLifecycleEventRecord.ticket_id == ticket.ticket_id,
        )
        .order_by(TicketLifecycleEventRecord.occurred_at.asc())
        .all()
    )
    return OmnichannelTicketOut(
        ticket_id=ticket.ticket_id,
        tenant_id=ticket.tenant_id,
        master_ticket_id=ticket.master_ticket_id,
        customer_id=ticket.customer_id,
        identity_verified=ticket.identity_verified,
        order_id=ticket.order_id,
        primary_channel=ticket.primary_channel,  # type: ignore[arg-type]
        linked_channels=list(ticket.linked_channels_json or []),  # type: ignore[arg-type]
        linked_ticket_ids=list(ticket.linked_ticket_ids_json or []),
        subject=ticket.subject,
        status=ticket.status,  # type: ignore[arg-type]
        priority=ticket.priority,  # type: ignore[arg-type]
        urgency=ticket.urgency,  # type: ignore[arg-type]
        primary_intent=ticket.primary_intent,  # type: ignore[arg-type]
        secondary_intents=list(ticket.secondary_intents_json or []),  # type: ignore[arg-type]
        is_multi_intent=ticket.is_multi_intent,
        confidence=ticket.confidence,
        risk_indicators=list(ticket.risk_indicators_json or []),
        prompt_injection_detected=ticket.prompt_injection_detected,
        clarification_needed=ticket.clarification_needed,
        clarification_question=ticket.clarification_question,
        duplicate_review_status=ticket.duplicate_review_status,  # type: ignore[arg-type]
        sla_first_response_due_at=ticket.sla_first_response_due_at,
        sla_first_responded_at=ticket.sla_first_responded_at,
        sla_resolution_due_at=ticket.sla_resolution_due_at,
        resolved_at=ticket.resolved_at,
        escalated_at=ticket.escalated_at,
        reopened_at=ticket.reopened_at,
        version=ticket.version,
        created_at=ticket.created_at,
        updated_at=ticket.updated_at,
        messages=[
            TicketChannelMessageOut(
                message_id=m.message_id,
                channel=m.channel,  # type: ignore[arg-type]
                external_message_id=m.external_message_id,
                conversation_ref=m.conversation_ref,
                sender_ref_redacted=m.sender_ref_redacted,
                sender_type=m.sender_type,  # type: ignore[arg-type]
                redacted_text=m.redacted_text,
                attachment_refs=[AttachmentReference(**a) for a in (m.attachment_refs_json or [])],
                received_at=m.received_at,
            )
            for m in msgs
        ],
        lifecycle_history=[
            LifecycleEventOut(
                event_id=e.event_id,
                from_status=e.from_status,  # type: ignore[arg-type]
                to_status=e.to_status,  # type: ignore[arg-type]
                actor_user_id=e.actor_user_id,
                actor_role=e.actor_role,
                reason=e.reason,
                occurred_at=e.occurred_at,
            )
            for e in events
        ],
    )


def _to_candidate_out(row: DuplicateCandidateRecord) -> DuplicateCandidateOut:
    return DuplicateCandidateOut(
        candidate_id=row.candidate_id,
        tenant_id=row.tenant_id,
        source_ticket_id=row.source_ticket_id,
        target_master_ticket_id=row.target_master_ticket_id,
        same_verified_customer=row.same_verified_customer,
        matched_order_id=row.matched_order_id,
        similarity_score=row.similarity_score,
        deterministic_match=row.deterministic_match,
        action=row.action,  # type: ignore[arg-type]
        review_status=row.review_status,  # type: ignore[arg-type]
        reason=row.reason,
        reviewed_by=row.reviewed_by,
        reviewed_at=row.reviewed_at,
        created_at=row.created_at,
    )


def _append_lifecycle_event(
    db: Session,
    *,
    tenant_id: str,
    ticket_id: str,
    from_status: TicketLifecycleStatus | None,
    to_status: TicketLifecycleStatus,
    actor_user_id: str,
    actor_role: str,
    reason: str,
    occurred_at: datetime,
) -> None:
    db.add(
        TicketLifecycleEventRecord(
            event_id=f"LCE-{uuid.uuid4().hex[:12].upper()}",
            tenant_id=tenant_id,
            ticket_id=ticket_id,
            from_status=from_status,
            to_status=to_status,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            reason=reason[:500],
            occurred_at=occurred_at,
        )
    )


def ingest_canonical_message(
    db: Session,
    *,
    message: CanonicalInboundMessage,
    principal: Principal,
    is_otp_verified: bool = False,
) -> OmnichannelIngestResponse:
    """Ingest canonical omnichannel message, run Intake & Classifier agents, deduplicate, and persist lifecycle."""
    if message.tenant_id != principal.tenant_id:
        record_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            actor_role=principal.role,
            event_type="TENANT_ACCESS_DENIED",
            resource_type="omnichannel_intake",
            resource_id=message.external_message_id,
            outcome="DENIED",
            metadata={"requested_tenant": message.tenant_id},
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Cross-tenant ingestion denied")

    # External message idempotency check
    existing_msg = (
        db.query(InboundMessageRecord)
        .filter(
            InboundMessageRecord.tenant_id == principal.tenant_id,
            InboundMessageRecord.channel == message.channel,
            InboundMessageRecord.external_message_id == message.external_message_id,
        )
        .first()
    )
    if existing_msg is not None:
        existing_ticket = (
            db.query(IntakeTicketRecord)
            .filter(
                IntakeTicketRecord.tenant_id == principal.tenant_id,
                IntakeTicketRecord.ticket_id == existing_msg.ticket_id,
            )
            .first()
        )
        if existing_ticket is None:
            raise HTTPException(status_code=404, detail="Indexed ticket missing")
        return OmnichannelIngestResponse(
            canonical_message=message,
            intake=IntakeAgentOutput(**existing_ticket.intake_snapshot_json),
            classification=ClassifierAgentOutput(**existing_ticket.classification_snapshot_json),
            duplicate=DuplicateEvaluationResult(
                action="NONE",
                master_ticket_id=existing_ticket.master_ticket_id,
                reason="Idempotent duplicate external_message_id replay prevented.",
            ),
            ticket=_to_ticket_out(db, existing_ticket),
            deduplicated_external_message=True,
        )

    intake = run_intake_agent(
        db,
        message=message,
        authenticated_customer_id=principal.customer_id if principal.role == "customer" else None,
        authenticated_role=principal.role,
        is_otp_verified=is_otp_verified,
    )

    classification = run_classifier_agent(
        subject=intake.normalized_subject,
        redacted_text=intake.redacted_text,
        attachment_names=[a.filename for a in message.attachment_refs],
    )

    # Safe handling for unknown intent when not already waiting for identity verification
    clarification_needed = intake.clarification_needed
    clarification_question = intake.clarification_question
    missing_fields = list(intake.missing_fields)
    if (
        classification.primary_intent == "unknown"
        and not intake.identity_verification_required
        and not clarification_needed
    ):
        clarification_needed = True
        if "issue_details" not in missing_fields:
            missing_fields.append("issue_details")
        clarification_question = (
            "I want to make sure I route your request safely. Could you clarify what help you need "
            "(for example damaged item, order tracking, refund, account access, or troubleshooting) "
            "and share your order ID if relevant?"
        )
        intake = intake.model_copy(
            update={
                "missing_fields": missing_fields,
                "clarification_needed": True,
                "clarification_question": clarification_question,
            }
        )

    now = utcnow()
    msg_ts = message.timestamp
    if msg_ts.tzinfo is None:
        msg_ts = msg_ts.replace(tzinfo=timezone.utc)

    first_due, res_due = compute_sla_deadlines(classification.priority, now)

    target_status: TicketLifecycleStatus
    transition_reason: str
    escalated_at: datetime | None = None
    first_responded_at: datetime | None = None

    if classification.prompt_injection_detected or "safety_hazard" in classification.risk_indicators:
        target_status = "ESCALATED"
        escalated_at = now
        first_responded_at = now
        transition_reason = (
            "Untrusted content triggered security/safety firewall; escalated safely for human review."
        )
    elif intake.identity_verification_required:
        target_status = "IDENTITY_REQUIRED"
        first_responded_at = now
        transition_reason = intake.identity_verification_reason or "Customer identity verification required."
    elif clarification_needed:
        target_status = "AWAITING_CUSTOMER"
        first_responded_at = now
        transition_reason = (
            f"Targeted clarification requested ({', '.join(intake.missing_fields) or 'details'})."
        )
    else:
        target_status = "INVESTIGATING"
        first_responded_at = now
        transition_reason = f"Classified as {classification.primary_intent} ({classification.priority}) with verified context."

    new_ticket_id = f"TKT-OMNI-{uuid.uuid4().hex[:8].upper()}"
    dup = evaluate_duplicate_candidate(
        db,
        tenant_id=principal.tenant_id,
        current_ticket_id=new_ticket_id,
        verified_customer_id=intake.entities.verified_customer_id,
        order_id=intake.entities.order_id,
        primary_intent=classification.primary_intent,
        normalized_text=intake.redacted_text,
    )

    safe_subject = redact_pii_text(intake.normalized_subject)[:256]
    sender_redacted = redact_pii_text(message.sender_ref)[:200]
    msg_sha = hashlib.sha256(intake.normalized_text.encode("utf-8")).hexdigest()

    if dup.action == "AUTO_MERGE" and dup.master_ticket_id:
        master = (
            db.query(IntakeTicketRecord)
            .filter(
                IntakeTicketRecord.tenant_id == principal.tenant_id,
                IntakeTicketRecord.ticket_id == dup.master_ticket_id,
            )
            .first()
        )
        if master is None:
            raise HTTPException(status_code=500, detail="Matched master ticket disappeared")

        child = IntakeTicketRecord(
            ticket_id=new_ticket_id,
            tenant_id=principal.tenant_id,
            master_ticket_id=master.ticket_id,
            customer_id=intake.entities.verified_customer_id or intake.entities.customer_id_hint,
            identity_verified=not intake.identity_verification_required,
            order_id=intake.entities.order_id,
            primary_channel=message.channel,
            linked_channels_json=[message.channel],
            linked_ticket_ids_json=[],
            subject=safe_subject,
            status=master.status,
            priority=classification.priority,
            urgency=classification.urgency,
            primary_intent=classification.primary_intent,
            secondary_intents_json=list(classification.secondary_intents),
            is_multi_intent=classification.is_multi_intent,
            confidence=classification.confidence,
            risk_indicators_json=list(classification.risk_indicators),
            prompt_injection_detected=classification.prompt_injection_detected,
            clarification_needed=False,
            clarification_question=None,
            duplicate_review_status="MERGED",
            intake_snapshot_json=intake.model_dump(mode="json"),
            classification_snapshot_json=classification.model_dump(mode="json"),
            sla_first_response_due_at=first_due,
            sla_first_responded_at=now,
            sla_resolution_due_at=res_due,
            escalated_at=escalated_at,
            last_customer_activity_at=msg_ts,
            version=1,
            created_at=now,
            updated_at=now,
        )
        db.add(child)
        db.flush()

        # Preserve original message and channel metadata directly on the master ticket
        db.add(
            InboundMessageRecord(
                message_id=f"MSG-{uuid.uuid4().hex[:10].upper()}",
                tenant_id=principal.tenant_id,
                ticket_id=master.ticket_id,
                channel=message.channel,
                external_message_id=message.external_message_id,
                conversation_ref=message.conversation_ref,
                sender_ref_hash=hash_sender_ref(message.sender_ref),
                sender_ref_redacted=sender_redacted,
                sender_type="customer",
                redacted_text=intake.redacted_text,
                text_sha256=msg_sha,
                attachment_refs_json=[a.model_dump(mode="json") for a in message.attachment_refs],
                received_at=msg_ts,
                created_at=now,
            )
        )

        linked_channels = list(master.linked_channels_json or [])
        if message.channel not in linked_channels:
            linked_channels.append(message.channel)
        linked_ids = list(master.linked_ticket_ids_json or [])
        if new_ticket_id not in linked_ids:
            linked_ids.append(new_ticket_id)

        master.linked_channels_json = linked_channels
        master.linked_ticket_ids_json = linked_ids
        master.last_customer_activity_at = msg_ts
        if not master.order_id and intake.entities.order_id:
            master.order_id = intake.entities.order_id
        # Merge secondary intents if another issue emerged on second channel
        merged_sec = list(master.secondary_intents_json or [])
        if (
            classification.primary_intent != master.primary_intent
            and classification.primary_intent != "unknown"
            and classification.primary_intent not in merged_sec
        ):
            merged_sec.append(classification.primary_intent)
            master.secondary_intents_json = merged_sec
            master.is_multi_intent = True
        if classification.priority < master.priority:
            master.priority = classification.priority
        if classification.prompt_injection_detected and not master.prompt_injection_detected:
            master.prompt_injection_detected = True
            prev_status = master.status
            master.status = "ESCALATED"
            master.escalated_at = now
            _append_lifecycle_event(
                db,
                tenant_id=principal.tenant_id,
                ticket_id=master.ticket_id,
                from_status=prev_status,  # type: ignore[arg-type]
                to_status="ESCALATED",
                actor_user_id="system-firewall",
                actor_role="system",
                reason="Prompt injection detected on merged cross-channel message.",
                occurred_at=now,
            )
        else:
            _append_lifecycle_event(
                db,
                tenant_id=principal.tenant_id,
                ticket_id=master.ticket_id,
                from_status=master.status,  # type: ignore[arg-type]
                to_status=master.status,  # type: ignore[arg-type]
                actor_user_id="system-dedup",
                actor_role="system",
                reason=f"Cross-channel duplicate {new_ticket_id} ({message.channel}) merged: {dup.reason}",
                occurred_at=now,
            )
        master.version += 1
        master.updated_at = now

        cand_id = f"DUP-{uuid.uuid4().hex[:10].upper()}"
        db.add(
            DuplicateCandidateRecord(
                candidate_id=cand_id,
                tenant_id=principal.tenant_id,
                source_ticket_id=new_ticket_id,
                target_master_ticket_id=master.ticket_id,
                same_verified_customer=dup.same_verified_customer,
                matched_order_id=dup.matched_order_id,
                similarity_score=dup.similarity_score,
                deterministic_match=bool(dup.matched_order_id),
                action="AUTO_MERGE",
                review_status="MERGED",
                reason=dup.reason,
                reviewed_by="system-dedup",
                reviewed_at=now,
                created_at=now,
            )
        )
        record_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            actor_role=principal.role,
            event_type="OMNICHANNEL_DUPLICATE_MERGED",
            resource_type="intake_ticket",
            resource_id=master.ticket_id,
            outcome="ALLOWED",
            metadata={"child_ticket_id": new_ticket_id, "channel": message.channel},
        )
        db.commit()
        db.refresh(master)
        return OmnichannelIngestResponse(
            canonical_message=message,
            intake=intake,
            classification=classification,
            duplicate=dup.model_copy(update={"candidate_id": cand_id}),
            ticket=_to_ticket_out(db, master),
            deduplicated_external_message=False,
        )

    # Create standalone ticket (either NO_MATCH or UNCERTAIN_REVIEW)
    dup_review_status = "PENDING_HUMAN_REVIEW" if dup.action == "UNCERTAIN_REVIEW" else "NONE"
    ticket = IntakeTicketRecord(
        ticket_id=new_ticket_id,
        tenant_id=principal.tenant_id,
        master_ticket_id=None,
        customer_id=intake.entities.verified_customer_id or intake.entities.customer_id_hint,
        identity_verified=not intake.identity_verification_required,
        order_id=intake.entities.order_id,
        primary_channel=message.channel,
        linked_channels_json=[message.channel],
        linked_ticket_ids_json=[],
        subject=safe_subject,
        status=target_status,
        priority=classification.priority,
        urgency=classification.urgency,
        primary_intent=classification.primary_intent,
        secondary_intents_json=list(classification.secondary_intents),
        is_multi_intent=classification.is_multi_intent,
        confidence=classification.confidence,
        risk_indicators_json=list(classification.risk_indicators),
        prompt_injection_detected=classification.prompt_injection_detected,
        clarification_needed=clarification_needed,
        clarification_question=clarification_question,
        duplicate_review_status=dup_review_status,
        intake_snapshot_json=intake.model_dump(mode="json"),
        classification_snapshot_json=classification.model_dump(mode="json"),
        sla_first_response_due_at=first_due,
        sla_first_responded_at=first_responded_at,
        sla_resolution_due_at=res_due,
        escalated_at=escalated_at,
        last_customer_activity_at=msg_ts,
        version=1,
        created_at=now,
        updated_at=now,
    )
    db.add(ticket)
    db.flush()

    db.add(
        InboundMessageRecord(
            message_id=f"MSG-{uuid.uuid4().hex[:10].upper()}",
            tenant_id=principal.tenant_id,
            ticket_id=ticket.ticket_id,
            channel=message.channel,
            external_message_id=message.external_message_id,
            conversation_ref=message.conversation_ref,
            sender_ref_hash=hash_sender_ref(message.sender_ref),
            sender_ref_redacted=sender_redacted,
            sender_type="customer",
            redacted_text=intake.redacted_text,
            text_sha256=msg_sha,
            attachment_refs_json=[a.model_dump(mode="json") for a in message.attachment_refs],
            received_at=msg_ts,
            created_at=now,
        )
    )

    _append_lifecycle_event(
        db,
        tenant_id=principal.tenant_id,
        ticket_id=ticket.ticket_id,
        from_status=None,
        to_status="RECEIVED",
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        reason=f"Inbound {message.channel} message received ({message.external_message_id}).",
        occurred_at=now,
    )
    _append_lifecycle_event(
        db,
        tenant_id=principal.tenant_id,
        ticket_id=ticket.ticket_id,
        from_status="RECEIVED",
        to_status=target_status,
        actor_user_id="system-intake",
        actor_role="system",
        reason=transition_reason,
        occurred_at=now,
    )

    review_cand_id: str | None = None
    if dup.action == "UNCERTAIN_REVIEW" and dup.master_ticket_id:
        review_cand_id = f"DUP-{uuid.uuid4().hex[:10].upper()}"
        db.add(
            DuplicateCandidateRecord(
                candidate_id=review_cand_id,
                tenant_id=principal.tenant_id,
                source_ticket_id=ticket.ticket_id,
                target_master_ticket_id=dup.master_ticket_id,
                same_verified_customer=dup.same_verified_customer,
                matched_order_id=dup.matched_order_id,
                similarity_score=dup.similarity_score,
                deterministic_match=bool(dup.matched_order_id),
                action="UNCERTAIN_REVIEW",
                review_status="PENDING_HUMAN_REVIEW",
                reason=dup.reason,
                created_at=now,
            )
        )

    if classification.prompt_injection_detected:
        record_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            actor_role=principal.role,
            event_type="UNTRUSTED_PROMPT_INJECTION_FLAGGED",
            resource_type="intake_ticket",
            resource_id=ticket.ticket_id,
            outcome="ESCALATED",
            metadata={"risk_indicators": classification.risk_indicators},
        )

    db.commit()
    db.refresh(ticket)
    return OmnichannelIngestResponse(
        canonical_message=message,
        intake=intake,
        classification=classification,
        duplicate=dup.model_copy(update={"candidate_id": review_cand_id}),
        ticket=_to_ticket_out(db, ticket),
        deduplicated_external_message=False,
    )


def handle_customer_followup(
    db: Session,
    *,
    ticket_id: str,
    body: CustomerFollowUpMessageRequest,
    principal: Principal,
) -> OmnichannelTicketOut:
    """Process a customer reply to clarify missing info or reopen/continue a conversation."""
    ticket = (
        db.query(IntakeTicketRecord)
        .filter(
            IntakeTicketRecord.tenant_id == principal.tenant_id,
            IntakeTicketRecord.ticket_id == ticket_id,
        )
        .first()
    )
    if ticket is None:
        raise HTTPException(status_code=404, detail="Ticket not found")

    if principal.role == "customer" and ticket.customer_id != principal.customer_id:
        record_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            actor_role=principal.role,
            event_type="ACCESS_DENIED",
            resource_type="intake_ticket",
            resource_id=ticket_id,
            outcome="DENIED",
            metadata={"reason": "Customer attempted follow-up on another customer's ticket"},
        )
        db.commit()
        raise HTTPException(status_code=403, detail="Cannot access or reply to another customer's ticket")

    dup_reply = (
        db.query(InboundMessageRecord)
        .filter(
            InboundMessageRecord.tenant_id == principal.tenant_id,
            InboundMessageRecord.channel == body.channel,
            InboundMessageRecord.external_message_id == body.external_message_id.strip(),
        )
        .first()
    )
    if dup_reply is not None:
        return _to_ticket_out(db, ticket)

    now = utcnow()
    canonical = CanonicalInboundMessage(
        tenant_id=principal.tenant_id,
        channel=body.channel,
        external_message_id=body.external_message_id.strip(),
        sender_ref=principal.email,
        timestamp=now,
        conversation_ref=(body.conversation_ref or f"reply-{ticket_id}").strip(),
        subject=ticket.subject,
        text=body.text,
        attachment_refs=list(body.attachment_refs),
        raw_metadata={},
    )

    intake = run_intake_agent(
        db,
        message=canonical,
        authenticated_customer_id=ticket.customer_id
        if principal.role == "customer"
        else principal.customer_id,
        authenticated_role=principal.role if principal.role == "customer" else None,
        is_otp_verified=ticket.identity_verified,
    )
    cls = run_classifier_agent(
        subject=ticket.subject,
        redacted_text=intake.redacted_text,
        attachment_names=[a.filename for a in body.attachment_refs],
    )

    msg_sha = hashlib.sha256(intake.normalized_text.encode("utf-8")).hexdigest()
    db.add(
        InboundMessageRecord(
            message_id=f"MSG-{uuid.uuid4().hex[:10].upper()}",
            tenant_id=principal.tenant_id,
            ticket_id=ticket.ticket_id,
            channel=body.channel,
            external_message_id=body.external_message_id.strip(),
            conversation_ref=canonical.conversation_ref,
            sender_ref_hash=hash_sender_ref(principal.email),
            sender_ref_redacted=redact_pii_text(principal.email),
            sender_type="customer",
            redacted_text=intake.redacted_text,
            text_sha256=msg_sha,
            attachment_refs_json=[a.model_dump(mode="json") for a in body.attachment_refs],
            received_at=now,
            created_at=now,
        )
    )

    linked_channels = list(ticket.linked_channels_json or [])
    if body.channel not in linked_channels:
        linked_channels.append(body.channel)
    ticket.linked_channels_json = linked_channels

    new_order = normalize_order_id(intake.entities.order_id) or ticket.order_id
    ticket.order_id = new_order

    prev_status: TicketLifecycleStatus = ticket.status  # type: ignore[assignment]
    if cls.prompt_injection_detected:
        next_status: TicketLifecycleStatus = "ESCALATED"
        ticket.prompt_injection_detected = True
        ticket.escalated_at = now
        reason = "Prompt injection flagged in customer follow-up reply."
    elif prev_status == "RESOLVED":
        next_status = "REOPENED"
        ticket.reopened_at = now
        reason = "Customer follow-up reopened previously resolved ticket."
    elif ticket.identity_verified and (new_order is not None or not intake.clarification_needed):
        next_status = "INVESTIGATING"
        ticket.clarification_needed = False
        ticket.clarification_question = None
        if cls.primary_intent != "unknown" and ticket.primary_intent == "unknown":
            ticket.primary_intent = cls.primary_intent
            ticket.confidence = cls.confidence
        reason = f"Customer supplied clarification (order_id={new_order or 'n/a'}); moving to INVESTIGATING."
    elif not ticket.identity_verified:
        next_status = "IDENTITY_REQUIRED"
        reason = "Awaiting identity verification before continuing."
    else:
        next_status = "AWAITING_CUSTOMER"
        ticket.clarification_needed = True
        ticket.clarification_question = intake.clarification_question or ticket.clarification_question
        reason = "Follow-up still missing required clarification details."

    ticket.status = next_status
    ticket.last_customer_activity_at = now
    ticket.version += 1
    ticket.updated_at = now
    _append_lifecycle_event(
        db,
        tenant_id=principal.tenant_id,
        ticket_id=ticket.ticket_id,
        from_status=prev_status,
        to_status=next_status,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        reason=reason,
        occurred_at=now,
    )
    db.commit()
    db.refresh(ticket)
    return _to_ticket_out(db, ticket)


def transition_ticket_lifecycle(
    db: Session,
    *,
    ticket_id: str,
    body: TicketLifecycleTransitionRequest,
    principal: Principal,
) -> OmnichannelTicketOut:
    """Enforce server-side lifecycle state transitions, optimistic concurrency, and SLA timestamps."""
    ticket = (
        db.query(IntakeTicketRecord)
        .filter(
            IntakeTicketRecord.tenant_id == principal.tenant_id,
            IntakeTicketRecord.ticket_id == ticket_id,
        )
        .first()
    )
    if ticket is None:
        raise HTTPException(status_code=404, detail="Ticket not found")

    if ticket.version != body.expected_version:
        raise HTTPException(
            status_code=409,
            detail=f"Stale ticket version: expected {body.expected_version}, current {ticket.version}",
        )

    current: TicketLifecycleStatus = ticket.status  # type: ignore[assignment]
    allowed = VALID_LIFECYCLE_TRANSITIONS.get(current, set())
    if body.to_status not in allowed:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid lifecycle transition: {current} -> {body.to_status}",
        )

    now = utcnow()
    updates: dict[str, object] = {
        "status": body.to_status,
        "version": ticket.version + 1,
        "updated_at": now,
    }
    if ticket.sla_first_responded_at is None:
        updates["sla_first_responded_at"] = now
    if body.to_status == "RESOLVED":
        updates["resolved_at"] = now
    elif body.to_status == "ESCALATED":
        updates["escalated_at"] = now
    elif body.to_status == "REOPENED":
        updates["reopened_at"] = now
    elif current == "IDENTITY_REQUIRED" and body.to_status == "INVESTIGATING":
        updates["identity_verified"] = True

    stmt = (
        update(IntakeTicketRecord)
        .where(
            IntakeTicketRecord.tenant_id == principal.tenant_id,
            IntakeTicketRecord.ticket_id == ticket_id,
            IntakeTicketRecord.version == body.expected_version,
        )
        .values(**updates)
    )
    result = db.execute(stmt)
    if getattr(result, "rowcount", 0) == 0:
        db.rollback()
        raise HTTPException(status_code=409, detail="Concurrent modification conflict on ticket lifecycle")

    _append_lifecycle_event(
        db,
        tenant_id=principal.tenant_id,
        ticket_id=ticket_id,
        from_status=current,
        to_status=body.to_status,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        reason=body.reason,
        occurred_at=now,
    )
    record_security_event(
        db,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        event_type="PRIVILEGED_ACTION",
        resource_type="intake_ticket",
        resource_id=ticket_id,
        outcome="ALLOWED",
        metadata={"from_status": current, "to_status": body.to_status},
    )
    db.commit()
    db.refresh(ticket)
    return _to_ticket_out(db, ticket)


def decide_duplicate_candidate(
    db: Session,
    *,
    candidate_id: str,
    body: DuplicateReviewDecisionRequest,
    principal: Principal,
) -> DuplicateCandidateOut:
    """Resolve an uncertain duplicate candidate via human review (CONFIRM_MERGE or REJECT_MERGE)."""
    cand = (
        db.query(DuplicateCandidateRecord)
        .filter(
            DuplicateCandidateRecord.tenant_id == principal.tenant_id,
            DuplicateCandidateRecord.candidate_id == candidate_id,
        )
        .first()
    )
    if cand is None:
        raise HTTPException(status_code=404, detail="Duplicate candidate not found")
    if cand.review_status != "PENDING_HUMAN_REVIEW":
        raise HTTPException(status_code=409, detail=f"Candidate already decided ({cand.review_status})")

    now = utcnow()
    source = (
        db.query(IntakeTicketRecord)
        .filter(
            IntakeTicketRecord.tenant_id == principal.tenant_id,
            IntakeTicketRecord.ticket_id == cand.source_ticket_id,
        )
        .first()
    )
    master = (
        db.query(IntakeTicketRecord)
        .filter(
            IntakeTicketRecord.tenant_id == principal.tenant_id,
            IntakeTicketRecord.ticket_id == cand.target_master_ticket_id,
        )
        .first()
    )
    if source is None or master is None:
        raise HTTPException(status_code=404, detail="Source or target master ticket not found")

    if body.decision == "CONFIRM_MERGE":
        source.master_ticket_id = master.ticket_id
        source.duplicate_review_status = "MERGED"
        source.version += 1
        source.updated_at = now

        # Re-parent original inbound messages to master while preserving channel & external_message_id
        source_msgs = (
            db.query(InboundMessageRecord)
            .filter(
                InboundMessageRecord.tenant_id == principal.tenant_id,
                InboundMessageRecord.ticket_id == source.ticket_id,
            )
            .all()
        )
        linked_channels = list(master.linked_channels_json or [])
        for m in source_msgs:
            m.ticket_id = master.ticket_id
            if m.channel not in linked_channels:
                linked_channels.append(m.channel)
        linked_ids = list(master.linked_ticket_ids_json or [])
        if source.ticket_id not in linked_ids:
            linked_ids.append(source.ticket_id)
        master.linked_channels_json = linked_channels
        master.linked_ticket_ids_json = linked_ids
        master.version += 1
        master.updated_at = now

        cand.review_status = "MERGED"
        _append_lifecycle_event(
            db,
            tenant_id=principal.tenant_id,
            ticket_id=master.ticket_id,
            from_status=master.status,  # type: ignore[arg-type]
            to_status=master.status,  # type: ignore[arg-type]
            actor_user_id=principal.user_id,
            actor_role=principal.role,
            reason=f"Human reviewer merged uncertain duplicate {source.ticket_id}: {body.note}",
            occurred_at=now,
        )
    else:
        source.duplicate_review_status = "REJECTED"
        source.version += 1
        source.updated_at = now
        cand.review_status = "REJECTED"

    cand.reviewed_by = principal.user_id
    cand.review_note = body.note
    cand.reviewed_at = now
    record_security_event(
        db,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        event_type="PRIVILEGED_ACTION",
        resource_type="duplicate_candidate",
        resource_id=candidate_id,
        outcome="ALLOWED",
        metadata={"decision": body.decision},
    )
    db.commit()
    db.refresh(cand)
    return _to_candidate_out(cand)


def list_omnichannel_tickets(
    db: Session,
    *,
    principal: Principal,
    ticket_status: str | None = None,
    channel: IntakeChannel | None = None,
    limit: int = 25,
    offset: int = 0,
) -> tuple[list[OmnichannelTicketOut], int]:
    q = db.query(IntakeTicketRecord).filter(
        IntakeTicketRecord.tenant_id == principal.tenant_id,
        IntakeTicketRecord.master_ticket_id.is_(None),
    )
    if principal.role == "customer":
        q = q.filter(IntakeTicketRecord.customer_id == (principal.customer_id or "__none__"))
    if ticket_status:
        q = q.filter(IntakeTicketRecord.status == ticket_status.upper().strip())
    if channel:
        q = q.filter(IntakeTicketRecord.primary_channel == channel)
    total = q.count()
    rows = q.order_by(IntakeTicketRecord.created_at.desc()).offset(offset).limit(limit).all()
    return ([_to_ticket_out(db, r) for r in rows], total)


def get_omnichannel_ticket(
    db: Session,
    *,
    ticket_id: str,
    principal: Principal,
) -> OmnichannelTicketOut:
    ticket = (
        db.query(IntakeTicketRecord)
        .filter(
            IntakeTicketRecord.tenant_id == principal.tenant_id,
            IntakeTicketRecord.ticket_id == ticket_id,
        )
        .first()
    )
    if ticket is None:
        raise HTTPException(status_code=404, detail="Ticket not found")
    if principal.role == "customer" and ticket.customer_id != principal.customer_id:
        record_security_event(
            db,
            tenant_id=principal.tenant_id,
            actor_user_id=principal.user_id,
            actor_role=principal.role,
            event_type="ACCESS_DENIED",
            resource_type="intake_ticket",
            resource_id=ticket_id,
            outcome="DENIED",
            metadata={"reason": "Customer attempted cross-customer ticket read"},
        )
        db.commit()
        raise HTTPException(status_code=403, detail="Cannot view another customer's ticket")
    return _to_ticket_out(db, ticket)
