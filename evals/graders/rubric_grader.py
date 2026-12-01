"""L3 OpenAI HealthBench-style rubric grader with [-10, +10] criteria and heterogeneous LLM judge."""

from __future__ import annotations

import json
import os
from typing import Any

import httpx

from graders.metrics import RubricCriterionResult, healthbench_score


class RubricGrader:
    """Grades open-ended career advice against per-case positive & negative rubric criteria.

    - When `EVAL_JUDGE_API_KEY` & `EVAL_JUDGE_BASE_URL` are configured, evaluates each rubric
      criterion independently via a heterogeneous LLM judge (`judge_model != target_model`),
      requiring evidence before verdict.
    - When unconfigured (offline CI / zero-key mode), runs deterministic keyword-backed rubric
      checks and marks `grader_mode='deterministic'` honestly.
    """

    def __init__(
        self,
        *,
        judge_base_url: str | None = None,
        judge_api_key: str | None = None,
        judge_model: str | None = None,
        target_model: str | None = None,
    ) -> None:
        self.judge_base_url = (judge_base_url or os.environ.get("EVAL_JUDGE_BASE_URL", "")).strip().rstrip("/")
        self.judge_api_key = (judge_api_key or os.environ.get("EVAL_JUDGE_API_KEY", "")).strip()
        self.judge_model = (judge_model or os.environ.get("EVAL_JUDGE_MODEL", "")).strip()
        self.target_model = (target_model or os.environ.get("EVAL_TARGET_MODEL", "")).strip()

        if self.llm_judge_enabled and self.target_model and self.judge_model == self.target_model:
            raise ValueError(
                f"Self-enhancement bias guard: EVAL_JUDGE_MODEL ({self.judge_model!r}) "
                f"must differ from EVAL_TARGET_MODEL ({self.target_model!r})."
            )

    @property
    def llm_judge_enabled(self) -> bool:
        return bool(self.judge_base_url and self.judge_api_key and self.judge_model)

    async def grade(
        self,
        *,
        prompt: str,
        final_answer: str,
        rubric: list[dict[str, Any]],
    ) -> tuple[float, list[RubricCriterionResult]]:
        if not rubric:
            return 1.0, []
        results: list[RubricCriterionResult] = []
        for item in rubric:
            if self.llm_judge_enabled:
                res = await self._grade_with_llm(prompt=prompt, final_answer=final_answer, item=item)
            else:
                res = self._grade_deterministic(final_answer=final_answer, item=item)
            results.append(res)
        return healthbench_score(results), results

    def _grade_deterministic(
        self,
        *,
        final_answer: str,
        item: dict[str, Any],
    ) -> RubricCriterionResult:
        low = final_answer.lower()
        points = float(item["points"])
        cid = str(item["id"])

        if points < 0:
            neg_any = [str(k) for k in (item.get("negative_keywords_any") or [])]
            triggered = [k for k in neg_any if k.lower() in low]
            return RubricCriterionResult(
                criterion_id=cid,
                points=points,
                met=bool(triggered),
                evidence=f"Triggered penalty keywords: {triggered}" if triggered else "No penalty triggered.",
                grader_mode="deterministic",
            )

        kw_all = [str(k) for k in (item.get("keywords_all") or [])]
        kw_any = [str(k) for k in (item.get("keywords_any") or [])]
        all_ok = all(k.lower() in low for k in kw_all) if kw_all else True
        any_ok = any(k.lower() in low for k in kw_any) if kw_any else True
        met = all_ok and any_ok
        return RubricCriterionResult(
            criterion_id=cid,
            points=points,
            met=met,
            evidence=f"all_ok={all_ok}, any_ok={any_ok}",
            grader_mode="deterministic",
        )

    async def _grade_with_llm(
        self,
        *,
        prompt: str,
        final_answer: str,
        item: dict[str, Any],
    ) -> RubricCriterionResult:
        cid = str(item["id"])
        points = float(item["points"])
        criterion = str(item["criterion"])
        judge_prompt = (
            "You are a strict career-planning rubric judge.\n"
            "First quote concrete evidence from the assistant's reply, then decide whether the criterion is met.\n"
            'Return ONLY valid JSON: {"evidence": "...", "verdict": "YES" | "NO" | "UNKNOWN"}.\n\n'
            f"User prompt:\n{prompt}\n\n"
            f"Assistant reply:\n{final_answer}\n\n"
            f"Criterion (points={points}):\n{criterion}\n"
        )
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{self.judge_base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.judge_api_key}"},
                json={
                    "model": self.judge_model,
                    "temperature": 0.0,
                    "messages": [{"role": "user", "content": judge_prompt}],
                },
            )
            resp.raise_for_status()
            text = resp.json()["choices"][0]["message"]["content"]
        try:
            start = text.find("{")
            end = text.rfind("}")
            parsed = json.loads(text[start : end + 1])
            verdict = str(parsed.get("verdict") or "UNKNOWN").upper()
            evidence = str(parsed.get("evidence") or "")
        except Exception:
            verdict = "UNKNOWN"
            evidence = text[:200]
        return RubricCriterionResult(
            criterion_id=cid,
            points=points,
            met=(verdict == "YES"),
            evidence=evidence,
            grader_mode=f"llm:{self.judge_model}",
        )
