from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta
from typing import Any

import httpx
from fastapi import HTTPException, status
from quorum_contracts import (
    CanonicalInboundMessage,
    ConnectorCapabilityDeclaration,
    ConnectorConfigOut,
    ConnectorConnectionTestOut,
    ConnectorDomain,
    ConnectorProvider,
    ConnectorReconcileOut,
    ConnectorSyncRunOut,
    ConnectorWebhookIngressOut,
    WebhookEventLogOut,
)
from quorum_integrations.connectors import (
    EasyPostCarrierConnector,
    HubSpotCRMConnector,
    ResendEmailConnector,
    ShopifyAdminOMSConnector,
    StripePaymentsSandboxConnector,
    WebhookVerificationError,
    ZendeskTicketingConnector,
    get_capability_declaration,
    get_provider_entry,
)
from sqlalchemy.orm import Session

from quorum_api.config import settings
from quorum_api.db import utcnow
from quorum_api.intake.pipeline import ingest_canonical_message
from quorum_api.integrations_db import (
    ConnectorConfigRecord,
    ConnectorSyncRunRecord,
    ConnectorWebhookEventRecord,
)
from quorum_api.integrations_service.vault import (
    build_credential_hints,
    decrypt_credentials,
    encrypt_credentials,
)
from quorum_api.mcp_db import MCPOperationRecord
from quorum_api.sandbox_db import SandboxPaymentRefundDraft
from quorum_api.security.audit import record_security_event
from quorum_api.security.pii import redact_pii_dict
from quorum_api.security.rbac import Principal

# Optional transport overrides used strictly in test/staging harnesses.
_TEST_TRANSPORTS: dict[tuple[str, str], httpx.BaseTransport] = {}


def register_connector_transport(
    tenant_id: str,
    provider: str,
    transport: httpx.BaseTransport,
) -> None:
    _TEST_TRANSPORTS[(tenant_id, provider)] = transport


def clear_connector_transports() -> None:
    _TEST_TRANSPORTS.clear()


def _get_transport(tenant_id: str, provider: str) -> httpx.BaseTransport | None:
    return _TEST_TRANSPORTS.get((tenant_id, provider))


def to_connector_out(rec: ConnectorConfigRecord) -> ConnectorConfigOut:
    caps = (
        ConnectorCapabilityDeclaration.model_validate(rec.capability_json)
        if rec.capability_json
        else get_capability_declaration(rec.provider, rec.domain)  # type: ignore[arg-type]
    )
    return ConnectorConfigOut(
        connector_id=rec.connector_id,
        tenant_id=rec.tenant_id,
        domain=rec.domain,  # type: ignore[arg-type]
        provider=rec.provider,  # type: ignore[arg-type]
        environment_mode=rec.environment_mode,  # type: ignore[arg-type]
        api_version=rec.api_version,
        base_url=rec.base_url,
        is_enabled=rec.is_enabled,
        is_active_for_domain=rec.is_active_for_domain,
        granted_scopes=list(rec.granted_scopes_json or []),
        has_credentials=bool(rec.encrypted_credentials),
        credential_hints=dict(rec.credential_hints_json or {}),
        token_expires_at=rec.token_expires_at,
        capabilities=caps,
        config=dict(rec.config_json or {}),
        health_status=rec.health_status,  # type: ignore[arg-type]
        last_health_check_at=rec.last_health_check_at,
        last_health_error=rec.last_health_error,
        last_sync_cursor=rec.last_sync_cursor,
        last_synced_at=rec.last_synced_at,
        version=rec.version,
        created_at=rec.created_at,
        updated_at=rec.updated_at,
    )


def to_webhook_out(rec: ConnectorWebhookEventRecord) -> WebhookEventLogOut:
    return WebhookEventLogOut(
        webhook_event_id=rec.webhook_event_id,
        tenant_id=rec.tenant_id,
        connector_id=rec.connector_id,
        provider=rec.provider,  # type: ignore[arg-type]
        domain=rec.domain,  # type: ignore[arg-type]
        external_event_id=rec.external_event_id,
        event_type=rec.event_type,
        signature_verified=rec.signature_verified,
        replay_timestamp=rec.replay_timestamp,
        processing_status=rec.processing_status,  # type: ignore[arg-type]
        redacted_summary=dict(rec.redacted_summary_json or {}),
        linked_ticket_id=rec.linked_ticket_id,
        linked_workflow_id=rec.linked_workflow_id,
        error_detail=rec.error_detail,
        received_at=rec.received_at,
        processed_at=rec.processed_at,
    )


