from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException
from quorum_contracts import (
    KBAccessLevel,
    KBDocFormat,
    KBDocumentCategory,
    KBDocumentOut,
)
from sqlalchemy import func
from sqlalchemy.orm import Session

from quorum_api.config import REPO_ROOT
from quorum_api.db import utcnow
from quorum_api.knowledge.chunker import build_metadata_chunks
from quorum_api.knowledge.parser import parse_kb_document
from quorum_api.knowledge.search import (
    active_embedding_provider,
    remove_pgvector_document_chunks,
    sync_pgvector_chunks,
)
from quorum_api.knowledge_db import KBChunkRecord, KBDocumentRecord
from quorum_api.observability.cache import get_read_only_cache
from quorum_api.security.audit import record_security_event


def _to_doc_out(doc: KBDocumentRecord) -> KBDocumentOut:
    return KBDocumentOut(
        document_id=doc.document_id,
        tenant_id=doc.tenant_id,
        doc_key=doc.doc_key,
        title=doc.title,
        category=doc.category,  # type: ignore[arg-type]
        source_format=doc.source_format,  # type: ignore[arg-type]
        access_level=doc.access_level,  # type: ignore[arg-type]
        version_number=doc.version_number,
        policy_version=doc.policy_version,
        content_hash=doc.content_hash,
        status=doc.status,  # type: ignore[arg-type]
        is_synthetic_policy=doc.is_synthetic_policy,
        clause_ids=list(doc.clause_ids_json or []),
        effective_from=doc.effective_from,
        expires_at=doc.expires_at,
        chunk_count=doc.chunk_count,
        embedding_provider=doc.embedding_provider,
        injection_flagged=doc.injection_flagged,
        created_by=doc.created_by,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def ingest_kb_document(
    db: Session,
    *,
    tenant_id: str,
    actor_user_id: str,
    actor_role: str,
    doc_key: str,
    title: str,
    filename: str,
    raw_bytes: bytes,
    category: KBDocumentCategory = "support_policy",
    access_level: KBAccessLevel = "internal",
    policy_version: str = "2026.12-synthetic-v1",
    is_synthetic_policy: bool = True,
    content_type: str | None = None,
    explicit_format: KBDocFormat | None = None,
    effective_from: datetime | None = None,
    expires_at: datetime | None = None,
    supersede_previous: bool = True,
) -> KBDocumentOut:
    """Validate, parse, hash, version, chunk, embed, and store a tenant-scoped KB document."""
    parsed = parse_kb_document(
        filename=filename,
        raw_bytes=raw_bytes,
        content_type=content_type,
        explicit_format=explicit_format,
    )

    now = utcnow()
    eff_from = _as_utc(effective_from) or now
    exp_at = _as_utc(expires_at)

    if exp_at is not None and exp_at <= eff_from:
        raise HTTPException(status_code=422, detail="expires_at must be strictly after effective_from")

    # Content-hash deduplication on identical active version for same doc_key & policy_version
    existing_same = (
        db.query(KBDocumentRecord)
        .filter(
            KBDocumentRecord.tenant_id == tenant_id,
            KBDocumentRecord.doc_key == doc_key,
            KBDocumentRecord.content_hash == parsed.content_hash,
            KBDocumentRecord.status == "ACTIVE",
        )
        .first()
    )
    if existing_same is not None:
        return _to_doc_out(existing_same)

    max_ver = (
        db.query(func.max(KBDocumentRecord.version_number))
        .filter(KBDocumentRecord.tenant_id == tenant_id, KBDocumentRecord.doc_key == doc_key)
        .scalar()
    ) or 0
    next_ver = int(max_ver) + 1

    if supersede_previous and max_ver > 0:
        prev_docs = (
            db.query(KBDocumentRecord)
            .filter(
                KBDocumentRecord.tenant_id == tenant_id,
                KBDocumentRecord.doc_key == doc_key,
                KBDocumentRecord.status == "ACTIVE",
            )
            .all()
        )
        prev_chunk_ids: list[str] = []
        for pd in prev_docs:
            pd.status = "SUPERSEDED"
            pd.updated_at = now
            chks = db.query(KBChunkRecord).filter(KBChunkRecord.document_id == pd.document_id).all()
            for c in chks:
                c.status = "SUPERSEDED"
                prev_chunk_ids.append(c.chunk_id)
        remove_pgvector_document_chunks(db, chunk_ids=prev_chunk_ids)

    provider = active_embedding_provider()
    drafts = build_metadata_chunks(parsed)
    embeddings = provider.embed_batch([d.content_text for d in drafts])

    doc_status = "EXPIRED" if (exp_at is not None and exp_at <= now) else "ACTIVE"
    doc_id = f"KBDOC-{uuid.uuid4().hex[:10].upper()}"
    doc = KBDocumentRecord(
        document_id=doc_id,
        tenant_id=tenant_id,
        doc_key=doc_key,
        title=title.strip()[:256],
        category=category,
        source_format=parsed.source_format,
        access_level=access_level,
        version_number=next_ver,
        policy_version=policy_version,
        content_hash=parsed.content_hash,
        raw_normalized_text=parsed.normalized_text,
        status=doc_status,
        is_synthetic_policy=is_synthetic_policy,
        clause_ids_json=parsed.clause_ids,
        effective_from=eff_from,
        expires_at=exp_at,
        chunk_count=len(drafts),
        embedding_provider=provider.provider_name,
        injection_flagged=parsed.injection_flagged,
        created_by=actor_user_id,
        created_at=now,
        updated_at=now,
    )
    db.add(doc)
    db.flush()

    chunk_rows: list[KBChunkRecord] = []
    for d, vec in zip(drafts, embeddings, strict=True):
        chk = KBChunkRecord(
            chunk_id=f"KBCHK-{uuid.uuid4().hex[:10].upper()}",
            document_id=doc_id,
            tenant_id=tenant_id,
            access_level=access_level,
            category=category,
            status=doc_status,
            effective_from=eff_from,
            expires_at=exp_at,
            chunk_index=d.chunk_index,
            clause_id=d.clause_id,
            section_title=d.section_title,
            page_number=d.page_number,
            content_text=d.content_text,
            content_hash=d.content_hash,
            token_count=d.token_count,
            tokens_json=d.tokens,
            embedding_json=vec,
            metadata_json={
                "doc_key": doc_key,
                "version_number": next_ver,
                "policy_version": policy_version,
                "is_synthetic_policy": is_synthetic_policy,
            },
            created_at=now,
        )
        db.add(chk)
        chunk_rows.append(chk)

    if doc_status == "ACTIVE":
        sync_pgvector_chunks(db, chunks=chunk_rows, dimensions=provider.dimensions)

    record_security_event(
        db,
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        actor_role=actor_role,
        event_type="KB_DOCUMENT_INGESTED",
        resource_type="kb_document",
        resource_id=doc_id,
        outcome="ALLOWED",
        metadata={
            "doc_key": doc_key,
            "version_number": next_ver,
            "chunk_count": len(chunk_rows),
            "injection_flagged": parsed.injection_flagged,
        },
    )
    db.commit()
    db.refresh(doc)
    get_read_only_cache().invalidate_prefix(f"kb_search:{tenant_id}:")
    return _to_doc_out(doc)


def reindex_kb_document(
    db: Session,
    *,
    tenant_id: str,
    document_id: str,
    actor_user_id: str,
    actor_role: str,
) -> KBDocumentOut:
    """Re-parse, re-chunk, and re-embed an existing tenant KB document using current settings."""
    doc = (
        db.query(KBDocumentRecord)
        .filter(
            KBDocumentRecord.tenant_id == tenant_id,
            KBDocumentRecord.document_id == document_id,
        )
        .first()
    )
    if doc is None:
        raise HTTPException(status_code=404, detail="KB document not found")
    if doc.status == "DELETED":
        raise HTTPException(status_code=409, detail="Cannot re-index a deleted KB document")

    old_chunks = db.query(KBChunkRecord).filter(KBChunkRecord.document_id == doc.document_id).all()
    remove_pgvector_document_chunks(db, chunk_ids=[c.chunk_id for c in old_chunks])
    db.query(KBChunkRecord).filter(KBChunkRecord.document_id == doc.document_id).delete()

    parsed = parse_kb_document(
        filename=f"{doc.doc_key}.md",
        raw_bytes=doc.raw_normalized_text.encode("utf-8"),
        explicit_format="markdown",
    )
    provider = active_embedding_provider()
    drafts = build_metadata_chunks(parsed)
    embeddings = provider.embed_batch([d.content_text for d in drafts])
    now = utcnow()

    new_chunks: list[KBChunkRecord] = []
    for d, vec in zip(drafts, embeddings, strict=True):
        chk = KBChunkRecord(
            chunk_id=f"KBCHK-{uuid.uuid4().hex[:10].upper()}",
            document_id=doc.document_id,
            tenant_id=tenant_id,
            access_level=doc.access_level,
            category=doc.category,
            status=doc.status,
            effective_from=doc.effective_from,
            expires_at=doc.expires_at,
            chunk_index=d.chunk_index,
            clause_id=d.clause_id,
            section_title=d.section_title,
            page_number=d.page_number,
            content_text=d.content_text,
            content_hash=d.content_hash,
            token_count=d.token_count,
            tokens_json=d.tokens,
            embedding_json=vec,
            metadata_json={"reindexed_at": now.isoformat(), "doc_key": doc.doc_key},
            created_at=now,
        )
        db.add(chk)
        new_chunks.append(chk)

    doc.chunk_count = len(new_chunks)
    doc.embedding_provider = provider.provider_name
    doc.updated_at = now
    if doc.status == "ACTIVE":
        sync_pgvector_chunks(db, chunks=new_chunks, dimensions=provider.dimensions)

    record_security_event(
        db,
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        actor_role=actor_role,
        event_type="PRIVILEGED_ACTION",
        resource_type="kb_document",
        resource_id=doc.document_id,
        outcome="ALLOWED",
        metadata={"action": "reindex", "chunk_count": len(new_chunks)},
    )
    db.commit()
    db.refresh(doc)
    get_read_only_cache().invalidate_prefix(f"kb_search:{tenant_id}:")
    return _to_doc_out(doc)


def delete_kb_document(
    db: Session,
    *,
    tenant_id: str,
    document_id: str,
    actor_user_id: str,
    actor_role: str,
) -> KBDocumentOut:
    """Mark a KB document DELETED and remove its chunks from active/pgvector retrieval."""
    doc = (
        db.query(KBDocumentRecord)
        .filter(
            KBDocumentRecord.tenant_id == tenant_id,
            KBDocumentRecord.document_id == document_id,
        )
        .first()
    )
    if doc is None:
        raise HTTPException(status_code=404, detail="KB document not found")

    now = utcnow()
    doc.status = "DELETED"
    doc.updated_at = now
    chunks = db.query(KBChunkRecord).filter(KBChunkRecord.document_id == doc.document_id).all()
    for c in chunks:
        c.status = "DELETED"
    remove_pgvector_document_chunks(db, chunk_ids=[c.chunk_id for c in chunks])

    record_security_event(
        db,
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        actor_role=actor_role,
        event_type="PRIVILEGED_ACTION",
        resource_type="kb_document",
        resource_id=doc.document_id,
        outcome="ALLOWED",
        metadata={"action": "delete"},
    )
    db.commit()
    db.refresh(doc)
    get_read_only_cache().invalidate_prefix(f"kb_search:{tenant_id}:")
    return _to_doc_out(doc)


def seed_synthetic_kb_pack(
    db: Session,
    *,
    tenant_id: str,
    actor_user_id: str = "system-kb-seed",
    actor_role: str = "tenant_admin",
) -> list[KBDocumentOut]:
    """Ingest synthetic tenant policy guide and product manual/FAQ Markdown docs into the KB."""
    kb_dir = Path(REPO_ROOT / "policies" / "synthetic_kb")
    specs = [
        (
            "synthetic-support-policies",
            "Synthetic Support Resolution Policy Guide (§4.2, §2.3, §3.1, §5.1, §6.4, §7.2)",
            kb_dir / "synthetic_support_policies.md",
            "support_policy",
            "customer",
        ),
        (
            "synthetic-product-manual-faq",
            "Synthetic Product Manual & Replacement FAQs (§PM-101, §FAQ-201)",
            kb_dir / "product_manual_faq.md",
            "troubleshooting_guide",
            "public",
        ),
    ]
    out: list[KBDocumentOut] = []
    for doc_key, title, path, category, access_level in specs:
        if not path.exists():
            continue
        out.append(
            ingest_kb_document(
                db,
                tenant_id=tenant_id,
                actor_user_id=actor_user_id,
                actor_role=actor_role,
                doc_key=doc_key,
                title=title,
                filename=path.name,
                raw_bytes=path.read_bytes(),
                category=category,  # type: ignore[arg-type]
                access_level=access_level,  # type: ignore[arg-type]
                policy_version="2026.12-synthetic-v1",
                is_synthetic_policy=True,
                explicit_format="markdown",
            )
        )
    return out
