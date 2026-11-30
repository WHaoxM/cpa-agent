"""Durable content-addressed image attachment store & auxiliary vision captioning.

Upstream lineage:
- `deepseek-ai/deepseek-harness` (`2026-07-22-web-multimodal-image-input-and-durable-attachments.md`):
  content-addressed immutable objects under `attachments/v1/objects/<prefix>/<sha256>`,
  strict magic-byte & dimension admission, verified sha256 reads, and lightweight `ImageAttachmentRef`
  references in durable session events (never storing raw base64 in SQLite history).
- `openai/codex` (`codex-rs/core/src/tools/handlers/view_image.rs`):
  sanitized image resize under max byte/dimension limits + `data_url_from_bytes` + explicit refusal
  on text-only routes when no vision fallback is configured.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image

from contracts import ActorScope, ImageAttachmentRef
from services.model import ModelProvider

from .document_store import DocumentService

_SUPPORTED_PIL_FORMATS: dict[str, str] = {
    "PNG": "image/png",
    "JPEG": "image/jpeg",
    "WEBP": "image/webp",
    "GIF": "image/gif",
}
_MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MiB admission cap
_MAX_IMAGE_DIM = 2048


class ImageAttachmentStore:
    """Owner-scoped, content-addressed durable image store with Pillow validation and resize."""

    def __init__(
        self,
        root_dir: str | Path,
        *,
        max_bytes: int = _MAX_IMAGE_BYTES,
        max_dimension: int = _MAX_IMAGE_DIM,
    ) -> None:
        self._root = Path(root_dir)
        self._objects_dir = self._root / "v1" / "objects"
        self._refs_dir = self._root / "v1" / "refs"
        self._objects_dir.mkdir(parents=True, exist_ok=True)
        self._refs_dir.mkdir(parents=True, exist_ok=True)
        self._max_bytes = max_bytes
        self._max_dimension = max_dimension

    def _object_path(self, sha256: str) -> Path:
        return self._objects_dir / sha256[:2] / sha256

    def _ref_path(self, attachment_id: str) -> Path:
        return self._refs_dir / f"{attachment_id}.json"

    def ingest_image(
        self,
        actor: ActorScope,
        *,
        filename: str,
        data: bytes,
    ) -> ImageAttachmentRef:
        if not data:
            raise ValueError("Image payload is empty.")
        if len(data) > self._max_bytes:
            raise ValueError(f"Image exceeds max allowed size ({len(data)} > {self._max_bytes} bytes).")

        try:
            with Image.open(io.BytesIO(data)) as img:
                fmt = (img.format or "").upper()
                if fmt not in _SUPPORTED_PIL_FORMATS:
                    raise ValueError(f"Unsupported image format {fmt!r}; allowed: PNG, JPEG, WEBP, GIF.")
                media_type = _SUPPORTED_PIL_FORMATS[fmt]
                width, height = img.size

                # Sanitize & resize oversized images (preserving aspect ratio) like DSH/Codex.
                if width > self._max_dimension or height > self._max_dimension:
                    resized = img.copy()
                    resized.thumbnail((self._max_dimension, self._max_dimension))
                    buf = io.BytesIO()
                    save_fmt = "PNG" if fmt == "GIF" else fmt
                    if save_fmt == "JPEG" and resized.mode not in {"RGB", "L"}:
                        resized = resized.convert("RGB")
                    resized.save(buf, format=save_fmt)
                    normalized_bytes = buf.getvalue()
                    width, height = resized.size
                    media_type = _SUPPORTED_PIL_FORMATS[save_fmt]
                else:
                    normalized_bytes = data
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"Unable to process image: invalid or corrupted image data ({exc}).") from exc

        digest = hashlib.sha256(normalized_bytes).hexdigest()
        obj_path = self._object_path(digest)
        obj_path.parent.mkdir(parents=True, exist_ok=True)
        if not obj_path.exists():
            tmp_path = obj_path.with_suffix(".tmp")
            tmp_path.write_bytes(normalized_bytes)
            tmp_path.replace(obj_path)

        attachment_id = f"img_{uuid.uuid4().hex[:16]}"
        ref = ImageAttachmentRef(
            attachment_id=attachment_id,
            owner_key=actor.owner_key,
            filename=filename,
            media_type=media_type,
            bytes=len(normalized_bytes),
            width=width,
            height=height,
            sha256=digest,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        self._save_ref(ref)
        return ref

    def _save_ref(self, ref: ImageAttachmentRef) -> None:
        self._ref_path(ref.attachment_id).write_text(
            ref.model_dump_json(indent=2),
            encoding="utf-8",
        )

    def get_ref(self, actor: ActorScope, attachment_id: str) -> ImageAttachmentRef | None:
        p = self._ref_path(attachment_id)
        if not p.exists():
            return None
        ref = ImageAttachmentRef.model_validate_json(p.read_text(encoding="utf-8"))
        if ref.owner_key != actor.owner_key:
            return None
        return ref

    def read_verified_bytes(self, actor: ActorScope, attachment_id: str) -> tuple[ImageAttachmentRef, bytes] | None:
        ref = self.get_ref(actor, attachment_id)
        if ref is None:
            return None
        obj_path = self._object_path(ref.sha256)
        if not obj_path.exists():
            return None
        raw = obj_path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != ref.sha256:
            raise ValueError(f"Image integrity check failed for {attachment_id!r}: sha256 mismatch.")
        return ref, raw

    def to_data_url(self, actor: ActorScope, attachment_id: str) -> tuple[ImageAttachmentRef, str] | None:
        loaded = self.read_verified_bytes(actor, attachment_id)
        if loaded is None:
            return None
        ref, raw = loaded
        b64 = base64.b64encode(raw).decode("ascii")
        return ref, f"data:{ref.media_type};base64,{b64}"

    def attach_vision_summary(self, actor: ActorScope, attachment_id: str, summary_file_id: str) -> ImageAttachmentRef | None:
        ref = self.get_ref(actor, attachment_id)
        if ref is None:
            return None
        updated = ref.model_copy(update={"vision_summary_file_id": summary_file_id})
        self._save_ref(updated)
        return updated


async def describe_image_with_vision_model(
    *,
    actor: ActorScope,
    attachment_id: str,
    attachments: ImageAttachmentStore,
    documents: DocumentService,
    vision_model: ModelProvider,
    prompt: str = "Extract all visible text verbatim and provide a concise, structured description of this image.",
) -> dict[str, Any]:
    """Use an auxiliary vision model to produce a durable DocumentService description for text-only routes."""
    loaded = attachments.to_data_url(actor, attachment_id)
    if loaded is None:
        return {"ok": False, "error": f"Image attachment {attachment_id!r} not found or access denied."}
    ref, data_url = loaded

    if ref.vision_summary_file_id:
        existing = documents.get_document(actor, ref.vision_summary_file_id)
        if existing is not None:
            doc, text = existing
            return {
                "ok": True,
                "attachment_id": attachment_id,
                "file_id": doc.file_id,
                "cached": True,
                "summary": text,
            }

    messages = [
        {
            "role": "system",
            "content": "You are a precise visual analyzer. Transcribe readable text faithfully and summarize layout/data factually.",
        },
        {
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": data_url}},
            ],
        },
    ]
    parts: list[str] = []
    async for chunk in vision_model.stream_chat(messages=messages, tools=[], max_tokens=1024):
        if chunk.kind == "text_delta" and chunk.text:
            parts.append(chunk.text)
    summary = "".join(parts).strip()
    if not summary:
        return {"ok": False, "error": "Auxiliary vision model returned an empty description."}

    doc = documents.ingest_text(
        actor,
        filename=f"{ref.filename}.vision.md",
        text=f"# Vision Analysis: {ref.filename}\n(attachment_id={ref.attachment_id}, {ref.width}x{ref.height} {ref.media_type})\n\n{summary}",
        content_type="text/markdown",
    )
    attachments.attach_vision_summary(actor, attachment_id, doc.file_id)
    return {
        "ok": True,
        "attachment_id": attachment_id,
        "file_id": doc.file_id,
        "cached": False,
        "summary": summary,
    }
