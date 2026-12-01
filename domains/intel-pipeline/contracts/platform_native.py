"""L0 contracts for Platform-Native Silver layer (clean Markdown + per-platform schema + late-binding projection)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class PlatformFieldSpec:
    name: str
    source_path: str  # dot-path in raw_payload or special: "$title", "$url", "$clean_markdown"
    field_type: str = "string"
    description: str = ""


@dataclass(frozen=True)
class PlatformSchemaSpec:
    platform: str
    schema_version: str
    description: str
    canonical_target: str  # "job_posting" | "learning_project" | "market_signal"
    native_fields: tuple[PlatformFieldSpec, ...] = ()
    canonical_mappings: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class PlatformNativeDocument:
    native_doc_id: str
    doc_id: str
    platform: str
    schema_version: str
    url: str
    title: str
    clean_markdown: str
    native_structured: dict[str, Any]
    extracted_by: str = "deterministic_schema"
    projected_target: str | None = None
    created_at: str = ""
