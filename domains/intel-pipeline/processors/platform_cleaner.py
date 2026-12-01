"""L2 processor: dirty-HTML cleaner, Agent-as-Schema-Compiler, platform-native extractor, and late-binding projector."""

from __future__ import annotations

import hashlib
import html
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

import yaml

from contracts.source import RawDocument
from contracts.platform_native import PlatformFieldSpec, PlatformNativeDocument, PlatformSchemaSpec

_SCRIPT_STYLE_RE = re.compile(r"<(script|style|noscript|svg)[^>]*>[\s\S]*?</\1>", re.IGNORECASE)
_BLOCK_TAG_RE = re.compile(r"</?(p|div|br|li|tr|h[1-6]|section|article)[^>]*>", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")


def clean_raw_to_markdown(raw_text: str, *, title: str = "") -> str:
    """Deterministically strip dirty HTML, scripts, entities, and extra whitespace into readable Markdown."""
    text = raw_text or ""
    text = _SCRIPT_STYLE_RE.sub("", text)
    text = _BLOCK_TAG_RE.sub("\n", text)
    text = _HTML_TAG_RE.sub("", text)
    text = html.unescape(text).replace("\xa0", " ")
    lines = [_MULTI_SPACE_RE.sub(" ", line).strip() for line in text.splitlines()]
    cleaned = "\n".join(line for line in lines if line)
    cleaned = _MULTI_NEWLINE_RE.sub("\n\n", cleaned).strip()
    if title and title.strip() and not cleaned.startswith(title.strip()):
        return f"# {title.strip()}\n\n{cleaned}" if cleaned else f"# {title.strip()}"
    return cleaned


def _resolve_path(payload: Mapping[str, Any], path: str) -> Any:
    if not path:
        return None
    cur: Any = payload
    for part in path.split("."):
        if isinstance(cur, Mapping) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def load_platform_schema(schema_path: Path) -> PlatformSchemaSpec:
    data = yaml.safe_load(schema_path.read_text(encoding="utf-8")) or {}
    fields = tuple(
        PlatformFieldSpec(
            name=str(f["name"]),
            source_path=str(f["source_path"]),
            field_type=str(f.get("field_type", "string")),
            description=str(f.get("description", "")),
        )
        for f in (data.get("native_fields") or [])
    )
    return PlatformSchemaSpec(
        platform=str(data["platform"]).strip().lower(),
        schema_version=str(data.get("schema_version", "v1")),
        description=str(data.get("description", "")),
        canonical_target=str(data.get("canonical_target", "market_signal")),
        native_fields=fields,
        canonical_mappings={str(k): str(v) for k, v in (data.get("canonical_mappings") or {}).items()},
    )


def load_all_platform_schemas(schemas_dir: Path) -> dict[str, PlatformSchemaSpec]:
    out: dict[str, PlatformSchemaSpec] = {}
    if not schemas_dir.exists():
        return out
    for p in sorted(schemas_dir.glob("*.yaml")):
        spec = load_platform_schema(p)
        out[spec.platform] = spec
    return out


class PlatformSchemaCompiler:
    """Agent-as-Schema-Compiler: induces a versioned PlatformSchemaSpec from N sample RawDocuments.

    Instead of calling an LLM per row (expensive + schema drift), inspect 10-20 samples once,
    discover stable platform-native fields and types, and emit a deterministic schema + late-binding map.
    """

    def induce_from_samples(
        self,
        platform: str,
        samples: Sequence[RawDocument],
        *,
        canonical_target: str = "market_signal",
        min_coverage: float = 0.5,
    ) -> PlatformSchemaSpec:
        if not samples:
            raise ValueError(f"Cannot induce schema for {platform}: no sample documents provided.")

        key_counts: Counter[str] = Counter()
        key_types: dict[str, Counter[str]] = {}
        for doc in samples:
            payload = doc.raw_payload if isinstance(doc.raw_payload, Mapping) else {}
            for k, v in payload.items():
                if v is None or v == "":
                    continue
                key_counts[k] += 1
                t_name = (
                    "list"
                    if isinstance(v, list)
                    else "integer"
                    if isinstance(v, int) and not isinstance(v, bool)
                    else "number"
                    if isinstance(v, float)
                    else "object"
                    if isinstance(v, dict)
                    else "string"
                )
                key_types.setdefault(k, Counter())[t_name] += 1

        threshold = max(1, int(len(samples) * min_coverage))
        native_fields: list[PlatformFieldSpec] = [
            PlatformFieldSpec(
                name="clean_excerpt",
                source_path="$clean_markdown",
                field_type="string",
                description="去噪后的平台可读原文",
            )
        ]
        for key, count in key_counts.most_common():
            if count < threshold:
                continue
            dominant_type = key_types[key].most_common(1)[0][0]
            norm_name = re.sub(r"[^a-zA-Z0-9_]+", "_", key).strip("_").lower()
            if not norm_name or norm_name == "clean_excerpt":
                continue
            native_fields.append(
                PlatformFieldSpec(
                    name=norm_name,
                    source_path=key,
                    field_type=dominant_type,
                    description=f"Induced from {platform} ({count}/{len(samples)} samples)",
                )
            )

        mappings = {"title": "$title", "url": "$url", "summary": "clean_excerpt"}
        return PlatformSchemaSpec(
            platform=platform.strip().lower(),
            schema_version="v1-induced",
            description=f"Auto-induced native schema for {platform} from {len(samples)} samples",
            canonical_target=canonical_target,
            native_fields=tuple(native_fields),
            canonical_mappings=mappings,
        )


def extract_platform_native(
    raw_doc: RawDocument,
    schema: PlatformSchemaSpec,
) -> PlatformNativeDocument:
    """Clean raw dirty document into readable Markdown + platform-specific structured JSON."""
    clean_md = clean_raw_to_markdown(raw_doc.raw_text, title=raw_doc.title)
    payload = raw_doc.raw_payload if isinstance(raw_doc.raw_payload, Mapping) else {}

    native_structured: dict[str, Any] = {}
    for field_spec in schema.native_fields:
        sp = field_spec.source_path
        if sp == "$title":
            val: Any = raw_doc.title
        elif sp == "$url":
            val = raw_doc.url
        elif sp == "$clean_markdown":
            val = clean_md
        else:
            val = _resolve_path(payload, sp)
            if isinstance(val, str) and ("<" in val and ">" in val):
                val = clean_raw_to_markdown(val)
        if val is not None:
            native_structured[field_spec.name] = val

    nid_seed = f"{raw_doc.doc_id}:{schema.platform}:{schema.schema_version}"
    native_doc_id = "nat_" + hashlib.sha256(nid_seed.encode("utf-8")).hexdigest()[:16]

    return PlatformNativeDocument(
        native_doc_id=native_doc_id,
        doc_id=raw_doc.doc_id,
        platform=schema.platform,
        schema_version=schema.schema_version,
        url=raw_doc.url,
        title=raw_doc.title,
        clean_markdown=clean_md,
        native_structured=native_structured,
        extracted_by="deterministic_schema",
        projected_target=None,
        created_at=datetime.now(timezone.utc).isoformat(),
    )


def project_native_to_canonical(
    native_doc: PlatformNativeDocument,
    schema: PlatformSchemaSpec,
) -> dict[str, Any]:
    """Late-Binding / Schema-on-Use projection from platform-native JSON to canonical business record."""
    projected: dict[str, Any] = {
        "canonical_target": schema.canonical_target,
        "source_platform": native_doc.platform,
        "source_schema_version": native_doc.schema_version,
        "native_doc_id": native_doc.native_doc_id,
        "doc_id": native_doc.doc_id,
        "source_url": native_doc.url,
    }
    for target_field, source_ref in schema.canonical_mappings.items():
        if source_ref.startswith("$const:"):
            projected[target_field] = source_ref[len("$const:") :]
        elif source_ref == "$title":
            projected[target_field] = native_doc.title
        elif source_ref == "$url":
            projected[target_field] = native_doc.url
        elif source_ref == "$clean_markdown":
            projected[target_field] = native_doc.clean_markdown
        else:
            projected[target_field] = native_doc.native_structured.get(source_ref)
    return projected
