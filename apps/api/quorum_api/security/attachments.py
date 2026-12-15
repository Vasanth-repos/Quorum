from __future__ import annotations

import hashlib
import logging
import re
import uuid
from typing import Literal

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import HTTPException, status
from quorum_contracts import AttachmentUploadOut
from quorum_integrations import (
    LocalTestMalwareScanner,
    MalwareScannerAdapter,
    S3StorageClient,
    S3StorageConfig,
)
from sqlalchemy.orm import Session

from quorum_api.config import settings
from quorum_api.db import utcnow
from quorum_api.security.audit import record_security_event
from quorum_api.security_db import CaseAttachmentRecord

ALLOWED_MIME_TYPES: dict[str, set[str]] = {
    "image/png": {".png"},
    "image/jpeg": {".jpg", ".jpeg"},
    "application/pdf": {".pdf"},
    "text/plain": {".txt", ".log"},
}

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_default_malware_scanner = LocalTestMalwareScanner()


def _matches_magic_bytes(content_type: str, data: bytes) -> bool:
    if content_type == "image/png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if content_type == "image/jpeg":
        return data.startswith(b"\xff\xd8\xff")
    if content_type == "application/pdf":
        return data.startswith(b"%PDF-")
    if content_type == "text/plain":
        if b"\x00" in data[:1024]:
            return False
        try:
            data[:2048].decode("utf-8")
            return True
        except UnicodeDecodeError:
            return False
    return False


def _sanitize_filename(filename: str) -> str:
    base = filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    cleaned = _SAFE_FILENAME_RE.sub("_", base).strip("._")
    return cleaned[:120] or "attachment.bin"


def _default_s3_client() -> S3StorageClient:
    return S3StorageClient(
        S3StorageConfig(
            endpoint_url=settings.quorum_s3_endpoint_url,
            bucket=settings.quorum_s3_bucket,
            access_key_id=settings.quorum_s3_access_key_id,
            secret_access_key=settings.quorum_s3_secret_access_key,
            region=settings.quorum_s3_region,
        )
    )


def validate_and_store_attachment(
    db: Session,
    *,
    tenant_id: str,
    ticket_id: str,
    uploaded_by_user_id: str,
    actor_role: str,
    filename: str,
    content_type: str,
    data: bytes,
    scanner: MalwareScannerAdapter | None = None,
    s3_client: S3StorageClient | None = None,
) -> AttachmentUploadOut:
    size_bytes = len(data)
    if size_bytes == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Attachment file is empty.")
    if size_bytes > settings.quorum_max_attachment_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Attachment exceeds maximum allowed size ({settings.quorum_max_attachment_bytes} bytes).",
        )

    normalized_mime = content_type.split(";", 1)[0].strip().lower()
    if normalized_mime not in ALLOWED_MIME_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Unsupported attachment MIME type '{normalized_mime}'.",
        )

    safe_name = _sanitize_filename(filename)
    ext = f".{safe_name.rsplit('.', 1)[-1].lower()}" if "." in safe_name else ""
    if ext not in ALLOWED_MIME_TYPES[normalized_mime]:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Filename extension '{ext}' does not match declared MIME type '{normalized_mime}'.",
        )

    attachment_id = f"ATT-{uuid.uuid4().hex[:10].upper()}"
    sha256_hex = hashlib.sha256(data).hexdigest()

    active_scanner = scanner or _default_malware_scanner
    scan_res = active_scanner.scan_bytes(filename=safe_name, content_type=normalized_mime, data=data)

    quarantine_reason: str | None = None
    scan_status: Literal["CLEAN", "QUARANTINED"] = "CLEAN"
    if not scan_res.clean:
        scan_status = "QUARANTINED"
        quarantine_reason = f"Malware scanner flagged '{scan_res.threat_name}' ({scan_res.engine})"
    elif not _matches_magic_bytes(normalized_mime, data):
        scan_status = "QUARANTINED"
        quarantine_reason = f"File header bytes do not match declared MIME type '{normalized_mime}'"

    s3_key = (
        f"quarantine/tenants/{tenant_id}/tickets/{ticket_id}/{attachment_id}-{safe_name}"
        if scan_status == "QUARANTINED"
        else f"tenants/{tenant_id}/tickets/{ticket_id}/{attachment_id}-{safe_name}"
    )

    storage = s3_client or _default_s3_client()
    try:
        storage.put_bytes(s3_key, data, content_type=normalized_mime)
    except (BotoCoreError, ClientError, OSError) as exc:
        if settings.quorum_env.lower().strip() == "production":
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Attachment object storage is currently unavailable.",
            ) from exc
        logging.getLogger(__name__).warning(
            "S3 storage unavailable in %s mode (%s); persisting metadata fallback key.",
            settings.quorum_env,
            exc,
        )
        s3_key = f"local-fallback/{s3_key}"

    now = utcnow()
    rec = CaseAttachmentRecord(
        attachment_id=attachment_id,
        tenant_id=tenant_id,
        ticket_id=ticket_id,
        uploaded_by_user_id=uploaded_by_user_id,
        filename=safe_name,
        content_type=normalized_mime,
        size_bytes=size_bytes,
        sha256=sha256_hex,
        s3_key=s3_key,
        scan_status=scan_status,
        quarantine_reason=quarantine_reason,
        created_at=now,
    )
    db.add(rec)
    record_security_event(
        db,
        tenant_id=tenant_id,
        actor_user_id=uploaded_by_user_id,
        actor_role=actor_role,
        event_type="ATTACHMENT_QUARANTINED" if scan_status == "QUARANTINED" else "ATTACHMENT_UPLOADED",
        resource_type="case_attachment",
        resource_id=attachment_id,
        outcome="ESCALATED" if scan_status == "QUARANTINED" else "ALLOWED",
        metadata={"ticket_id": ticket_id, "scan_status": scan_status, "size_bytes": size_bytes},
    )
    db.commit()

    return AttachmentUploadOut(
        attachment_id=attachment_id,
        tenant_id=tenant_id,
        ticket_id=ticket_id,
        filename=safe_name,
        content_type=normalized_mime,
        size_bytes=size_bytes,
        sha256=sha256_hex,
        scan_status=scan_status,
        quarantine_reason=quarantine_reason,
        s3_key=s3_key,
        created_at=now,
    )
