"""L1 storage for Silver-Native platform documents (`intel_platform_documents`)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from contracts.platform_native import PlatformNativeDocument
from storage.database import IntelDatabase

_NATIVE_TABLE_DDL = """
CREATE TABLE IF NOT EXISTS intel_platform_documents (
    native_doc_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL,
    platform TEXT NOT NULL,
    schema_version TEXT NOT NULL,
    url TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    clean_markdown TEXT NOT NULL,
    native_structured_json TEXT NOT NULL DEFAULT '{}',
    extracted_by TEXT NOT NULL DEFAULT 'deterministic_schema',
    projected_target TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_native_platform_proj ON intel_platform_documents(platform, projected_target);
"""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class PlatformNativeStore:
    """Stores cleaned original Markdown + per-platform native structured JSON prior to late-binding projection."""

    def __init__(self, db: IntelDatabase) -> None:
        self._db = db
        with self._db.connect() as conn:
            conn.executescript(_NATIVE_TABLE_DDL)

    def upsert(self, doc: PlatformNativeDocument) -> None:
        created = doc.created_at or _utc_now_iso()
        with self._db.connect() as conn:
            conn.execute(
                """
                INSERT INTO intel_platform_documents (
                    native_doc_id, doc_id, platform, schema_version, url, title,
                    clean_markdown, native_structured_json, extracted_by, projected_target, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(native_doc_id) DO UPDATE SET
                    schema_version = excluded.schema_version,
                    clean_markdown = excluded.clean_markdown,
                    native_structured_json = excluded.native_structured_json,
                    extracted_by = excluded.extracted_by
                """,
                (
                    doc.native_doc_id,
                    doc.doc_id,
                    doc.platform,
                    doc.schema_version,
                    doc.url,
                    doc.title,
                    doc.clean_markdown,
                    json.dumps(doc.native_structured, ensure_ascii=False),
                    doc.extracted_by,
                    doc.projected_target,
                    created,
                ),
            )

    def mark_projected(self, native_doc_id: str, target: str) -> None:
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE intel_platform_documents SET projected_target = ? WHERE native_doc_id = ?",
                (target, native_doc_id),
            )

    def list_by_platform(
        self,
        platform: str,
        *,
        unprojected_only: bool = False,
        limit: int = 100,
    ) -> list[PlatformNativeDocument]:
        sql = "SELECT * FROM intel_platform_documents WHERE platform = ?"
        params: list[Any] = [platform]
        if unprojected_only:
            sql += " AND projected_target IS NULL"
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        with self._db.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            PlatformNativeDocument(
                native_doc_id=r["native_doc_id"],
                doc_id=r["doc_id"],
                platform=r["platform"],
                schema_version=r["schema_version"],
                url=r["url"],
                title=r["title"],
                clean_markdown=r["clean_markdown"],
                native_structured=json.loads(r["native_structured_json"] or "{}"),
                extracted_by=r["extracted_by"],
                projected_target=r["projected_target"],
                created_at=r["created_at"],
            )
            for r in rows
        ]
