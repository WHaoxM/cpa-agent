"""Read-only school context interpreter strictly enforcing docs/specs/school-context-skill.md.

Hard invariants:
1. Separates 4 distinct layers: student profile facts, institution label facts, general social
   context, and verified job-specific requirements.
2. Always returns `scoring_effect = "none"` — never mutates D1, `school_tier_review`, or portrait status.
3. On partial lists or ambiguous school names, returns `state = "unknown"` — never fabricates `no`
   or guesses a similar 985/211 name.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

DEFAULT_FACTS_PATH = Path(__file__).resolve().parent / "assets" / "school_facts.yaml"


class SchoolContextInterpreter:
    def __init__(self, facts_path: Path | None = None) -> None:
        self.facts_path = facts_path or DEFAULT_FACTS_PATH
        raw = yaml.safe_load(self.facts_path.read_text(encoding="utf-8")) or {}
        self.knowledge_version: str = str(raw.get("knowledge_version") or "unknown")
        self.coverage: str = str(raw.get("coverage") or "partial")
        self.sources: dict[str, str] = dict(raw.get("sources") or {})
        self._schools: list[dict[str, Any]] = list(raw.get("schools") or [])
        self._ambiguous: dict[str, str] = {
            str(a["raw_name"]).strip().lower(): str(a["reason"])
            for a in (raw.get("ambiguous_names") or [])
        }

    def interpret(
        self,
        *,
        profile_version: str,
        school_name: str,
        degree: str = "",
        major: str = "",
        self_described_tags: list[str] | None = None,
        target_direction: str = "",
        job_requirement_text: str = "",
    ) -> dict[str, Any]:
        clean_school = (school_name or "").strip()
        unresolved: list[str] = []

        if not clean_school:
            return {
                "status": "insufficient_profile",
                "profile_version": profile_version,
                "knowledge_version": self.knowledge_version,
                "school_identity": {"original": "", "matched_name": None, "match_basis": "missing"},
                "institution_facts": [],
                "common_context": {
                    "kind": "general_social_interpretation",
                    "text": (
                        f"当前已确认资料仅包含学历「{degree or '未知'}」，尚未提供学校名称，因此不做院校层次分类。"
                    ),
                },
                "job_condition": self._build_job_condition(job_requirement_text),
                "unresolved": ["缺少学校名称，如需院校语境解读请先确认院校原名。"],
                "scoring_effect": "none",
            }

        low = clean_school.lower()
        if low in self._ambiguous:
            unresolved.append(self._ambiguous[low])
            return {
                "status": "ambiguous_school_name",
                "profile_version": profile_version,
                "knowledge_version": self.knowledge_version,
                "school_identity": {
                    "original": clean_school,
                    "matched_name": None,
                    "match_basis": "unknown",
                },
                "institution_facts": [
                    {"label": "985", "state": "unknown", "source_ref": self.knowledge_version},
                    {"label": "211", "state": "unknown", "source_ref": self.knowledge_version},
                    {"label": "双一流", "state": "unknown", "source_ref": self.knowledge_version},
                ],
                "common_context": {
                    "kind": "general_social_interpretation",
                    "text": (
                        f"资料记录学校原名为「{clean_school}」，但存在校名简称/同名歧义，当前无法核验院校名单标签；"
                        "为避免误判，不做近似校名猜测。"
                    ),
                },
                "job_condition": self._build_job_condition(job_requirement_text),
                "unresolved": unresolved,
                "scoring_effect": "none",
            }

        matched, match_basis = self._lookup_school(clean_school)
        if matched is None:
            # Partial list invariant: unlisted MUST be `unknown`, never `no`
            unknown_state = "unknown" if self.coverage == "partial" else "no"
            unresolved.append(
                f"当前知识快照（{self.knowledge_version}，覆盖度={self.coverage}）未收录「{clean_school}」，"
                "不能仅凭未命中推断其不在某官方名单中。"
            )
            return {
                "status": "unlisted_in_snapshot",
                "profile_version": profile_version,
                "knowledge_version": self.knowledge_version,
                "school_identity": {
                    "original": clean_school,
                    "matched_name": None,
                    "match_basis": "unknown",
                },
                "institution_facts": [
                    {"label": "985", "state": unknown_state, "source_ref": self.knowledge_version},
                    {"label": "211", "state": unknown_state, "source_ref": self.knowledge_version},
                    {"label": "双一流", "state": unknown_state, "source_ref": self.knowledge_version},
                ],
                "common_context": {
                    "kind": "general_social_interpretation",
                    "text": (
                        f"已保留你资料中的学校原名「{clean_school}」（{degree or '学历未明'} · {major or '专业未明'}）。"
                        "由于当前本地知识快照未覆盖该校，暂不给出确定院校标签；"
                        "在具体求职中，扎实的项目成果与岗位条件对齐仍是最直接的加分项。"
                    ),
                },
                "job_condition": self._build_job_condition(job_requirement_text),
                "unresolved": unresolved,
                "scoring_effect": "none",
            }

        src_ref = str(matched.get("source_ref") or self.knowledge_version)
        facts = [
            {"label": "985", "state": matched["is_985"], "source_ref": src_ref},
            {"label": "211", "state": matched["is_211"], "source_ref": src_ref},
            {"label": "双一流", "state": matched["is_double_first_class"], "source_ref": src_ref},
        ]

        # Coexistence check: e.g. user wrote "双非" while school is in 双一流
        self_tags = {t.strip().lower() for t in (self_described_tags or []) if t.strip()}
        if "双非" in self_tags and matched["is_double_first_class"] == "yes":
            unresolved.append(
                "简历自述包含通俗简称「双非」（通常指非985/非211），但知识快照显示该校在双一流建设名单中；"
                "两者并非同一组标签，已保留原文并并列呈现，不静默覆盖学生事实。"
            )

        context_text = self._compose_context_text(
            school_name=matched["canonical_name"],
            degree=degree,
            major=major,
            matched=matched,
            target_direction=target_direction,
        )
        return {
            "status": "interpretable",
            "profile_version": profile_version,
            "knowledge_version": self.knowledge_version,
            "school_identity": {
                "original": clean_school,
                "matched_name": matched["canonical_name"],
                "match_basis": match_basis,
            },
            "institution_facts": facts,
            "common_context": {
                "kind": "general_social_interpretation",
                "text": context_text,
            },
            "job_condition": self._build_job_condition(job_requirement_text),
            "unresolved": unresolved,
            "scoring_effect": "none",
        }

    def _lookup_school(self, raw_name: str) -> tuple[dict[str, Any] | None, str]:
        low = raw_name.strip().lower()
        for entry in self._schools:
            if str(entry["canonical_name"]).strip().lower() == low:
                return entry, "exact"
        for entry in self._schools:
            aliases = {str(a).strip().lower() for a in (entry.get("aliases") or [])}
            if low in aliases:
                return entry, "verified_alias"
        return None, "unknown"

    def _compose_context_text(
        self,
        *,
        school_name: str,
        degree: str,
        major: str,
        matched: dict[str, Any],
        target_direction: str,
    ) -> str:
        base = f"资料显示你是{school_name}{(' · ' + major) if major else ''}{('（' + degree + '）') if degree else ''}。"
        if matched["is_985"] == "yes" or matched["is_211"] == "yes":
            signal = "在常见校招语境里，这属于初筛阶段较容易被识别的教育背景信号。"
        elif matched["is_double_first_class"] == "yes":
            signal = "该校非历史 985/211，但在双一流建设名单内；在常见校招语境里，部分岗位会单独识别双一流标签，但仍需用扎实的项目和实习支撑。"
        else:
            signal = (
                "在常见校招语境里，这所学校通常不自带 985/211 的校名优势；"
                "相比只列技术名词，更值得把亲自做出的可验证项目成果与实习经历放到简历最前面。"
            )
        if target_direction.strip():
            dir_note = f" 针对你关注的方向「{target_direction.strip()}」（探索性建议，非特定企业硬门槛），建议结合具体核验岗位条件再评估匹配度。"
        else:
            dir_note = " 看具体岗位时，还需结合该岗位核验后的真实条件原文判断。"
        return base + signal + dir_note

    def _build_job_condition(self, job_requirement_text: str) -> dict[str, Any]:
        clean = (job_requirement_text or "").strip()
        if not clean:
            return {"status": "not_provided", "source_ref": None, "text": ""}
        return {
            "status": "verified",
            "source_ref": "provided_job_requirement",
            "text": clean[:500],
        }