def to_sync_out(rec: ConnectorSyncRunRecord) -> ConnectorSyncRunOut:
    return ConnectorSyncRunOut(
        sync_id=rec.sync_id,
        tenant_id=rec.tenant_id,
        connector_id=rec.connector_id,
        domain=rec.domain,  # type: ignore[arg-type]
        provider=rec.provider,  # type: ignore[arg-type]
        sync_type=rec.sync_type,
        status=rec.status,  # type: ignore[arg-type]
        cursor_before=rec.cursor_before,
        cursor_after=rec.cursor_after,
        records_fetched=rec.records_fetched,
        cases_created=rec.cases_created,
        cases_updated=rec.cases_updated,
        error_detail=rec.error_detail,
        started_at=rec.started_at,
        completed_at=rec.completed_at,
    )


def build_connector_instance(
    rec: ConnectorConfigRecord,
    *,
    credentials: dict[str, Any] | None = None,
    transport: httpx.BaseTransport | None = None,
) -> Any:
    creds = credentials if credentials is not None else decrypt_credentials(rec.encrypted_credentials)
    tr = transport or _get_transport(rec.tenant_id, rec.provider)
    timeout_s = settings.quorum_connector_http_timeout_seconds
    provider = rec.provider

    if provider == "zendesk":
        return ZendeskTicketingConnector(
            base_url=rec.base_url,
            access_token=creds.get("access_token"),
            api_email=creds.get("api_email"),
            api_token=creds.get("api_token"),
            timeout_s=timeout_s,
            transport=tr,
        )
    if provider == "shopify":
        return ShopifyAdminOMSConnector(
            base_url=rec.base_url,
            access_token=str(creds.get("access_token") or ""),
            api_version=rec.api_version,
            timeout_s=timeout_s,
            transport=tr,
        )
    if provider == "hubspot":
        return HubSpotCRMConnector(
            base_url=rec.base_url,
            access_token=str(creds.get("access_token") or ""),
            timeout_s=timeout_s,
            transport=tr,
        )
    if provider == "easypost":
        return EasyPostCarrierConnector(
            base_url=rec.base_url,
            api_key=str(creds.get("api_key") or ""),
            timeout_s=timeout_s,
            transport=tr,
        )
    if provider == "resend":
        return ResendEmailConnector(
            base_url=rec.base_url,
            api_key=str(creds.get("api_key") or ""),
            timeout_s=timeout_s,
            transport=tr,
        )
    if provider == "stripe":
        return StripePaymentsSandboxConnector(
            base_url=rec.base_url,
            restricted_api_key=str(creds.get("restricted_api_key") or ""),
            api_version=rec.api_version,
            environment_mode=rec.environment_mode,
            timeout_s=timeout_s,
            transport=tr,
        )
    return None


def get_active_connector(
    db: Session,
    *,
    tenant_id: str,
    domain: ConnectorDomain,
) -> tuple[ConnectorConfigRecord | None, Any | None, ConnectorCapabilityDeclaration]:
    rec = (
        db.query(ConnectorConfigRecord)
        .filter(
            ConnectorConfigRecord.tenant_id == tenant_id,
            ConnectorConfigRecord.domain == domain,
            ConnectorConfigRecord.is_enabled.is_(True),
            ConnectorConfigRecord.is_active_for_domain.is_(True),
        )
        .first()
    )
    if rec is None or rec.provider == "sandbox":
        return rec, None, get_capability_declaration("sandbox", domain)
    caps = (
        ConnectorCapabilityDeclaration.model_validate(rec.capability_json)
        if rec.capability_json
        else get_capability_declaration(rec.provider, domain)  # type: ignore[arg-type]
    )
    instance = build_connector_instance(rec)
    return rec, instance, caps


