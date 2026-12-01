"""L3 pipeline: Bronze Raw -> Silver-Native (per-platform clean Markdown + schema) -> Late-Binding Canonical."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

from contracts.source import RawDocument
from contracts.platform_native import PlatformNativeDocument, PlatformSchemaSpec
from processors.platform_cleaner import (
    PlatformSchemaCompiler,
    extract_platform_native,
    load_all_platform_schemas,
    project_native_to_canonical,
)
from storage.native_store import PlatformNativeStore

_DEFAULT_SCHEMAS_DIR = Path(__file__).resolve().parents[1] / "platform_schemas"


class PlatformNativeIngestPipeline:
    """Two-phase Lakehouse pipeline:
    1) Clean & store platform-native structured documents (preserving unique platform signals + clean Markdown).
    2) Late-bind project into canonical targets only when downstream consumers need them.
    """

    def __init__(
        self,
        native_store: PlatformNativeStore,
        *,
        schemas_dir: Path = _DEFAULT_SCHEMAS_DIR,
    ) -> None:
        self._store = native_store
        self._schemas: dict[str, PlatformSchemaSpec] = load_all_platform_schemas(schemas_dir)
        self._compiler = PlatformSchemaCompiler()

    def get_or_induce_schema(
        self,
        platform: str,
        samples: Sequence[RawDocument],
        *,
        canonical_target: str = "market_signal",
    ) -> PlatformSchemaSpec:
        key = platform.strip().lower()
        if key in self._schemas:
            return self._schemas[key]
        induced = self._compiler.induce_from_samples(key, samples, canonical_target=canonical_target)
        self._schemas[key] = induced
        return induced

    def ingest_to_native(
        self,
        platform: str,
        raw_docs: Sequence[RawDocument],
        *,
        canonical_target: str = "market_signal",
    ) -> list[PlatformNativeDocument]:
        if not raw_docs:
            return []
        schema = self.get_or_induce_schema(platform, raw_docs, canonical_target=canonical_target)
        docs: list[PlatformNativeDocument] = []
        for raw in raw_docs:
            native_doc = extract_platform_native(raw, schema)
            self._store.upsert(native_doc)
            docs.append(native_doc)
        return docs

    def project_platform_on_demand(
        self,
        platform: str,
        *,
        unprojected_only: bool = True,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        key = platform.strip().lower()
        schema = self._schemas.get(key)
        if schema is None:
            raise KeyError(f"No PlatformSchemaSpec registered for platform: {key}")
        native_docs = self._store.list_by_platform(key, unprojected_only=unprojected_only, limit=limit)
        projected_rows: list[dict[str, Any]] = []
        for doc in native_docs:
            row = project_native_to_canonical(doc, schema)
            self._store.mark_projected(doc.native_doc_id, schema.canonical_target)
            projected_rows.append(row)
        return projected_rows
