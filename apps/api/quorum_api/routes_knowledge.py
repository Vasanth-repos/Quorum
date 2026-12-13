from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from quorum_contracts import (
    KBAccessLevel,
    KBDocFormat,
    KBDocumentCategory,
    KBDocumentOut,
    KBSearchRequest,
    KBSearchResponse,
    PaginatedResponse,
    RetrievalAgentOutput,
    RetrievalAgentRequest,
)
from sqlalchemy.orm import Session

from quorum_api.db import get_db
from quorum_api.knowledge import (
    allowed_access_levels_for_role,
    delete_kb_document,
    hybrid_kb_search,
    ingest_kb_document,
    reindex_kb_document,
    seed_synthetic_kb_pack,
)
from quorum_api.knowledge_db import KBDocumentRecord
from quorum_api.retrieval import run_retrieval_agent
from quorum_api.security.rbac import Principal, require_any_permission, require_permission

router = APIRouter(prefix="/api/v1", tags=["knowledge-and-retrieval"])


def _doc_out(d: KBDocumentRecord) -> KBDocumentOut:
    return KBDocumentOut(
        document_id=d.document_id,
        tenant_id=d.tenant_id,
        doc_key=d.doc_key,
        title=d.title,
        category=d.category,  # type: ignore[arg-type]
        source_format=d.source_format,  # type: ignore[arg-type]
        access_level=d.access_level,  # type: ignore[arg-type]
        version_number=d.version_number,
        policy_version=d.policy_version,
        content_hash=d.content_hash,
        status=d.status,  # type: ignore[arg-type]
        is_synthetic_policy=d.is_synthetic_policy,
        clause_ids=list(d.clause_ids_json or []),
        effective_from=d.effective_from,
        expires_at=d.expires_at,
        chunk_count=d.chunk_count,
        embedding_provider=d.embedding_provider,
        injection_flagged=d.injection_flagged,
        created_by=d.created_by,
        created_at=d.created_at,
        updated_at=d.updated_at,
    )


@router.post("/knowledge/documents", response_model=KBDocumentOut, status_code=status.HTTP_201_CREATED)
async def upload_kb_document(
    doc_key: str = Form(..., min_length=2, max_length=128),
    title: str = Form(..., min_length=2, max_length=256),
    category: KBDocumentCategory = Form(default="support_policy"),
    access_level: KBAccessLevel = Form(default="internal"),
    policy_version: str = Form(default="2026.12-synthetic-v1", max_length=64),
    is_synthetic_policy: bool = Form(default=True),
    explicit_format: KBDocFormat | None = Form(default=None),
    effective_from: datetime | None = Form(default=None),
    expires_at: datetime | None = Form(default=None),
    file: UploadFile | None = File(default=None),
    text_content: str | None = Form(default=None),
    filename: str | None = Form(default=None),
    principal: Principal = Depends(require_permission("kb:write")),
    db: Session = Depends(get_db),
) -> KBDocumentOut:
    if file is not None:
        raw_bytes = await file.read()
        fname = file.filename or filename or f"{doc_key}.txt"
        ctype = file.content_type
    elif text_content is not None:
        raw_bytes = text_content.encode("utf-8")
        fname = filename or f"{doc_key}.md"
        ctype = None
    else:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Either multipart 'file' or 'text_content' must be provided",
        )

    return ingest_kb_document(
        db,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
        doc_key=doc_key,
        title=title,
        filename=fname,
        raw_bytes=raw_bytes,
        category=category,
        access_level=access_level,
        policy_version=policy_version,
        is_synthetic_policy=is_synthetic_policy,
        content_type=ctype,
        explicit_format=explicit_format,
        effective_from=effective_from,
        expires_at=expires_at,
    )


@router.get("/knowledge/documents", response_model=PaginatedResponse[KBDocumentOut])
def list_kb_documents(
    category: KBDocumentCategory | None = Query(default=None),
    doc_status: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=25, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_any_permission("kb:read", "kb:read_public")),
    db: Session = Depends(get_db),
) -> PaginatedResponse[KBDocumentOut]:
    allowed = allowed_access_levels_for_role(principal.role)
    q = db.query(KBDocumentRecord).filter(
        KBDocumentRecord.tenant_id == principal.tenant_id,
        KBDocumentRecord.access_level.in_(allowed),
    )
    if category:
        q = q.filter(KBDocumentRecord.category == category)
    if doc_status:
        q = q.filter(KBDocumentRecord.status == doc_status.upper().strip())
    total = q.count()
    rows = q.order_by(KBDocumentRecord.created_at.desc()).offset(offset).limit(limit).all()
    return PaginatedResponse[KBDocumentOut](
        items=[_doc_out(r) for r in rows], total=total, limit=limit, offset=offset
    )


@router.post("/knowledge/documents/{document_id}/reindex", response_model=KBDocumentOut)
def reindex_kb_document_endpoint(
    document_id: str,
    principal: Principal = Depends(require_permission("kb:write")),
    db: Session = Depends(get_db),
) -> KBDocumentOut:
    return reindex_kb_document(
        db,
        tenant_id=principal.tenant_id,
        document_id=document_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
    )


@router.delete("/knowledge/documents/{document_id}", response_model=KBDocumentOut)
def delete_kb_document_endpoint(
    document_id: str,
    principal: Principal = Depends(require_permission("kb:admin")),
    db: Session = Depends(get_db),
) -> KBDocumentOut:
    return delete_kb_document(
        db,
        tenant_id=principal.tenant_id,
        document_id=document_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
    )


@router.post("/knowledge/search", response_model=KBSearchResponse)
def search_kb_endpoint(
    body: KBSearchRequest,
    principal: Principal = Depends(require_any_permission("kb:read", "kb:read_public")),
    db: Session = Depends(get_db),
) -> KBSearchResponse:
    return hybrid_kb_search(
        db,
        tenant_id=principal.tenant_id,
        role=principal.role,
        query=body.query,
        top_k=body.top_k,
        category=body.category,
        clause_id=body.clause_id,
        as_of=body.as_of,
    )


@router.post("/knowledge/seed-synthetic-pack", response_model=list[KBDocumentOut], status_code=201)
def seed_synthetic_kb_endpoint(
    principal: Principal = Depends(require_permission("kb:write")),
    db: Session = Depends(get_db),
) -> list[KBDocumentOut]:
    return seed_synthetic_kb_pack(
        db,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        actor_role=principal.role,
    )


@router.post("/retrieval/gather", response_model=RetrievalAgentOutput)
def run_retrieval_endpoint(
    body: RetrievalAgentRequest,
    principal: Principal = Depends(require_permission("retrieval:run")),
    db: Session = Depends(get_db),
) -> RetrievalAgentOutput:
    return run_retrieval_agent(db, principal=principal, request=body)