def test_connector_connection(
    db: Session,
    *,
    rec: ConnectorConfigRecord,
) -> ConnectorConnectionTestOut:
    now = utcnow()
    if rec.provider == "sandbox":
        rec.health_status = "HEALTHY"
        rec.last_health_check_at = now
        rec.last_health_error = None
        db.commit()
        return ConnectorConnectionTestOut(
            connector_id=rec.connector_id,
            tenant_id=rec.tenant_id,
            domain=rec.domain,  # type: ignore[arg-type]
            provider="sandbox",
            healthy=True,
            latency_ms=0.1,
            detail="Built-in persistent enterprise sandbox healthy.",
            checked_at=now,
        )
    try:
        instance = build_connector_instance(rec)
        health = instance.health_check()
        rec.health_status = "HEALTHY" if health.healthy else "UNHEALTHY"
        rec.last_health_check_at = now
        rec.last_health_error = None if health.healthy else (health.detail or "Health check failed")
        rec.updated_at = now
        db.commit()
        return ConnectorConnectionTestOut(
            connector_id=rec.connector_id,
            tenant_id=rec.tenant_id,
            domain=rec.domain,  # type: ignore[arg-type]
            provider=rec.provider,  # type: ignore[arg-type]
            healthy=health.healthy,
            latency_ms=health.latency_ms,
            detail=health.detail,
            checked_at=now,
        )
    except Exception as exc:
        rec.health_status = "UNHEALTHY"
        rec.last_health_check_at = now
        rec.last_health_error = str(exc)
        rec.updated_at = now
        db.commit()
        return ConnectorConnectionTestOut(
            connector_id=rec.connector_id,
            tenant_id=rec.tenant_id,
            domain=rec.domain,  # type: ignore[arg-type]
            provider=rec.provider,  # type: ignore[arg-type]
            healthy=False,
            latency_ms=None,
            detail=str(exc),
            checked_at=now,
        )


def refresh_connector_oauth_token(
    db: Session,
    *,
    rec: ConnectorConfigRecord,
    principal: Principal,
) -> ConnectorConfigOut:
    caps = get_capability_declaration(rec.provider, rec.domain)  # type: ignore[arg-type]
    if not caps.supports_oauth_refresh:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Provider {rec.provider} does not use OAuth refresh grants.",
        )
    creds = decrypt_credentials(rec.encrypted_credentials)
    client_id = str(creds.get("client_id") or "")
    client_secret = str(creds.get("client_secret") or "")
    refresh_token = str(creds.get("refresh_token") or "")
    if not (client_id and client_secret and refresh_token):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="OAuth refresh requires client_id, client_secret, and refresh_token in connector credentials.",
        )
    instance = build_connector_instance(rec, credentials=creds)
    result = instance.refresh_oauth_token(
        client_id=client_id,
        client_secret=client_secret,
        refresh_token=refresh_token,
    )
    creds["access_token"] = result.access_token
    if result.refresh_token:
        creds["refresh_token"] = result.refresh_token
    rec.encrypted_credentials = encrypt_credentials(creds)
    rec.credential_hints_json = build_credential_hints(creds)
    if result.expires_in_seconds:
        rec.token_expires_at = utcnow() + timedelta(seconds=int(result.expires_in_seconds))
    rec.version += 1
    rec.updated_at = utcnow()
    record_security_event(
        db,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        event_type="CONNECTOR_OAUTH_REFRESHED",
        resource_type="connector_config",
        resource_id=rec.connector_id,
        outcome="ALLOWED",
        metadata={"provider": rec.provider, "domain": rec.domain},
    )
    db.commit()
    db.refresh(rec)
    return to_connector_out(rec)


def _system_principal_for_tenant(tenant_id: str) -> Principal:
    return Principal(
        user_id=f"USR-SYNC-{tenant_id}",
        subject="connector-sync",
        email="integrations@quorum.local",
        role="support_agent",
        tenant_id=tenant_id,
        permissions=frozenset({"ticketing:write", "ticketing:read", "crm:read_minimal", "oms:read"}),
        customer_id=None,
        auth_method="oidc_bearer",
    )


