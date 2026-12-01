"""Anti-Fabrication Critic for Fact-Locked Resume Tailoring in domains/cpa-core.

Ensures rewritten resume bullets never introduce unconfirmed tech skills or fabricated numeric metrics
absent from the student's confirmed original facts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Sequence

_TECH_TOKEN_RE = re.compile(r"\b(?:kubernetes|k8s|kafka|flink|spark|rust|golang|pytorch|cuda|grpc|graphql|clickhouse|elasticsearch|redis|mysql|docker|fastapi|spring)\b", re.IGNORECASE)
_METRIC_RE = re.compile(r"\b\d+(?:\.\d+)?\s*(?:%|倍|万|亿|qps|tps|ms|天|个月|人)\b", re.IGNORECASE)


@dataclass(frozen=True)
class ResumeVerificationResult:
    passed: bool
    fabricated_skills: list[str] = field(default_factory=list)
    fabricated_metrics: list[str] = field(default_factory=list)
    rejection_reason: str = ""


def verify_resume_rewrite_no_fabrication(
    original_facts_text: str,
    rewritten_bullets: Sequence[str],
    *,
    confirmed_skills: Sequence[str] = (),
) -> ResumeVerificationResult:
    """Deterministic fact-lock verifier rejecting any newly invented tech tokens or numeric claims."""
    orig_blob = f"{original_facts_text} {' '.join(confirmed_skills)}".lower()
    orig_tech = {m.group(0).lower() for m in _TECH_TOKEN_RE.finditer(orig_blob)}
    orig_metrics = {re.sub(r"\s+", "", m.group(0).lower()) for m in _METRIC_RE.finditer(orig_blob)}

    rewritten_blob = "\n".join(rewritten_bullets).lower()
    new_tech = sorted({m.group(0).lower() for m in _TECH_TOKEN_RE.finditer(rewritten_blob)} - orig_tech)
    new_metrics = sorted({re.sub(r"\s+", "", m.group(0).lower()) for m in _METRIC_RE.finditer(rewritten_blob)} - orig_metrics)

    if new_tech or new_metrics:
        return ResumeVerificationResult(
            passed=False,
            fabricated_skills=new_tech,
            fabricated_metrics=new_metrics,
            rejection_reason="检测到改写结果引入了原档案未确认的技术栈或量化指标，已拦截并要求重写。",
        )
    return ResumeVerificationResult(passed=True)
