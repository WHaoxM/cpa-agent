"""Owner-scoped file storage and bounded Document Access (complete / catalog / find / read_window).

Follows OpenCode read.ts & CPA Document Access discipline:
never silently head-slice a document and mark it complete=True.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from contracts import ActorScope

from .parser import parse_document_bytes

_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+)$", re.MULTILINE)


@dataclass(slots=True)
class StoredDocument:
    file_id: str
    owner_key: str
    filename: str
    content_type: str
    char_count: int
    sha256: str
    created_at: str
    parse_status: str = "complete"
    page_count: int = 1
    warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class DocumentSection:
    section_id: str
    title: str
    offset: int
    length: int


class DocumentService:
    """Owner-isolated file repository with explicit completeness semantics."""

    def __init__(self, root_dir: str | Path) -> None:
        self._root = Path(root_dir)
        self._root.mkdir(parents=True, exist_ok=True)

    def _meta_path(self, file_id: str) -> Path:
        return self._root / f"{file_id}.meta.json"

    def _text_path(self, file_id: str) -> Path:
        return self._root / f"{file_id}.txt"

    def ingest_text(
        self,
        actor: ActorScope,
        *,
        filename: str,
        text: str,
        content_type: str = "text/plain",
        parse_status: str = "complete",
        page_count: int = 1,
        warnings: list[str] | None = None,
    ) -> StoredDocument:
        file_id = f"file_{uuid.uuid4().hex[:16]}"
        clean_text = text.replace("\r\n", "\n")
        digest = hashlib.sha256(clean_text.encode("utf-8")).hexdigest()[:16]
        doc = StoredDocument(
            file_id=file_id,
            owner_key=actor.owner_key,
            filename=filename,
            content_type=content_type,
            char_count=len(clean_text),
            sha256=digest,
            created_at=datetime.now(timezone.utc).isoformat(),
            parse_status=parse_status,
            page_count=page_count,
            warnings=list(warnings or []),
        )
        self._text_path(file_id).write_text(clean_text, encoding="utf-8")
        self._meta_path(file_id).write_text(
            json.dumps(
                {
                    "file_id": doc.file_id,
                    "owner_key": doc.owner_key,
                    "filename": doc.filename,
                    "content_type": doc.content_type,
                    "char_count": doc.char_count,
                    "sha256": doc.sha256,
                    "created_at": doc.created_at,
                    "parse_status": doc.parse_status,
                    "page_count": doc.page_count,
                    "warnings": doc.warnings,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return doc

    def ingest_file(
        self,
        actor: ActorScope,
        *,
        filename: str,
        data: bytes,
        content_type: str = "",
    ) -> StoredDocument:
        """Parse PDF/DOCX/XLSX/HTML/text bytes and persist with honest parse_status & warnings."""
        parsed = parse_document_bytes(filename=filename, data=data, content_type=content_type)
        return self.ingest_text(
            actor,
            filename=filename,
            text=parsed.text,
            content_type=parsed.content_type,
            parse_status=parsed.parse_status,
            page_count=parsed.page_count,
            warnings=parsed.warnings,
        )

    def get_document(self, actor: ActorScope, file_id: str) -> tuple[StoredDocument, str] | None:
        meta_path = self._meta_path(file_id)
        text_path = self._text_path(file_id)
        if not meta_path.exists() or not text_path.exists():
            return None
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if meta["owner_key"] != actor.owner_key:
            return None
        meta.setdefault("parse_status", "complete")
        meta.setdefault("page_count", 1)
        meta.setdefault("warnings", [])
        doc = StoredDocument(**meta)
        return doc, text_path.read_text(encoding="utf-8")

    def build_catalog(self, text: str) -> list[DocumentSection]:
        matches = list(_HEADING_RE.finditer(text))
        if not matches:
            return [DocumentSection(section_id="sec_0", title="Document", offset=0, length=len(text))]
        sections: list[DocumentSection] = []
        for idx, m in enumerate(matches):
            start = m.start()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
            sections.append(
                DocumentSection(
                    section_id=f"sec_{idx}",
                    title=m.group(2).strip(),
                    offset=start,
                    length=end - start,
                )
            )
        return sections

    def read_window(
        self,
        actor: ActorScope,
        file_id: str,
        *,
        offset: int = 0,
        max_chars: int = 4000,
    ) -> dict[str, Any]:
        loaded = self.get_document(actor, file_id)
        if loaded is None:
            return {"ok": False, "error": f"Document {file_id!r} not found or not owned by caller."}
        doc, text = loaded
        safe_offset = max(0, min(offset, len(text)))
        window = text[safe_offset : safe_offset + max(1, max_chars)]
        next_offset = safe_offset + len(window)
        has_more = next_offset < len(text)
        complete = safe_offset == 0 and not has_more
        return {
            "ok": True,
            "file_id": doc.file_id,
            "filename": doc.filename,
            "sha256": doc.sha256,
            "offset": safe_offset,
            "returned_chars": len(window),
            "total_chars": len(text),
            "complete": complete,
            "coverage": "complete" if complete else "partial",
            "has_more": has_more,
            "next_offset": next_offset if has_more else None,
            "content": window,
        }

    def find_in_document(
        self,
        actor: ActorScope,
        file_id: str,
        *,
        query: str,
        max_hits: int = 5,
        context_chars: int = 240,
    ) -> dict[str, Any]:
        loaded = self.get_document(actor, file_id)
        if loaded is None:
            return {"ok": False, "error": f"Document {file_id!r} not found or not owned by caller."}
        doc, text = loaded
        needle = query.strip()
        if not needle:
            return {"ok": False, "error": "Query must be non-empty."}
        hits: list[dict[str, Any]] = []
        lower_text = text.lower()
        lower_needle = needle.lower()
        pos = 0
        while len(hits) < max_hits:
            idx = lower_text.find(lower_needle, pos)
            if idx == -1:
                break
            start = max(0, idx - context_chars)
            end = min(len(text), idx + len(needle) + context_chars)
            hits.append({"offset": idx, "excerpt": text[start:end]})
            pos = idx + len(needle)
        return {
            "ok": True,
            "file_id": doc.file_id,
            "filename": doc.filename,
            "query": needle,
            "hit_count": len(hits),
            "complete": False,  # Search hits NEVER imply full document coverage
            "coverage": "partial",
            "hits": hits,
        }

    def materialize_for_context(
        self,
        actor: ActorScope,
        file_id: str,
        *,
        inline_budget_chars: int,
    ) -> dict[str, Any]:
        """Inline complete text if <= budget; otherwise emit catalog + explicit partial notice."""
        loaded = self.get_document(actor, file_id)
        if loaded is None:
            return {
                "ok": False,
                "file_id": file_id,
                "error": "Document not found or access denied.",
            }
        doc, text = loaded
        if len(text) <= inline_budget_chars:
            is_complete = doc.parse_status == "complete"
            return {
                "ok": True,
                "file_id": doc.file_id,
                "filename": doc.filename,
                "complete": is_complete,
                "coverage": "complete" if is_complete else f"parsed_{doc.parse_status}",
                "parse_status": doc.parse_status,
                "page_count": doc.page_count,
                "warnings": doc.warnings,
                "total_chars": len(text),
                "content": text,
            }
        sections = self.build_catalog(text)
        return {
            "ok": True,
            "file_id": doc.file_id,
            "filename": doc.filename,
            "complete": False,
            "coverage": "catalog_only",
            "parse_status": doc.parse_status,
            "page_count": doc.page_count,
            "warnings": doc.warnings,
            "total_chars": len(text),
            "inline_budget_chars": inline_budget_chars,
            "sections": [
                {"section_id": s.section_id, "title": s.title, "offset": s.offset, "length": s.length}
                for s in sections[:20]
            ],
            "instruction": (
                "Document exceeds inline budget. It has NOT been read in full. "
                "Use read_document(file_id=..., mode='read', offset=...) or mode='find' to inspect needed sections."
            ),
        }
