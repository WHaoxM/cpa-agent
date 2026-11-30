"""LLM Wiki Memory Layer (`wiki/<domain>/<slug>.md`) backed by SQLite FTS5 + Revisions + Markdown Vault.

Design:
- Sits as the L2 structured knowledge base beneath L1 hot memory (`USER.md` / `MEMORY.md`).
- Dual-write: authoritative SQLite tables (`wiki_pages`, `wiki_revisions`, `wiki_fts`) atomically
  synced to human-readable `<data_dir>/memory/<tenant>/<user>/wiki/`:
    - `INDEX.md`           auto-generated domain directory (compact summary frozen into L1 prefix)
    - `LOG.md`             append-only compilation log
    - `<domain>/<slug>.md` Markdown page with YAML frontmatter & source provenance
- Domain governance: soft-guidance (compiler reads existing `INDEX.md` first) + hard cap
  (`max_domains=12` per user) to prevent folder fragmentation while staying domain-agnostic.
- Security: every write runs through `scan_memory_security()` before persistence.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Literal

from contracts import ActorScope

from .store import scan_memory_security

_SAFE_SEGMENT = re.compile(r"[^A-Za-z0-9._-]+")
_SLUG_INVALID = re.compile(r"[^a-z0-9_-]+")
_DEFAULT_MAX_DOMAINS = 12


def normalize_slug(raw: str, *, fallback: str = "general") -> str:
    cleaned = raw.strip().lower().replace(" ", "-").replace("/", "-")
    cleaned = _SLUG_INVALID.sub("-", cleaned).strip("-_")
    return (cleaned[:48] or fallback).strip("-_") or fallback


@dataclass(slots=True)
class WikiPage:
    domain: str
    slug: str
    title: str
    summary: str
    content: str
    tags: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    version: int = 1
    sha256: str = ""
    updated_at: str = ""

    @property
    def page_key(self) -> str:
        return f"{self.domain}/{self.slug}"


class WikiMemoryService:
    """Owner-isolated LLM Wiki vault with SQLite FTS5 search, versioned rollback, and Markdown mirrors."""

    def __init__(
        self,
        root_dir: str | Path,
        *,
        db_path: str | Path | None = None,
        max_domains: int = _DEFAULT_MAX_DOMAINS,
    ) -> None:
        self._root = Path(root_dir)
        self._root.mkdir(parents=True, exist_ok=True)
        self._db_path = Path(db_path) if db_path else (self._root / "memory.db")
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._max_domains = max(2, max_domains)
        self._lock = threading.RLock()
        self._init_schema()

    @property
    def db_path(self) -> Path:
        return self._db_path

    @property
    def max_domains(self) -> int:
        return self._max_domains

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(str(self._db_path), timeout=30.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS wiki_pages (
                    owner_key TEXT NOT NULL,
                    domain TEXT NOT NULL,
                    slug TEXT NOT NULL,
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    sources_json TEXT NOT NULL DEFAULT '[]',
                    version INTEGER NOT NULL DEFAULT 1,
                    sha256 TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (owner_key, domain, slug)
                );

                CREATE TABLE IF NOT EXISTS wiki_revisions (
                    rev_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    owner_key TEXT NOT NULL,
                    domain TEXT NOT NULL,
                    slug TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tags_json TEXT NOT NULL,
                    sources_json TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    source_ref TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_wiki_rev_page
                    ON wiki_revisions(owner_key, domain, slug, version DESC);

                CREATE VIRTUAL TABLE IF NOT EXISTS wiki_fts USING fts5(
                    owner_key UNINDEXED,
                    domain UNINDEXED,
                    slug UNINDEXED,
                    title,
                    summary,
                    content,
                    tags,
                    tokenize='unicode61'
                );
                """
            )

    def _safe(self, raw: str) -> str:
        return _SAFE_SEGMENT.sub("_", raw.strip()) or "default"

    def wiki_dir(self, actor: ActorScope) -> Path:
        d = self._root / self._safe(actor.tenant_id) / self._safe(actor.user_id) / "wiki"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _row_to_page(self, row: sqlite3.Row) -> WikiPage:
        return WikiPage(
            domain=row["domain"],
            slug=row["slug"],
            title=row["title"],
            summary=row["summary"],
            content=row["content"],
            tags=json.loads(row["tags_json"] or "[]"),
            sources=json.loads(row["sources_json"] or "[]"),
            version=int(row["version"]),
            sha256=row["sha256"],
            updated_at=row["updated_at"],
        )

    def list_domains(self, actor: ActorScope) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT domain, COUNT(*) AS page_count, MAX(updated_at) AS last_updated
                FROM wiki_pages
                WHERE owner_key = ?
                GROUP BY domain
                ORDER BY domain ASC
                """,
                (actor.owner_key,),
            ).fetchall()
        return [
            {"domain": r["domain"], "page_count": int(r["page_count"]), "last_updated": r["last_updated"]}
            for r in rows
        ]

    def list_pages(self, actor: ActorScope, *, domain: str | None = None) -> list[WikiPage]:
        with self._connect() as conn:
            if domain:
                norm_dom = normalize_slug(domain)
                rows = conn.execute(
                    """
                    SELECT * FROM wiki_pages
                    WHERE owner_key = ? AND domain = ?
                    ORDER BY slug ASC
                    """,
                    (actor.owner_key, norm_dom),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM wiki_pages
                    WHERE owner_key = ?
                    ORDER BY domain ASC, slug ASC
                    """,
                    (actor.owner_key,),
                ).fetchall()
        return [self._row_to_page(r) for r in rows]

    def read_page(self, actor: ActorScope, *, domain: str, slug: str) -> WikiPage | None:
        norm_dom = normalize_slug(domain)
        norm_slug = normalize_slug(slug)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM wiki_pages WHERE owner_key = ? AND domain = ? AND slug = ?",
                (actor.owner_key, norm_dom, norm_slug),
            ).fetchone()
        return self._row_to_page(row) if row else None

    def write_page(
        self,
        actor: ActorScope,
        *,
        domain: str,
        slug: str,
        title: str,
        content: str,
        summary: str = "",
        tags: list[str] | None = None,
        source: str = "",
        mode: Literal["upsert", "append"] = "upsert",
    ) -> WikiPage:
        norm_dom = normalize_slug(domain)
        norm_slug = normalize_slug(slug)
        clean_title = title.strip() or norm_slug.replace("-", " ").title()
        clean_content = content.strip()
        clean_summary = summary.strip() or (clean_content.splitlines()[0][:140] if clean_content else clean_title)

        for field_text in (clean_title, clean_summary, clean_content):
            threat = scan_memory_security(field_text)
            if threat:
                raise ValueError(threat)

        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM wiki_pages WHERE owner_key = ? AND domain = ? AND slug = ?",
                (actor.owner_key, norm_dom, norm_slug),
            ).fetchone()

            if existing is None:
                # Enforce per-user top-level domain cap when creating a brand new domain folder.
                domain_rows = conn.execute(
                    "SELECT DISTINCT domain FROM wiki_pages WHERE owner_key = ?",
                    (actor.owner_key,),
                ).fetchall()
                existing_domains = {r["domain"] for r in domain_rows}
                if norm_dom not in existing_domains and len(existing_domains) >= self._max_domains:
                    raise ValueError(
                        f"Wiki domain limit reached ({len(existing_domains)}/{self._max_domains}). "
                        f"Reuse one of existing domains {sorted(existing_domains)} instead of creating '{norm_dom}'."
                    )

            if existing is not None:
                prev_version = int(existing["version"])
                prev_tags = json.loads(existing["tags_json"] or "[]")
                prev_sources = json.loads(existing["sources_json"] or "[]")
                final_content = (
                    (existing["content"].rstrip() + "\n\n" + clean_content).strip()
                    if mode == "append" and clean_content
                    else clean_content
                )
                merged_tags = sorted({*prev_tags, *(t.strip() for t in (tags or []) if t.strip())})
                merged_sources = list(dict.fromkeys([*prev_sources, *([source.strip()] if source.strip() else [])]))[-20:]
                version = prev_version + 1
                op = "append" if mode == "append" else "update"
            else:
                final_content = clean_content
                merged_tags = sorted({t.strip() for t in (tags or []) if t.strip()})
                merged_sources = [source.strip()] if source.strip() else []
                version = 1
                op = "create"

            digest = hashlib.sha256(final_content.encode("utf-8")).hexdigest()[:16]
            tags_json = json.dumps(merged_tags, ensure_ascii=False)
            sources_json = json.dumps(merged_sources, ensure_ascii=False)

            conn.execute(
                """
                INSERT INTO wiki_pages (
                    owner_key, domain, slug, title, summary, content,
                    tags_json, sources_json, version, sha256, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(owner_key, domain, slug) DO UPDATE SET
                    title=excluded.title,
                    summary=excluded.summary,
                    content=excluded.content,
                    tags_json=excluded.tags_json,
                    sources_json=excluded.sources_json,
                    version=excluded.version,
                    sha256=excluded.sha256,
                    updated_at=excluded.updated_at
                """,
                (
                    actor.owner_key,
                    norm_dom,
                    norm_slug,
                    clean_title,
                    clean_summary,
                    final_content,
                    tags_json,
                    sources_json,
                    version,
                    digest,
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO wiki_revisions (
                    owner_key, domain, slug, version, title, summary, content,
                    tags_json, sources_json, operation, source_ref, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    actor.owner_key,
                    norm_dom,
                    norm_slug,
                    version,
                    clean_title,
                    clean_summary,
                    final_content,
                    tags_json,
                    sources_json,
                    op,
                    source.strip(),
                    now,
                ),
            )
            conn.execute(
                "DELETE FROM wiki_fts WHERE owner_key = ? AND domain = ? AND slug = ?",
                (actor.owner_key, norm_dom, norm_slug),
            )
            conn.execute(
                """
                INSERT INTO wiki_fts (owner_key, domain, slug, title, summary, content, tags)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    actor.owner_key,
                    norm_dom,
                    norm_slug,
                    clean_title,
                    clean_summary,
                    final_content,
                    " ".join(merged_tags),
                ),
            )

        page = WikiPage(
            domain=norm_dom,
            slug=norm_slug,
            title=clean_title,
            summary=clean_summary,
            content=final_content,
            tags=merged_tags,
            sources=merged_sources,
            version=version,
            sha256=digest,
            updated_at=now,
        )
        self._sync_page_markdown(actor, page)
        self._rebuild_index_markdown(actor)
        self._append_log_markdown(actor, timestamp=now, operation=op, page_key=page.page_key, source=source, summary=clean_summary)
        return page

    def rollback_page(self, actor: ActorScope, *, domain: str, slug: str, target_version: int) -> WikiPage:
        norm_dom = normalize_slug(domain)
        norm_slug = normalize_slug(slug)
        with self._connect() as conn:
            rev = conn.execute(
                """
                SELECT * FROM wiki_revisions
                WHERE owner_key = ? AND domain = ? AND slug = ? AND version = ?
                """,
                (actor.owner_key, norm_dom, norm_slug, target_version),
            ).fetchone()
        if rev is None:
            raise ValueError(f"Wiki revision v{target_version} not found for '{norm_dom}/{norm_slug}'.")
        return self.write_page(
            actor,
            domain=norm_dom,
            slug=norm_slug,
            title=rev["title"],
            summary=rev["summary"],
            content=rev["content"],
            tags=json.loads(rev["tags_json"] or "[]"),
            source=f"rollback:v{target_version}",
            mode="upsert",
        )

    def list_revisions(self, actor: ActorScope, *, domain: str, slug: str, limit: int = 10) -> list[dict[str, Any]]:
        norm_dom = normalize_slug(domain)
        norm_slug = normalize_slug(slug)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT version, title, summary, operation, source_ref, created_at
                FROM wiki_revisions
                WHERE owner_key = ? AND domain = ? AND slug = ?
                ORDER BY version DESC
                LIMIT ?
                """,
                (actor.owner_key, norm_dom, norm_slug, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def search(
        self,
        actor: ActorScope,
        *,
        query: str,
        domain: str | None = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        needle = query.strip()
        if not needle:
            return []
        dom_filter = normalize_slug(domain) if domain else None
        dom_clause = " AND p.domain = ?" if dom_filter else ""

        with self._connect() as conn:
            rows: list[sqlite3.Row] = []
            tokens = [tok for tok in needle.replace('"', " ").split() if tok]
            if tokens:
                fts_query = " OR ".join(f'"{t}"' for t in tokens[:8])
                params: list[Any] = [fts_query, actor.owner_key]
                if dom_filter:
                    params.append(dom_filter)
                params.append(limit)
                try:
                    rows = conn.execute(
                        f"""
                        SELECT p.domain, p.slug, p.title, p.summary, p.version, p.updated_at,
                               substr(p.content, 1, 240) AS excerpt
                        FROM wiki_fts f
                        JOIN wiki_pages p
                          ON p.owner_key = f.owner_key AND p.domain = f.domain AND p.slug = f.slug
                        WHERE wiki_fts MATCH ? AND f.owner_key = ?{dom_clause}
                        ORDER BY bm25(wiki_fts) ASC
                        LIMIT ?
                        """,
                        params,
                    ).fetchall()
                except sqlite3.OperationalError:
                    rows = []

            if not rows:
                like = f"%{needle}%"
                params2: list[Any] = [actor.owner_key]
                if dom_filter:
                    params2.append(dom_filter)
                params2.extend([like, like, like, like, limit])
                rows = conn.execute(
                    f"""
                    SELECT domain, slug, title, summary, version, updated_at,
                           substr(content, 1, 240) AS excerpt
                    FROM wiki_pages p
                    WHERE p.owner_key = ?{dom_clause}
                      AND (p.title LIKE ? OR p.summary LIKE ? OR p.content LIKE ? OR p.tags_json LIKE ?)
                    ORDER BY p.updated_at DESC
                    LIMIT ?
                    """,
                    params2,
                ).fetchall()

        return [
            {
                "domain": r["domain"],
                "slug": r["slug"],
                "page_key": f"{r['domain']}/{r['slug']}",
                "title": r["title"],
                "summary": r["summary"],
                "excerpt": r["excerpt"],
                "version": int(r["version"]),
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def build_compact_index(self, actor: ActorScope, *, max_chars: int = 1400) -> str:
        """Build a concise domain tree for freezing into the L1 static System Prefix."""
        pages = self.list_pages(actor)
        if not pages:
            return ""
        grouped: dict[str, list[WikiPage]] = {}
        for p in pages:
            grouped.setdefault(p.domain, []).append(p)

        lines = [
            f"### Wiki Knowledge Index ({len(grouped)}/{self._max_domains} domains, {len(pages)} pages — use `wiki_read` / `wiki_search` for details)"
        ]
        for dom in sorted(grouped):
            items = grouped[dom]
            lines.append(f"- **{dom}/** ({len(items)}):")
            for p in items[:8]:
                lines.append(f"  - `[[{p.domain}/{p.slug}]]` {p.title}: {p.summary[:90]}")
            if len(items) > 8:
                lines.append(f"  - ... (+{len(items) - 8} more in `{dom}/`)")

        rendered = "\n".join(lines)
        if len(rendered) > max_chars:
            rendered = rendered[: max(200, max_chars - 40)].rstrip() + "\n...[wiki index truncated; use `wiki_search`]"
        return rendered

    def read_index_markdown(self, actor: ActorScope) -> str:
        p = self.wiki_dir(actor) / "INDEX.md"
        if p.exists():
            return p.read_text(encoding="utf-8")
        return "# Wiki Index\n\n(empty)\n"

    def read_log_markdown(self, actor: ActorScope, *, tail_lines: int = 30) -> str:
        p = self.wiki_dir(actor) / "LOG.md"
        if not p.exists():
            return ""
        lines = p.read_text(encoding="utf-8").splitlines()
        return "\n".join(lines[-tail_lines:])

    def _sync_page_markdown(self, actor: ActorScope, page: WikiPage) -> None:
        dom_dir = self.wiki_dir(actor) / page.domain
        dom_dir.mkdir(parents=True, exist_ok=True)
        frontmatter = [
            "---",
            f"title: {json.dumps(page.title, ensure_ascii=False)}",
            f"domain: {page.domain}",
            f"slug: {page.slug}",
            f"summary: {json.dumps(page.summary, ensure_ascii=False)}",
            f"tags: {json.dumps(page.tags, ensure_ascii=False)}",
            f"sources: {json.dumps(page.sources, ensure_ascii=False)}",
            f"version: {page.version}",
            f"updated_at: {page.updated_at}",
            "---",
            "",
            f"# {page.title}",
            "",
            page.content,
            "",
        ]
        target = dom_dir / f"{page.slug}.md"
        tmp = target.with_suffix(".md.tmp")
        tmp.write_text("\n".join(frontmatter), encoding="utf-8")
        tmp.replace(target)

    def _rebuild_index_markdown(self, actor: ActorScope) -> None:
        pages = self.list_pages(actor)
        grouped: dict[str, list[WikiPage]] = {}
        for p in pages:
            grouped.setdefault(p.domain, []).append(p)
        lines = [
            "# Personal Wiki Index",
            "",
            f"- Domains: {len(grouped)} / {self._max_domains}",
            f"- Pages: {len(pages)}",
            "",
        ]
        for dom in sorted(grouped):
            lines.append(f"## {dom}/")
            for p in grouped[dom]:
                lines.append(f"- [[{p.domain}/{p.slug}]] — **{p.title}** (v{p.version}): {p.summary}")
            lines.append("")
        idx_path = self.wiki_dir(actor) / "INDEX.md"
        tmp = idx_path.with_suffix(".md.tmp")
        tmp.write_text("\n".join(lines), encoding="utf-8")
        tmp.replace(idx_path)

    def _append_log_markdown(
        self,
        actor: ActorScope,
        *,
        timestamp: str,
        operation: str,
        page_key: str,
        source: str,
        summary: str,
    ) -> None:
        log_path = self.wiki_dir(actor) / "LOG.md"
        entry = f"- `{timestamp}` | **{operation}** | `[[{page_key}]]` | src=`{source or 'manual'}` | {summary[:120]}\n"
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(entry)