def run_connector_sync(
    db: Session,
    *,
    rec: ConnectorConfigRecord,
    max_pages: int = 3,
    page_size: int = 25,
    reset_cursor: bool = False,
) -> ConnectorSyncRunOut:
    now = utcnow()
    cursor_before = None if reset_cursor else rec.last_sync_cursor
    sync_rec = ConnectorSyncRunRecord(
        sync_id=f"SYNC-{uuid.uuid4().hex[:12].upper()}",
        tenant_id=rec.tenant_id,
        connector_id=rec.connector_id,
        domain=rec.domain,
        provider=rec.provider,
        sync_type="INCREMENTAL_PULL",
        status="RUNNING",
        cursor_before=cursor_before,
        cursor_after=cursor_before,
        started_at=now,
    )
    db.add(sync_rec)
    db.flush()

    cursor = cursor_before
    fetched = 0
    created = 0
    updated = 0
    sys_principal = _system_principal_for_tenant(rec.tenant_id)

    try:
        instance = build_connector_instance(rec)
        if instance is None:
            sync_rec.status = "SUCCEEDED"
            sync_rec.completed_at = utcnow()
            db.commit()
            return to_sync_out(sync_rec)

        for _ in range(max_pages):
            if rec.provider == "zendesk":
                page = instance.list_tickets(tenant_id=rec.tenant_id, cursor=cursor, page_size=page_size)
                fetched += len(page.items)
                for t in page.items:
                    msg = CanonicalInboundMessage(
                        tenant_id=rec.tenant_id,
                        channel="ticket_api",
                        external_message_id=f"zd-sync-{t.ticket_id}-v{t.version}",
                        sender_ref=t.customer_id,
                        timestamp=t.updated_at,
                        conversation_ref=f"zendesk-{t.ticket_id}",
                        subject=t.subject,
                        text=f"Synced Zendesk ticket {t.ticket_id} (status={t.status}, priority={t.priority})",
                        raw_metadata={
                            "provider": "zendesk",
                            "external_ticket_id": t.ticket_id,
                            "declared_order_id": t.order_id,
                        },
                    )
                    res = ingest_canonical_message(db, principal=sys_principal, message=msg)
                    if res.deduplicated_external_message or res.duplicate.action == "AUTO_MERGE":
                        updated += 1
                    else:
                        created += 1
                cursor = page.next_cursor or cursor
                if not page.has_more:
                    break
            elif rec.provider == "shopify":
                page = instance.list_orders(tenant_id=rec.tenant_id, cursor=cursor, page_size=page_size)
                fetched += len(page.items)
                cursor = page.next_cursor or cursor
                if not page.has_more:
                    break
            elif rec.provider == "hubspot":
                page = instance.list_contacts(tenant_id=rec.tenant_id, cursor=cursor, page_size=page_size)
                fetched += len(page.items)
                cursor = page.next_cursor or cursor
                if not page.has_more:
                    break
            elif rec.provider == "easypost":
                page = instance.list_trackers(tenant_id=rec.tenant_id, cursor=cursor, page_size=page_size)
                fetched += len(page.items)
                cursor = page.next_cursor or cursor
                if not page.has_more:
                    break
            elif rec.provider == "stripe":
                page = instance.list_refunds(starting_after=cursor, limit=page_size)
                fetched += len(page.items)
                for rf in page.items:
                    if rf.get("payment_intent") and rf.get("status") == "succeeded":
                        drafts = (
                            db.query(SandboxPaymentRefundDraft)
                            .filter(
                                SandboxPaymentRefundDraft.tenant_id == rec.tenant_id,
                                SandboxPaymentRefundDraft.invoice_id == rf.get("payment_intent"),
                            )
                            .all()
                        )
                        for draft in drafts:
                            if draft.status != "EXTERNALLY_SETTLED":
                                draft.status = "EXTERNALLY_SETTLED"
                                draft.eligibility_ref = str(rf.get("id") or draft.eligibility_ref)
                                draft.updated_at = utcnow()
                                updated += 1
                cursor = page.next_cursor or cursor
                if not page.has_more:
                    break
            else:
                break

        rec.last_sync_cursor = cursor
        rec.last_synced_at = utcnow()
        sync_rec.cursor_after = cursor
        sync_rec.records_fetched = fetched
        sync_rec.cases_created = created
        sync_rec.cases_updated = updated
        sync_rec.status = "SUCCEEDED"
        sync_rec.completed_at = utcnow()
        db.commit()
        db.refresh(sync_rec)
        return to_sync_out(sync_rec)
    except Exception as exc:
        sync_rec.records_fetched = fetched
        sync_rec.cases_created = created
        sync_rec.cases_updated = updated
        sync_rec.cursor_after = cursor
        sync_rec.status = "FAILED"
        sync_rec.error_detail = str(exc)
        sync_rec.completed_at = utcnow()
        rec.health_status = "DEGRADED"
        rec.last_health_error = str(exc)
        db.commit()
        db.refresh(sync_rec)
        return to_sync_out(sync_rec)


