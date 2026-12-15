from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from quorum_contracts import (
    ConnectorConfigOut,
    ConnectorConnectionTestOut,
    ConnectorProvider,
    ConnectorReconcileOut,
    ConnectorSyncRequest,
    ConnectorSyncRunOut,
    ConnectorUpsertRequest,
    ConnectorWebhookIngressOut,
    ProviderCatalogEntry,
    WebhookEventLogOut,
)
from quorum_integrations.connectors import get_capability_declaration, list_provider_catalog
from sqlalchemy.orm import Session

from quorum_api.db import get_db, utcnow
from quorum_api.integrations_db import (
    ConnectorConfigRecord,
    ConnectorSyncRunRecord,
    ConnectorWebhookEventRecord,
)
from quorum_api.integrations_service import (
    build_credential_hints,
    encrypt_credentials,
    ensure_domain_entry_valid,
    process_connector_webhook,
    reconcile_tenant_connectors,
    refresh_connector_oauth_token,
    run_connector_sync,
    test_connector_connection,
    to_connector_out,
    to_sync_out,
    to_webhook_out,
    validate_environment_isolation,
    validate_least_privilege_scopes,
)
from quorum_api.security.audit import record_security_event
from quorum_api.security.rbac import Principal, require_permission

router = APIRouter(prefix="/api/v1/integrations", tags=["integrations"])


def _get_tenant_connector(
    db: Session,
    *,
    tenant_id: str,
    connector_id: str,
) -> ConnectorConfigRecord:
    rec = (
        db.query(ConnectorConfigRecord)
        .filter(
            ConnectorConfigRecord.tenant_id == tenant_id,
            ConnectorConfigRecord.connector_id == connector_id,
        )
        .first()
    )
    if rec is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Connector configuration not found in tenant",
        )
    return rec


@router.get(
    "/catalog",
    response_model=list[ProviderCatalogEntry],
    summary="List supported enterprise connectors, pinned API versions, and capability declarations",
)
def get_provider_catalog(
    principal: Principal = Depends(require_permission("audit:read")),
) -> list[ProviderCatalogEntry]:
    _ = principal
    return list_provider_catalog()


@router.get(
    "/connectors",
    response_model=list[ConnectorConfigOut],
    summary="List tenant-scoped enterprise connector configurations with masked credential hints",
)
def list_tenant_connectors(
    principal: Principal = Depends(require_permission("audit:read")),
    db: Session = Depends(get_db),
) -> list[ConnectorConfigOut]:
    rows = (
        db.query(ConnectorConfigRecord)
        .filter(ConnectorConfigRecord.tenant_id == principal.tenant_id)
        .order_by(ConnectorConfigRecord.domain.asc(), ConnectorConfigRecord.provider.asc())
        .all()
    )
    return [to_connector_out(r) for r in rows]


