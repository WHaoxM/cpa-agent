"""Bronze layer store — idempotent raw document archive keyed by content_sha256."""

from __future__ import annotations

import json
from datetime import datetime

from contracts.source import RawDocument, SourceType
from storage.database import IntelDatabase


class BronzeStore:
    def __init__(self, db: IntelDatabase) -> None:
        self.db = db

    def save_document(self, doc: RawDocument) -> tuple[RawDocument, bool]:
        """Insert a raw document idempotently by content_sha256.

        Returns `(doc, is_new)`.
        """
        doc.ensure_identity()
        with self.db.connect() as conn:
            existing = conn.execute(
                "SELECT doc_id FROM intel_raw_documents WHERE content_sha256 = ?",
                (doc.content_sha256,),
            ).fetchone()
            if existing is not None:
                doc.doc_id = existing["doc_id"]
                return doc, False

            conn.execute(
                """
                INSERT INTO intel_raw_documents
                    (doc_id, source_type, source_name, url, title, raw_text, raw_payload_json,
                     content_sha256, published_at, fetched_at, extract_status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    doc.doc_id,
                    doc.source_type.value,
                    doc.source_name,
                    doc.url,
                    doc.title,
                    doc.raw_text,
                    json.dumps(doc.raw_payload, ensure_ascii=False),
                    doc.content_sha256,
                    doc.published_at.isoformat() if doc.published_at else None,
                    doc.fetched_at.isoformat(),
                    doc.extract_status,
                ),
            )
        return doc, True

    def mark_status(self, doc_id: str, status: str) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE intel_raw_documents SET extract_status = ? WHERE doc_id = ?",
                (status, doc_id),
            )

    def count(self) -> int:
        with self.db.connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM intel_raw_documents").fetchone()
            return int(row["cnt"]) if row else 0

    def list_recent(self, *, source_type: SourceType | None = None, limit: int = 50) -> list[RawDocument]:
        if source_type is not None:
            sql = "SELECT * FROM intel_raw_documents WHERE source_type = ? ORDER BY fetched_at DESC LIMIT ?"
            params = (source_type.value, limit)
        else:
            sql = "SELECT * FROM intel_raw_documents ORDER BY fetched_at DESC LIMIT ?"
            params = (limit,)
        with self.db.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        docs: list[RawDocument] = []
        for r in rows:
            docs.append(
                RawDocument(
                    doc_id=r["doc_id"],
                    source_type=SourceType(r["source_type"]),
                    source_name=r["source_name"],
                    url=r["url"],
                    title=r["title"],
                    raw_text=r["raw_text"],
                    raw_payload=json.loads(r["raw_payload_json"] or "{}"),
                    content_sha256=r["content_sha256"],
                    published_at=datetime.fromisoformat(r["published_at"]) if r["published_at"] else None,
                    fetched_at=datetime.fromisoformat(r["fetched_at"]),
                    extract_status=r["extract_status"],
                )
            )
        return docs