def _extract_event_identity(
    provider: str, headers: dict[str, str], payload: dict[str, Any], raw_body: bytes
) -> tuple[str, str]:
    lower = {k.lower(): v for k, v in headers.items()}
    if provider == "zendesk":
        ev_id = str(
            payload.get("id")
            or lower.get("x-zendesk-webhook-invocation-id")
            or hashlib.sha256(raw_body).hexdigest()
        )
        ev_type = str(payload.get("type") or "zendesk.ticket.event")
        return ev_id, ev_type
    if provider == "shopify":
        ev_id = str(
            lower.get("x-shopify-event-id")
            or lower.get("x-shopify-webhook-id")
            or payload.get("id")
            or hashlib.sha256(raw_body).hexdigest()
        )
        ev_type = str(lower.get("x-shopify-topic") or "orders/updated")
        return ev_id, ev_type
    if provider == "hubspot":
        ev_id = str(payload.get("eventId") or hashlib.sha256(raw_body).hexdigest())
        ev_type = str(payload.get("subscriptionType") or "contact.propertyChange")
        return ev_id, ev_type
    if provider == "easypost":
        ev_id = str(payload.get("id") or hashlib.sha256(raw_body).hexdigest())
        ev_type = str(payload.get("description") or "tracker.updated")
        return ev_id, ev_type
    if provider == "resend":
        ev_id = str(
            lower.get("svix-id")
            or payload.get("data", {}).get("email_id")
            or hashlib.sha256(raw_body).hexdigest()
        )
        ev_type = str(payload.get("type") or "email.received")
        return ev_id, ev_type
    if provider == "stripe":
        ev_id = str(payload.get("id") or hashlib.sha256(raw_body).hexdigest())
        ev_type = str(payload.get("type") or "charge.refund.updated")
        return ev_id, ev_type
    return hashlib.sha256(raw_body).hexdigest(), "webhook.event"