@router.post(
    "/connectors",
    response_model=ConnectorConfigOut,
    status_code=status.HTTP_201_CREATED,
    summary="Configure per-tenant connector with encrypted credentials and capability validation",
)
def upsert_tenant_connector(
    body: ConnectorUpsertRequest,
    principal: Principal = Depends(require_permission("tenants:manage")),
    db: Session = Depends(get_db),
) -> ConnectorConfigOut:
    ensure_domain_entry_valid(body.provider, body.domain)
    validate_least_privilege_scopes(body.granted_scopes)
    validate_environment_isolation(
        tenant_id=principal.tenant_id,
        provider=body.provider,
        environment_mode=body.environment_mode,
        credentials=body.credentials,
    )

    caps = get_capability_declaration(body.provider, body.domain)
    now = utcnow()
    rec = None
    if body.connector_id:
        rec = (
            db.query(ConnectorConfigRecord)
            .filter(
                ConnectorConfigRecord.tenant_id == principal.tenant_id,
                ConnectorConfigRecord.connector_id == body.connector_id,
            )
            .first()
        )
    if rec is None:
        rec = (
            db.query(ConnectorConfigRecord)
            .filter(
                ConnectorConfigRecord.tenant_id == principal.tenant_id,
                ConnectorConfigRecord.domain == body.domain,
                ConnectorConfigRecord.provider == body.provider,
                ConnectorConfigRecord.environment_mode == body.environment_mode,
            )
            .first()
        )

    if rec is None:
        rec = ConnectorConfigRecord(
            connector_id=body.connector_id or f"CON-{uuid.uuid4().hex[:10].upper()}",
            tenant_id=principal.tenant_id,
            domain=body.domain,
            provider=body.provider,
            environment_mode=body.environment_mode,
            api_version=body.api_version or caps.api_version,
            base_url=body.base_url.rstrip("/"),
            is_enabled=body.is_enabled,
            is_active_for_domain=False,
            granted_scopes_json=list(body.granted_scopes),
            encrypted_credentials=encrypt_credentials(body.credentials) if body.credentials else None,
            credential_hints_json=build_credential_hints(body.credentials),
            capability_json=caps.model_dump(mode="json"),
            config_json=dict(body.config),
            health_status="UNKNOWN",
            version=1,
            created_at=now,
            updated_at=now,
        )
        db.add(rec)
    else:
        rec.api_version = body.api_version or caps.api_version
        rec.base_url = body.base_url.rstrip("/")
        rec.is_enabled = body.is_enabled
        rec.granted_scopes_json = list(body.granted_scopes)
        if body.credentials:
            rec.encrypted_credentials = encrypt_credentials(body.credentials)
            rec.credential_hints_json = build_credential_hints(body.credentials)
        rec.capability_json = caps.model_dump(mode="json")
        rec.config_json = dict(body.config)
        rec.version += 1
        rec.updated_at = now

    if body.activate_for_domain:
        other_rows = (
            db.query(ConnectorConfigRecord)
            .filter(
                ConnectorConfigRecord.tenant_id == principal.tenant_id,
                ConnectorConfigRecord.domain == body.domain,
                ConnectorConfigRecord.connector_id != rec.connector_id,
            )
            .all()
        )
        for other in other_rows:
            other.is_active_for_domain = False
        rec.is_active_for_domain = True

    record_security_event(
        db,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        event_type="CONNECTOR_CONFIGURED",
        resource_type="connector_config",
        resource_id=rec.connector_id,
        outcome="ALLOWED",
        metadata={
            "domain": body.domain,
            "provider": body.provider,
            "environment_mode": body.environment_mode,
            "activated": body.activate_for_domain,
        },
    )
    db.commit()
    db.refresh(rec)
    return to_connector_out(rec)


@router.post(
    "/connectors/{connector_id}/test",
    response_model=ConnectorConnectionTestOut,
    summary="Test provider connectivity and credential validity",
)
def test_connector_endpoint(
    connector_id: str,
    principal: Principal = Depends(require_permission("tenants:manage")),
    db: Session = Depends(get_db),
) -> ConnectorConnectionTestOut:
    rec = _get_tenant_connector(db, tenant_id=principal.tenant_id, connector_id=connector_id)
    return test_connector_connection(db, rec=rec)


@router.post(
    "/connectors/{connector_id}/activate",
    response_model=ConnectorConfigOut,
    summary="Swap active enterprise connector for a domain without altering agent logic",
)
def activate_connector_endpoint(
    connector_id: str,
    principal: Principal = Depends(require_permission("tenants:manage")),
    db: Session = Depends(get_db),
) -> ConnectorConfigOut:
    rec = _get_tenant_connector(db, tenant_id=principal.tenant_id, connector_id=connector_id)
    if not rec.is_enabled:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Disabled connectors cannot be activated.",
        )
    others = (
        db.query(ConnectorConfigRecord)
        .filter(
            ConnectorConfigRecord.tenant_id == principal.tenant_id,
            ConnectorConfigRecord.domain == rec.domain,
        )
        .all()
    )
    for row in others:
        row.is_active_for_domain = row.connector_id == rec.connector_id
    rec.version += 1
    rec.updated_at = utcnow()
    record_security_event(
        db,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        event_type="CONNECTOR_ACTIVATED",
        resource_type="connector_config",
        resource_id=rec.connector_id,
        outcome="ALLOWED",
        metadata={"domain": rec.domain, "provider": rec.provider},
    )
    db.commit()
    db.refresh(rec)
    return to_connector_out(rec)


