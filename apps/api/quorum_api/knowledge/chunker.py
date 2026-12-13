from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from quorum_api.config import settings
from quorum_api.knowledge.parser import ParsedDocument, extract_clause_id

TOKEN_RE = re.compile(r"[a-z0-9_§\.]+")
STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "is",
        "are",
        "was",
        "were",
        "be",
        "to",
        "of",
        "in",
        "on",
        "for",
        "with",
        "at",
        "by",
        "from",
        "as",
        "if",
        "that",
        "this",
        "it",
    }
)


def tokenize_kb_text(text: str) -> list[str]:
    raw = TOKEN_RE.findall((text or "").lower())
    return [t for t in raw if t not in STOPWORDS]


@dataclass
class ChunkDraft:
    chunk_index: int
    section_title: str | None
    clause_id: str | None
    page_number: int | None
    content_text: str
    content_hash: str
    tokens: list[str]
    token_count: int


def build_metadata_chunks(
    parsed: ParsedDocument,
    *,
    max_chars: int | None = None,
    overlap_chars: int | None = None,
) -> list[ChunkDraft]:
    """Split a parsed KB document into metadata-aware overlapping chunks preserving section & clause IDs."""
    chunk_max = max_chars if max_chars is not None else settings.quorum_kb_chunk_max_chars
    overlap = overlap_chars if overlap_chars is not None else settings.quorum_kb_chunk_overlap_chars

    drafts: list[ChunkDraft] = []
    idx = 0
    for sec in parsed.sections:
        sec_text = sec.text.strip()
        if not sec_text:
            continue
        if len(sec_text) <= chunk_max:
            parts = [sec_text]
        else:
            parts = []
            start = 0
            while start < len(sec_text):
                end = min(len(sec_text), start + chunk_max)
                part = sec_text[start:end].strip()
                if part:
                    parts.append(part)
                if end >= len(sec_text):
                    break
                start = max(start + 1, end - overlap)

        for part in parts:
            tokens = tokenize_kb_text(f"{sec.section_title or ''} {sec.clause_id or ''} {part}")
            drafts.append(
                ChunkDraft(
                    chunk_index=idx,
                    section_title=sec.section_title,
                    clause_id=sec.clause_id or extract_clause_id(part),
                    page_number=sec.page_number,
                    content_text=part,
                    content_hash=hashlib.sha256(part.encode("utf-8")).hexdigest(),
                    tokens=tokens,
                    token_count=len(tokens),
                )
            )
            idx += 1

    return drafts