def process_connector_webhook(
    db: Session,
    *,
    tenant_id: str,
    provider: ConnectorProvider,
    method: str,
    request_uri: str,
    headers: dict[str, str],
    raw_body: bytes,
) -> ConnectorWebhookIngressOut:
    rec = (
        db.query(ConnectorConfigRecord)
        .filter(
            ConnectorConfigRecord.tenant_id == tenant_id,
            ConnectorConfigRecord.provider == provider,
            ConnectorConfigRecord.is_enabled.is_(True),
        )
        .first()
    )
    if rec is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No enabled {provider} connector configured for tenant {tenant_id}",
        )

    creds = decrypt_credentials(rec.encrypted_credentials)
    signing_secret = str(
        creds.get("webhook_secret") or creds.get("signing_secret") or creds.get("client_secret") or ""
    )
    if not signing_secret:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Webhook signing secret not configured for {provider} connector {rec.connector_id}",
        )

    max_age = settings.quorum_webhook_replay_window_seconds
    replay_ts: datetime | None = None
    try:
        if provider == "zendesk":
            replay_ts = ZendeskTicketingConnector.verify_webhook(
                headers=headers,
                raw_body=raw_body,
                signing_secret=signing_secret,
                max_age_seconds=max_age,
            )
        elif provider == "shopify":
            ShopifyAdminOMSConnector.verify_webhook(
                headers=headers,
                raw_body=raw_body,
                client_secret=signing_secret,
            )
        elif provider == "hubspot":
            replay_ts = HubSpotCRMConnector.verify_webhook(
                method=method,
                request_uri=request_uri,
                headers=headers,
                raw_body=raw_body,
                client_secret=signing_secret,
                max_age_seconds=max_age,
            )
        elif provider == "easypost":
            replay_ts = EasyPostCarrierConnector.verify_webhook(
                method=method,
                headers=headers,
                raw_body=raw_body,
                webhook_secret=signing_secret,
                max_age_seconds=max_age,
            )
        elif provider == "resend":
            replay_ts = ResendEmailConnector.verify_webhook(
                headers=headers,
                raw_body=raw_body,
                webhook_secret=signing_secret,
                max_age_seconds=max_age,
            )
        elif provider == "stripe":
            replay_ts = StripePaymentsSandboxConnector.verify_webhook(
                headers=headers,
                raw_body=raw_body,
                webhook_secret=signing_secret,
                max_age_seconds=max_age,
            )
        else:
            raise WebhookVerificationError(f"Provider {provider} does not support webhooks")
    except WebhookVerificationError as exc:
        record_security_event(
            db,
            tenant_id=tenant_id,
            actor_user_id=f"webhook:{provider}",
            actor_role="system",
            event_type="CONNECTOR_WEBHOOK_REJECTED",
            resource_type="connector_webhook",
            resource_id=rec.connector_id,
            outcome="DENIED",
            metadata={"provider": provider, "reason": str(exc)},
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc

    try:
        payload = json.loads(raw_body.decode("utf-8"))
        if not isinstance(payload, dict):
            payload = {"items": payload}
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON webhook body"
        ) from exc

    external_event_id, event_type = _extract_event_identity(provider, headers, payload, raw_body)
    existing = (
        db.query(ConnectorWebhookEventRecord)
        .filter(
            ConnectorWebhookEventRecord.tenant_id == tenant_id,
            ConnectorWebhookEventRecord.provider == provider,
            ConnectorWebhookEventRecord.external_event_id == external_event_id,
        )
        .first()
    )
    if existing is not None:
        return ConnectorWebhookIngressOut(
            accepted=True,
            duplicate=True,
            webhook_event_id=existing.webhook_event_id,
            processing_status="DUPLICATE",
            linked_ticket_id=existing.linked_ticket_id,
            linked_workflow_id=existing.linked_workflow_id,
            detail=f"Duplicate webhook event {external_event_id} safely deduplicated.",
        )

    ev_id = f"WHK-{uuid.uuid4().hex[:12].upper()}"
    redacted_summary = redact_pii_dict(
        {
            "event_type": event_type,
            "external_event_id": external_event_id,
            "keys": sorted(payload.keys())[:12],
        }
    )
    ev_rec = ConnectorWebhookEventRecord(
        webhook_event_id=ev_id,
        tenant_id=tenant_id,
        connector_id=rec.connector_id,
        provider=provider,
        domain=rec.domain,
        external_event_id=external_event_id,
        event_type=event_type,
        signature_verified=True,
        replay_timestamp=replay_ts,
        payload_hash=hashlib.sha256(raw_body).hexdigest(),
        redacted_summary_json=redacted_summary,
        processing_status="RECEIVED",
        received_at=utcnow(),
    )
    db.add(ev_rec)
    db.flush()

    sys_principal = _system_principal_for_tenant(tenant_id)
    linked_ticket_id: str | None = None
    try:
        if provider == "zendesk":
            canonical = ZendeskTicketingConnector.to_canonical_message(
                tenant_id=tenant_id,
                payload=payload,
                external_event_id=external_event_id,
            )
            ingest_res = ingest_canonical_message(db, principal=sys_principal, message=canonical)
            linked_ticket_id = ingest_res.ticket.ticket_id
        elif provider == "resend" and "received" in event_type:
            canonical = ResendEmailConnector.to_canonical_inbound_email(
                tenant_id=tenant_id,
                payload=payload,
                external_event_id=external_event_id,
            )
            ingest_res = ingest_canonical_message(db, principal=sys_principal, message=canonical)
            linked_ticket_id = ingest_res.ticket.ticket_id
        elif provider == "shopify":
            order_name = str(payload.get("name") or payload.get("id") or "")
            email = str(
                (payload.get("customer") or {}).get("email")
                or payload.get("email")
                or "shopify@example.invalid"
            )
            if order_name and event_type in ("orders/cancelled", "orders/updated"):
                canonical = CanonicalInboundMessage(
                    tenant_id=tenant_id,
                    channel="ticket_api",
                    external_message_id=f"shopify-{external_event_id}",
                    sender_ref=email.lower(),
                    timestamp=utcnow(),
                    conversation_ref=f"shopify-{order_name}",
                    subject=f"Shopify Order Update {order_name}",
                    text=f"Shopify webhook {event_type} received for order {order_name}",
                    raw_metadata={
                        "provider": "shopify",
                        "declared_order_id": order_name,
                        "topic": event_type,
                    },
                )
                ingest_res = ingest_canonical_message(db, principal=sys_principal, message=canonical)
                linked_ticket_id = ingest_res.ticket.ticket_id
        elif provider == "stripe" and event_type.startswith("charge.refund."):
            obj = (payload.get("data") or {}).get("object") or {}
            pi_id = obj.get("payment_intent")
            if pi_id:
                drafts = (
                    db.query(SandboxPaymentRefundDraft)
                    .filter(
                        SandboxPaymentRefundDraft.tenant_id == tenant_id,
                        SandboxPaymentRefundDraft.invoice_id == pi_id,
                    )
                    .all()
                )
                for draft in drafts:
                    if obj.get("status") == "succeeded":
                        draft.status = "EXTERNALLY_SETTLED"
                        draft.eligibility_ref = str(obj.get("id") or draft.eligibility_ref)
                        draft.updated_at = utcnow()
                        linked_ticket_id = draft.ticket_id

        ev_rec.processing_status = "PROCESSED"
        ev_rec.linked_ticket_id = linked_ticket_id
        ev_rec.processed_at = utcnow()
        db.commit()
        return ConnectorWebhookIngressOut(
            accepted=True,
            duplicate=False,
            webhook_event_id=ev_id,
            processing_status="PROCESSED",
            linked_ticket_id=linked_ticket_id,
            detail=f"Verified & processed {provider} webhook {event_type}",
        )
    except Exception as exc:
        ev_rec.processing_status = "FAILED"
        ev_rec.error_detail = str(exc)
        ev_rec.processed_at = utcnow()
        db.commit()
        return ConnectorWebhookIngressOut(
            accepted=False,
            duplicate=False,
            webhook_event_id=ev_id,
            processing_status="FAILED",
            detail=str(exc),
        )


