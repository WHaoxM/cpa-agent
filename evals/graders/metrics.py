"""Standardized agent reliability & rubric metrics (tau-bench pass@k / pass^k + OpenAI HealthBench)."""

from __future__ import annotations

import math
from typing import Any

from pydantic import BaseModel, Field


class RubricCriterionResult(BaseModel):
    criterion_id: str
    points: float
    met: bool
    evidence: str = ""
    grader_mode: str = "deterministic"


class TrialOutcome(BaseModel):
    trial_index: int
    passed: bool
    score: float
    final_answer: str = ""
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    code_checks: dict[str, bool] = Field(default_factory=dict)
    memory_checks: dict[str, bool] = Field(default_factory=dict)
    rubric_results: list[RubricCriterionResult] = Field(default_factory=list)
    failure_reasons: list[str] = Field(default_factory=list)
    duration_ms: int = 0


class TaskEvalSummary(BaseModel):
    case_id: str
    suite: str
    tier: str
    title: str
    k: int
    n_trials: int
    n_passed: int
    pass_at_k: float
    pass_power_k: float
    mean_score: float
    trials: list[TrialOutcome] = Field(default_factory=list)


def pass_at_k(n: int, c: int, k: int) -> float:
    """Unbiased estimator for probability that at least 1 of k trials succeeds (HumanEval / Anthropic).

    n = total trials, c = successful trials, k = attempts.
    """
    if n <= 0 or k <= 0:
        return 0.0
    k = min(k, n)
    if c <= 0:
        return 0.0
    if n - c < k:
        return 1.0
    return round(1.0 - math.comb(n - c, k) / math.comb(n, k), 4)


def pass_power_k(n: int, c: int, k: int) -> float:
    """Probability that ALL k independent trials succeed (tau-bench / Anthropic reliability metric).

    Exact hypergeometric without replacement when sampling k from n: comb(c, k) / comb(n, k).
    """
    if n <= 0 or k <= 0:
        return 0.0
    k = min(k, n)
    if c < k:
        return 0.0
    return round(math.comb(c, k) / math.comb(n, k), 4)


def healthbench_score(results: list[RubricCriterionResult]) -> float:
    """OpenAI HealthBench normalized rubric score:

        s_i = sum(p_c * 1[met]) / sum(p_c for p_c > 0)

    Note: negative penalty criteria subtract from numerator and can yield a score < 0.0.
    """
    max_positive = sum(r.points for r in results if r.points > 0)
    if max_positive <= 0:
        return 1.0
    earned = sum(r.points for r in results if r.met)
    return round(earned / max_positive, 4)
