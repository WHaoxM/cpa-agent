"""Deterministic senior/graduate application funnel attribution engine for P2.

Separates:
  - `insufficient_samples` (n < 5) -> evidence_status='insufficient' (refuses to guess)
  - `hard_gate_adverse` (low screen pass + hard gate flags) -> evidence_status='adverse' (pivot via TRANSFER graph)
  - `resume_recoverable_2w` (low screen pass, no hard gates) -> evidence_status='verified' (2-week resume rewrite)
  - `interview_gap` (screen ok, interview drop-off) -> evidence_status='verified' (targeted mock interview)
  - `healthy_funnel` -> evidence_status='verified'
"""

from __future__ import annotations

from collections import Counter
from typing import Any

_VALID_STAGES = {"applied", "no_reply", "screen_rejected", "interview_1", "interview_2", "offer"}
_INTERVIEW_STAGES = {"interview_1", "interview_2", "offer"}
_ADVANCED_STAGES = {"interview_2", "offer"}


def diagnose_application_funnel(logs: list[dict[str, Any]], *, min_samples: int = 5) -> dict[str, Any]:
    total = len(logs)
    stage_counts = Counter(str(row.get("stage_reached") or "applied") for row in logs)
    hard_gate_counts: Counter[str] = Counter()
    for row in logs:
        for flag in row.get("hard_gate_flags") or []:
            clean = str(flag).strip()
            if clean:
                hard_gate_counts[clean] += 1

    if total < min_samples:
        return {
            "diagnosis_code": "insufficient_samples",
            "evidence_status": "insufficient",
            "total_applications": total,
            "min_samples_required": min_samples,
            "stage_counts": dict(stage_counts),
            "screen_pass_rate": None,
            "interview_pass_rate": None,
            "hard_gate_flags": dict(hard_gate_counts),
            "recommended_next_step": (
                f"当前仅记录了 {total} 条投递（低于诊断门槛 {min_samples} 条），证据不足，暂不做归因结论；"
                "建议再补充至少几条真实投递反馈后再做止损诊断。"
            ),
            "recommended_tools": [],
        }

    interviews = sum(stage_counts[s] for s in _INTERVIEW_STAGES)
    advanced = sum(stage_counts[s] for s in _ADVANCED_STAGES)
    screen_pass_rate = round(interviews / total, 3)
    interview_pass_rate = round(advanced / interviews, 3) if interviews > 0 else None

    if screen_pass_rate < 0.25 and hard_gate_counts:
        top_gates = [g for g, _ in hard_gate_counts.most_common(3)]
        return {
            "diagnosis_code": "hard_gate_adverse",
            "evidence_status": "adverse",
            "total_applications": total,
            "min_samples_required": min_samples,
            "stage_counts": dict(stage_counts),
            "screen_pass_rate": screen_pass_rate,
            "interview_pass_rate": interview_pass_rate,
            "hard_gate_flags": dict(hard_gate_counts),
            "recommended_next_step": (
                f"不利证据：初筛通过率偏低（{screen_pass_rate:.0%}）且多次触发硬门槛标记（{', '.join(top_gates)}）。"
                "建议止损，不要继续盲目海投同一赛道/城市，优先通过公共技能图谱 TRANSFER 边评估相邻可迁移岗位或换城市档位。"
            ),
            "recommended_tools": ["intel_skill_graph", "intel_market_brief"],
        }

    if screen_pass_rate < 0.25:
        return {
            "diagnosis_code": "resume_recoverable_2w",
            "evidence_status": "verified",
            "total_applications": total,
            "min_samples_required": min_samples,
            "stage_counts": dict(stage_counts),
            "screen_pass_rate": screen_pass_rate,
            "interview_pass_rate": interview_pass_rate,
            "hard_gate_flags": dict(hard_gate_counts),
            "recommended_next_step": (
                f"初筛通过率偏低（{screen_pass_rate:.0%}），但未发现明显学历/年限硬门槛限制，"
                "属于两周内可救回的简历写法与关键词对齐问题；建议立即做定向简历 Diff 改写。"
            ),
            "recommended_tools": ["cpa_diagnose_resume"],
        }

    if interview_pass_rate is not None and interview_pass_rate < 0.40:
        return {
            "diagnosis_code": "interview_gap",
            "evidence_status": "verified",
            "total_applications": total,
            "min_samples_required": min_samples,
            "stage_counts": dict(stage_counts),
            "screen_pass_rate": screen_pass_rate,
            "interview_pass_rate": interview_pass_rate,
            "hard_gate_flags": dict(hard_gate_counts),
            "recommended_next_step": (
                f"简历初筛正常（{screen_pass_rate:.0%}），但一面到二面/Offer 转化率偏低（{interview_pass_rate:.0%}）。"
                "主要卡点在项目原理追问与表达深度，建议立即开启靶向模拟面拷打并沉淀薄弱点。"
            ),
            "recommended_tools": ["cpa_record_learning_and_mock"],
        }

    return {
        "diagnosis_code": "healthy_funnel",
        "evidence_status": "verified",
        "total_applications": total,
        "min_samples_required": min_samples,
        "stage_counts": dict(stage_counts),
        "screen_pass_rate": screen_pass_rate,
        "interview_pass_rate": interview_pass_rate,
        "hard_gate_flags": dict(hard_gate_counts),
        "recommended_next_step": (
            f"当前投递漏斗整体健康（初筛通过率 {screen_pass_rate:.0%}），继续保持定向投递与复盘节奏即可。"
        ),
        "recommended_tools": [],
    }