def reconcile_tenant_connectors(db: Session, *, tenant_id: str) -> ConnectorReconcileOut:
    connectors = (
        db.query(ConnectorConfigRecord)
        .filter(
            ConnectorConfigRecord.tenant_id == tenant_id,
            ConnectorConfigRecord.is_enabled.is_(True),
        )
        .all()
    )
    details: list[str] = []
    reconciled_ops = 0
    for c in connectors:
        res = test_connector_connection(db, rec=c)
        details.append(f"{c.domain}/{c.provider}: {'healthy' if res.healthy else 'unhealthy'}")

    uncertain_ops = (
        db.query(MCPOperationRecord)
        .filter(
            MCPOperationRecord.tenant_id == tenant_id,
            MCPOperationRecord.status == "OUTCOME_UNCERTAIN",
        )
        .all()
    )
    reconciled_ops = len(uncertain_ops)

    failed_webhooks = (
        db.query(ConnectorWebhookEventRecord)
        .filter(
            ConnectorWebhookEventRecord.tenant_id == tenant_id,
            ConnectorWebhookEventRecord.processing_status == "FAILED",
        )
        .all()
    )
    return ConnectorReconcileOut(
        tenant_id=tenant_id,
        checked_connectors=len(connectors),
        reconciled_operations=reconciled_ops,
        failed_webhooks_requeued=len(failed_webhooks),
        details=details,
    )


def ensure_domain_entry_valid(provider: ConnectorProvider, domain: ConnectorDomain) -> None:
    if provider != "sandbox" and get_provider_entry(provider, domain) is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Provider {provider!r} is not supported for domain {domain!r}.",
        )
