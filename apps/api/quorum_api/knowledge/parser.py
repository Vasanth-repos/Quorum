from __future__ import annotations

import hashlib
import io
import re
import unicodedata
from dataclasses import dataclass, field
from html.parser import HTMLParser

from fastapi import HTTPException, status
from pypdf import PdfReader
from quorum_contracts import KBDocFormat
from quorum_integrations import LocalTestMalwareScanner

from quorum_api.config import settings
from quorum_api.intake.classifier_agent import scan_untrusted_content

_MALWARE_SCANNER = LocalTestMalwareScanner()

CLAUSE_RE = re.compile(r"(§\s*[A-Za-z0-9]+(?:[.\-][A-Za-z0-9]+)*)")

APPROVED_HTML_TAGS = frozenset(
    {
        "html",
        "head",
        "title",
        "body",
        "main",
        "article",
        "section",
        "header",
        "footer",
        "h1",
        "h2",
        "h3",
        "h4",
        "p",
        "ul",
        "ol",
        "li",
        "table",
        "thead",
        "tbody",
        "tr",
        "th",
        "td",
        "strong",
        "b",
        "em",
        "i",
        "code",
        "pre",
        "blockquote",
        "br",
        "hr",
    }
)
BLOCK_DROP_TAGS = frozenset({"script", "style", "iframe", "object", "embed", "svg"})
HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4"})

EXT_TO_FORMAT: dict[str, KBDocFormat] = {
    ".pdf": "pdf",
    ".md": "markdown",
    ".markdown": "markdown",
    ".txt": "text",
    ".html": "html",
    ".htm": "html",
}

ALLOWED_MIME_BY_FORMAT: dict[KBDocFormat, set[str]] = {
    "pdf": {"application/pdf", "application/octet-stream"},
    "markdown": {"text/markdown", "text/x-markdown", "text/plain", "application/octet-stream"},
    "text": {"text/plain", "application/octet-stream"},
    "html": {"text/html", "application/xhtml+xml", "text/plain"},
}


@dataclass
class ParsedSection:
    section_title: str | None
    clause_id: str | None
    page_number: int | None
    text: str


@dataclass
class ParsedDocument:
    source_format: KBDocFormat
    normalized_text: str
    content_hash: str
    clause_ids: list[str] = field(default_factory=list)
    sections: list[ParsedSection] = field(default_factory=list)
    injection_flagged: bool = False


class _ApprovedHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._drop_depth = 0
        self.lines: list[str] = []
        self.current_buf: list[str] = []
        self.unsafe_tags_found: list[str] = []

    def _flush(self, prefix: str = "") -> None:
        text = " ".join(" ".join(self.current_buf).split()).strip()
        self.current_buf.clear()
        if text:
            self.lines.append(f"{prefix}{text}")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        for k, v in attrs:
            if k.lower().startswith("on") or (v and "javascript:" in v.lower()):
                self.unsafe_tags_found.append(f"attr:{k}")
        if t in BLOCK_DROP_TAGS:
            self._drop_depth += 1
            self.unsafe_tags_found.append(t)
            return
        if t not in APPROVED_HTML_TAGS:
            self.unsafe_tags_found.append(t)
            return
        if self._drop_depth > 0:
            return
        if t in HEADING_TAGS or t in {"p", "li", "tr", "section", "article", "br"}:
            self._flush()
        if t in HEADING_TAGS:
            self.current_buf.append("##")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in BLOCK_DROP_TAGS and self._drop_depth > 0:
            self._drop_depth -= 1
            return
        if self._drop_depth > 0:
            return
        if t in HEADING_TAGS or t in {"p", "li", "tr", "section", "article"}:
            self._flush()

    def handle_data(self, data: str) -> None:
        if self._drop_depth > 0:
            return
        if data:
            self.current_buf.append(data)

    def get_markdownish_text(self) -> str:
        self._flush()
        return "\n".join(self.lines).strip()


