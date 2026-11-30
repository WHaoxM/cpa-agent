"""Explicit SKILL.md discovery, allowlist, SHA-256 content pinning, and bounded reference reading."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass(slots=True)
class SkillDescriptor:
    name: str
    description: str
    root_dir: Path
    body: str
    sha256: str
    references: list[str] = field(default_factory=list)


class SkillRegistry:
    """Explicit allowlisted skill registry inspired by OpenCode skill/index.ts & Codex skills.rs."""

    def __init__(self, skill_dirs: list[str | Path] | None = None, *, allowlist: set[str] | None = None) -> None:
        self._skills: dict[str, SkillDescriptor] = {}
        self._allowlist = allowlist
        for d in skill_dirs or []:
            self.register_directory(Path(d))

    def register_directory(self, base_dir: Path) -> None:
        if not base_dir.exists():
            return
        for skill_md in sorted(base_dir.glob("*/SKILL.md")):
            raw = skill_md.read_text(encoding="utf-8")
            meta, body = _split_frontmatter(raw)
            name = str(meta.get("name") or skill_md.parent.name).strip()
            if self._allowlist is not None and name not in self._allowlist:
                continue
            description = str(meta.get("description") or f"Skill {name}").strip()
            digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
            ref_dir = skill_md.parent / "references"
            refs = sorted(
                str(p.relative_to(ref_dir).as_posix())
                for p in ref_dir.rglob("*")
                if ref_dir.exists() and p.is_file()
            )
            self._skills[name] = SkillDescriptor(
                name=name,
                description=description,
                root_dir=skill_md.parent,
                body=body.strip(),
                sha256=digest,
                references=refs,
            )

    def list_catalog(self) -> list[dict[str, object]]:
        return [
            {
                "name": s.name,
                "description": s.description,
                "sha256": s.sha256,
                "references": list(s.references),
            }
            for s in self._skills.values()
        ]

    def load_skill(self, name: str) -> SkillDescriptor | None:
        return self._skills.get(name.strip())

    def load_reference(self, skill_name: str, ref_path: str, *, max_chars: int = 8000) -> dict[str, object]:
        skill = self.load_skill(skill_name)
        if skill is None:
            return {"ok": False, "error": f"Skill {skill_name!r} is not registered."}
        clean_ref = ref_path.strip().lstrip("/")
        if clean_ref not in skill.references:
            return {"ok": False, "error": f"Reference {ref_path!r} is not allowlisted for skill {skill_name!r}."}
        target = (skill.root_dir / "references" / clean_ref).resolve()
        ref_root = (skill.root_dir / "references").resolve()
        if not str(target).startswith(str(ref_root)):
            return {"ok": False, "error": "Invalid reference path."}
        content = target.read_text(encoding="utf-8")
        truncated = len(content) > max_chars
        return {
            "ok": True,
            "skill": skill.name,
            "reference": clean_ref,
            "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest()[:16],
            "truncated": truncated,
            "content": content[:max_chars],
        }


def _split_frontmatter(raw: str) -> tuple[dict[str, object], str]:
    if not raw.startswith("---"):
        return {}, raw
    parts = raw.split("---", 2)
    if len(parts) < 3:
        return {}, raw
    loaded = yaml.safe_load(parts[1]) or {}
    return (loaded if isinstance(loaded, dict) else {}), parts[2]