@router.post(
    "/connectors/{connector_id}/oauth/refresh",
    response_model=ConnectorConfigOut,
    summary="Refresh OAuth2 token and persist rotated refresh_token cleanly encrypted",
)
def refresh_oauth_endpoint(
    connector_id: str,
    principal: Principal = Depends(require_permission("tenants:manage")),
    db: Session = Depends(get_db),
) -> ConnectorConfigOut:
    rec = _get_tenant_connector(db, tenant_id=principal.tenant_id, connector_id=connector_id)
    return refresh_connector_oauth_token(db, rec=rec, principal=principal)


@router.post(
    "/connectors/{connector_id}/sync",
    response_model=ConnectorSyncRunOut,
    summary="Run paginated incremental connector synchronization and persist cursor checkpoint",
)
def sync_connector_endpoint(
    connector_id: str,
    body: ConnectorSyncRequest | None = None,
    principal: Principal = Depends(require_permission("tenants:manage")),
    db: Session = Depends(get_db),
) -> ConnectorSyncRunOut:
    rec = _get_tenant_connector(db, tenant_id=principal.tenant_id, connector_id=connector_id)
    req = body or ConnectorSyncRequest()
    return run_connector_sync(
        db,
        rec=rec,
        max_pages=req.max_pages,
        page_size=req.page_size,
        reset_cursor=req.reset_cursor,
    )


@router.get(
    "/sync-runs",
    response_model=list[ConnectorSyncRunOut],
    summary="List recent tenant-scoped connector synchronization runs",
)
def list_sync_runs_endpoint(
    limit: int = Query(default=25, ge=1, le=100),
    principal: Principal = Depends(require_permission("audit:read")),
    db: Session = Depends(get_db),
) -> list[ConnectorSyncRunOut]:
    rows = (
        db.query(ConnectorSyncRunRecord)
        .filter(ConnectorSyncRunRecord.tenant_id == principal.tenant_id)
        .order_by(ConnectorSyncRunRecord.started_at.desc())
        .limit(limit)
        .all()
    )
    return [to_sync_out(r) for r in rows]


@router.get(
    "/webhooks/events",
    response_model=list[WebhookEventLogOut],
    summary="List verified & deduplicated external provider webhook events (PII-scrubbed)",
)
def list_webhook_events_endpoint(
    limit: int = Query(default=25, ge=1, le=100),
    principal: Principal = Depends(require_permission("audit:read")),
    db: Session = Depends(get_db),
) -> list[WebhookEventLogOut]:
    rows = (
        db.query(ConnectorWebhookEventRecord)
        .filter(ConnectorWebhookEventRecord.tenant_id == principal.tenant_id)
        .order_by(ConnectorWebhookEventRecord.received_at.desc())
        .limit(limit)
        .all()
    )
    return [to_webhook_out(r) for r in rows]


@router.post(
    "/webhooks/{tenant_id}/{provider}",
    response_model=ConnectorWebhookIngressOut,
    summary="Authenticated external provider webhook ingress with signature, replay & deduplication checks",
)
async def connector_webhook_ingress(
    tenant_id: str,
    provider: ConnectorProvider,
    request: Request,
    db: Session = Depends(get_db),
) -> ConnectorWebhookIngressOut:
    raw_body = await request.body()
    headers = dict(request.headers.items())
    return process_connector_webhook(
        db,
        tenant_id=tenant_id,
        provider=provider,
        method=request.method,
        request_uri=str(request.url),
        headers=headers,
        raw_body=raw_body,
    )


@router.post(
    "/reconcile",
    response_model=ConnectorReconcileOut,
    summary="Execute tenant connector health probes and external reconciliation checks",
)
def reconcile_connectors_endpoint(
    principal: Principal = Depends(require_permission("tenants:manage")),
    db: Session = Depends(get_db),
) -> ConnectorReconcileOut:
    return reconcile_tenant_connectors(db, tenant_id=principal.tenant_id)