def normalize_doc_text(text: str) -> str:
    nfkc = unicodedata.normalize("NFKC", text or "")
    cleaned = "".join(ch if (ch >= " " or ch in "\n\t") else " " for ch in nfkc)
    lines = [" ".join(line.split()) for line in cleaned.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def extract_clause_id(text: str) -> str | None:
    m = CLAUSE_RE.search(text or "")
    if not m:
        return None
    return m.group(1).replace(" ", "")


def infer_format_and_validate(
    *,
    filename: str,
    content_type: str | None,
    raw_bytes: bytes,
    explicit_format: KBDocFormat | None = None,
) -> KBDocFormat:
    if not raw_bytes:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Empty document upload")
    if len(raw_bytes) > settings.quorum_max_attachment_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Document exceeds limit of {settings.quorum_max_attachment_bytes} bytes",
        )

    scan = _MALWARE_SCANNER.scan_bytes(
        filename=filename,
        content_type=content_type or "application/octet-stream",
        data=raw_bytes,
    )
    if not scan.clean:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Document rejected by malware scanner ({scan.engine}): {scan.threat_name}",
        )

    suffix = ""
    if "." in filename:
        suffix = "." + filename.rsplit(".", 1)[-1].lower().strip()
    fmt = explicit_format or EXT_TO_FORMAT.get(suffix)
    if fmt is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unsupported KB format for '{filename}'. Allowed: pdf, markdown, text, html",
        )

    if content_type:
        ct = content_type.split(";")[0].strip().lower()
        if ct and ct not in ALLOWED_MIME_BY_FORMAT[fmt]:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Content-Type '{ct}' does not match format '{fmt}'",
            )

    if fmt == "pdf" and not raw_bytes.startswith(b"%PDF-"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid PDF header magic bytes",
        )
    return fmt


def parse_kb_document(
    *,
    filename: str,
    raw_bytes: bytes,
    content_type: str | None = None,
    explicit_format: KBDocFormat | None = None,
) -> ParsedDocument:
    """Validate, scan, parse, normalize, and hash PDF, Markdown, text, or approved HTML documents."""
    fmt = infer_format_and_validate(
        filename=filename,
        content_type=content_type,
        raw_bytes=raw_bytes,
        explicit_format=explicit_format,
    )

    sections: list[ParsedSection] = []
    if fmt == "pdf":
        reader = PdfReader(io.BytesIO(raw_bytes))
        page_texts: list[str] = []
        for idx, page in enumerate(reader.pages, start=1):
            p_text = normalize_doc_text(page.extract_text() or "")
            if not p_text:
                continue
            page_texts.append(p_text)
            first_line = p_text.splitlines()[0][:160]
            sections.append(
                ParsedSection(
                    section_title=first_line,
                    clause_id=extract_clause_id(p_text),
                    page_number=idx,
                    text=p_text,
                )
            )
        norm_text = "\n\n".join(page_texts).strip()
    elif fmt == "html":
        decoded = raw_bytes.decode("utf-8", errors="replace")
        html_parser = _ApprovedHTMLParser()
        html_parser.feed(decoded)
        html_parser.close()
        if html_parser.unsafe_tags_found:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    "HTML upload contains unapproved or unsafe tags/attributes: "
                    f"{', '.join(sorted(set(html_parser.unsafe_tags_found))[:5])}"
                ),
            )
        norm_text = normalize_doc_text(html_parser.get_markdownish_text())
        sections = _split_markdown_sections(norm_text)
    else:
        decoded = raw_bytes.decode("utf-8", errors="replace")
        # Strip inline raw <script>/on* HTML if slipped into markdown
        if re.search(r"<\s*script\b", decoded, re.I):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Disallowed <script> element inside text/markdown document",
            )
        norm_text = normalize_doc_text(decoded)
        sections = _split_markdown_sections(norm_text)

    if not norm_text:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Document yielded no extractable text",
        )

    clauses: list[str] = []
    for sec in sections:
        if sec.clause_id and sec.clause_id not in clauses:
            clauses.append(sec.clause_id)
    for m in CLAUSE_RE.finditer(norm_text):
        cid = m.group(1).replace(" ", "")
        if cid not in clauses:
            clauses.append(cid)

    content_hash = hashlib.sha256(norm_text.encode("utf-8")).hexdigest()
    fw = scan_untrusted_content(norm_text, [filename])
    return ParsedDocument(
        source_format=fmt,
        normalized_text=norm_text,
        content_hash=content_hash,
        clause_ids=clauses,
        sections=sections,
        injection_flagged=fw.flagged,
    )


def _split_markdown_sections(norm_text: str) -> list[ParsedSection]:
    blocks = re.split(r"(?m)^(?=#{1,3}\s+)", norm_text)
    out: list[ParsedSection] = []
    for blk in blocks:
        blk = blk.strip()
        if not blk:
            continue
        lines = blk.splitlines()
        first = lines[0].lstrip("#").strip() if lines[0].startswith("#") else None
        clause_id = extract_clause_id(first or blk[:200])
        out.append(
            ParsedSection(
                section_title=first[:250] if first else None,
                clause_id=clause_id,
                page_number=None,
                text=blk,
            )
        )
    if not out and norm_text:
        out.append(
            ParsedSection(
                section_title=norm_text.splitlines()[0][:200],
                clause_id=extract_clause_id(norm_text),
                page_number=None,
                text=norm_text,
            )
        )
    return out
