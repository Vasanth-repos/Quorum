from __future__ import annotations

from datetime import datetime, timezone
from typing import Protocol, runtime_checkable

from quorum_contracts.intake import (
    CanonicalInboundMessage,
    ChannelChatPayload,
    ChannelEmailPayload,
    ChannelTicketAPIPayload,
    ChannelWebFormPayload,
)


def _utc_or_now(ts: datetime | None) -> datetime:
    if ts is None:
        return datetime.now(timezone.utc)
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


@runtime_checkable
class ChannelAdapter(Protocol):
    channel: str

    def normalize(self, *, tenant_id: str, payload: object) -> CanonicalInboundMessage: ...


class WebFormChannelAdapter:
    channel = "web_form"

    def normalize(self, *, tenant_id: str, payload: ChannelWebFormPayload) -> CanonicalInboundMessage:
        meta = {}
        if payload.order_id:
            meta["declared_order_id"] = payload.order_id
        if payload.phone:
            meta["declared_phone"] = payload.phone
        return CanonicalInboundMessage(
            tenant_id=tenant_id,
            channel="web_form",
            external_message_id=payload.submission_id.strip(),
            sender_ref=payload.email.strip().lower(),
            timestamp=_utc_or_now(payload.submitted_at),
            conversation_ref=(payload.session_id or f"web-{payload.submission_id}").strip(),
            subject=payload.subject.strip(),
            text=payload.message,
            attachment_refs=list(payload.attachments),
            raw_metadata=meta,
        )


class ChatChannelAdapter:
    channel = "chat"

    def normalize(self, *, tenant_id: str, payload: ChannelChatPayload) -> CanonicalInboundMessage:
        sender = (payload.sender_email or payload.sender_phone or payload.user_handle).strip()
        meta: dict[str, object] = {"user_handle": payload.user_handle}
        if payload.order_ref:
            meta["declared_order_id"] = payload.order_ref
        if payload.sender_email:
            meta["declared_email"] = payload.sender_email
        if payload.sender_phone:
            meta["declared_phone"] = payload.sender_phone
        return CanonicalInboundMessage(
            tenant_id=tenant_id,
            channel="chat",
            external_message_id=payload.message_id.strip(),
            sender_ref=sender,
            timestamp=_utc_or_now(payload.sent_at),
            conversation_ref=payload.conversation_id.strip(),
            subject="Live Chat Support Request",
            text=payload.text,
            attachment_refs=list(payload.attachments),
            raw_metadata=meta,
        )


class EmailChannelAdapter:
    channel = "email"

    def normalize(self, *, tenant_id: str, payload: ChannelEmailPayload) -> CanonicalInboundMessage:
        return CanonicalInboundMessage(
            tenant_id=tenant_id,
            channel="email",
            external_message_id=payload.rfc_message_id.strip(),
            sender_ref=payload.from_address.strip().lower(),
            timestamp=_utc_or_now(payload.received_at),
            conversation_ref=(payload.thread_id or f"email-{payload.rfc_message_id}").strip(),
            subject=payload.subject.strip(),
            text=payload.body_text,
            attachment_refs=list(payload.attachments),
            raw_metadata={"rfc_message_id": payload.rfc_message_id.strip()},
        )


class TicketAPIChannelAdapter:
    channel = "ticket_api"

    def normalize(self, *, tenant_id: str, payload: ChannelTicketAPIPayload) -> CanonicalInboundMessage:
        meta = {}
        if payload.order_id:
            meta["declared_order_id"] = payload.order_id
        return CanonicalInboundMessage(
            tenant_id=tenant_id,
            channel="ticket_api",
            external_message_id=payload.external_ticket_id.strip(),
            sender_ref=payload.requester_ref.strip(),
            timestamp=_utc_or_now(payload.created_at),
            conversation_ref=f"api-{payload.external_ticket_id.strip()}",
            subject=payload.subject.strip(),
            text=payload.description,
            attachment_refs=list(payload.attachment_refs),
            raw_metadata=meta,
        )
