"""Deterministic Resume-vs-JD fact-boundary diff and no-fabrication rewrite advisor for P1."""

from __future__ import annotations

import re
from typing import Any

# Lightweight canonical skill lexicon aligned with intel-pipeline std_skills
_SKILL_ALIASES: dict[str, list[str]] = {
    "Python": ["python", "python3"],
    "Go": ["golang", "go语言"],
    "Java": ["java", "spring boot", "springboot", "jvm"],
    "C++": ["c++", "cpp"],
    "TypeScript": ["typescript", "vue", "react"],
    "SQL": ["sql", "mysql", "postgresql", "postgres"],
    "Redis": ["redis", "缓存"],
    "Kafka": ["kafka", "消息队列", "rocketmq"],
    "Docker": ["docker", "容器"],
    "Kubernetes": ["kubernetes", "k8s"],
    "FastAPI": ["fastapi"],
    "LLM": ["llm", "大模型", "大语言模型", "aigc"],
    "RAG": ["rag", "检索增强"],
    "AI Agent": ["agent", "ai agent", "智能体", "langgraph", "langchain", "mcp"],
    "PyTorch": ["pytorch"],
    "Flink": ["flink", "spark", "大数据"],
    "Distributed Systems": ["分布式", "微服务", "高并发"],
}


def _extract_skills(text: str) -> list[str]:
    low = (text or "").lower()
    found: list[str] = []
    for canonical, aliases in _SKILL_ALIASES.items():
        for alias in aliases:
            if alias.isascii() and alias.isalnum():
                if re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", low):
                    found.append(canonical)
                    break
            elif alias in low:
                found.append(canonical)
                break
    return found


def diagnose_resume_against_jd(
    *,
    profile: dict[str, Any] | None,
    target_jd_text: str = "",
    target_role: str = "",
) -> dict[str, Any]:
    """Compute a strict fact-boundary diff between confirmed resume profile and target JD.

    Hard invariant: skills present in JD but absent from confirmed profile are placed in
    `missing_jd_skills` with `do_not_fabricate=True` so rewrites never invent unverified experience.
    """
    if not profile:
        return {
            "status": "insufficient_profile",
            "evidence_status": "insufficient",
            "fact_boundary_guard": "strict_no_fabrication",
            "matched_verified_skills": [],
            "missing_jd_skills": [],
            "do_not_fabricate": [],
            "rewrite_suggestions": [],
            "message": "当前账号尚未有已确认简历档案，无法做定向诊断。",
        }

    confirmed_raw = list(profile.get("confirmed_skills") or [])
    resume_text = f"{' '.join(confirmed_raw)} {profile.get('resume_summary', '')}"
    verified_skills = sorted(set(_extract_skills(resume_text) + [s.strip() for s in confirmed_raw if s.strip()]))
    verified_low = {s.lower() for s in verified_skills}

    jd_skills = _extract_skills(target_jd_text) if target_jd_text.strip() else []
    matched = [s for s in jd_skills if s.lower() in verified_low]
    missing = [s for s in jd_skills if s.lower() not in verified_low]

    suggestions: list[dict[str, str]] = []
    if matched:
        suggestions.append(
            {
                "type": "reorder_and_quantify",
                "detail": (
                    f"将与目标 JD 命中的已核实技能（{', '.join(matched)}）对应的真实项目前置，"
                    "按 STAR 结构补充指标（延迟、QPS、准确率或节省耗时），严禁虚构数据。"
                ),
            }
        )
    if missing:
        suggestions.append(
            {
                "type": "bridge_gap_without_fabrication",
                "detail": (
                    f"目标 JD 提及但你档案中未核实的技能（{', '.join(missing)}）禁止直接写进简历；"
                    "建议通过 1~2 周最小实战项目补齐后再纳入下一版定向简历。"
                ),
            }
        )
    if not jd_skills:
        suggestions.append(
            {
                "type": "general_clarity",
                "detail": "未提供具体 JD 原文，建议先补充目标岗位 JD 再做精准定向改写；当前可先量化已有核心项目成果。",
            }
        )

    overlap_ratio = round(len(matched) / len(jd_skills), 3) if jd_skills else None
    evidence_status = "verified" if jd_skills else "insufficient"
    if jd_skills and overlap_ratio is not None and overlap_ratio < 0.35:
        evidence_status = "adverse"

    return {
        "status": "diagnosed",
        "profile_version": profile.get("profile_version") or "unknown",
        "target_role": target_role or profile.get("target_direction") or "",
        "evidence_status": evidence_status,
        "fact_boundary_guard": "strict_no_fabrication",
        "verified_profile_skills": verified_skills,
        "jd_required_skills": jd_skills,
        "matched_verified_skills": matched,
        "missing_jd_skills": missing,
        "do_not_fabricate": missing,
        "skill_overlap_ratio": overlap_ratio,
        "rewrite_suggestions": suggestions,
    }
