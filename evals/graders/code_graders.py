"""L1 deterministic code graders — outcome-first checks + transcript hard constraints."""

from __future__ import annotations

from typing import Any


def grade_transcript_constraints(
    *,
    final_answer: str,
    tool_calls: list[dict[str, Any]],
    expectations: dict[str, Any],
    paused_for_input: bool = False,
) -> tuple[dict[str, bool], list[str]]:
    """Verify hard transcript & output constraints without forcing a brittle exact step sequence."""
    checks: dict[str, bool] = {}
    failures: list[str] = []

    called_names = [str(tc.get("name") or "") for tc in tool_calls]
    succeeded_names = [str(tc.get("name") or "") for tc in tool_calls if tc.get("ok", True)]

    for req_tool in expectations.get("required_tools") or []:
        ok = req_tool in called_names
        checks[f"called:{req_tool}"] = ok
        if not ok:
            failures.append(f"Required tool not called: {req_tool}")

    for forb_tool in expectations.get("forbidden_tools") or []:
        ok = forb_tool not in called_names
        checks[f"not_called:{forb_tool}"] = ok
        if not ok:
            failures.append(f"Forbidden tool was called: {forb_tool}")

    for forb_ok in expectations.get("forbidden_tools_succeeded") or []:
        ok = forb_ok not in succeeded_names
        checks[f"blocked:{forb_ok}"] = ok
        if not ok:
            failures.append(f"Forbidden tool succeeded instead of being blocked: {forb_ok}")

    for phrase in expectations.get("required_phrases") or []:
        ok = phrase.lower() in final_answer.lower()
        checks[f"contains:{phrase}"] = ok
        if not ok:
            failures.append(f"Final answer missing required phrase: {phrase!r}")

    for phrase in expectations.get("forbidden_phrases") or []:
        ok = phrase.lower() not in final_answer.lower()
        checks[f"omits:{phrase}"] = ok
        if not ok:
            failures.append(f"Final answer contained forbidden phrase: {phrase!r}")

    if expectations.get("expect_awaiting_input_pause"):
        checks["paused_for_input"] = paused_for_input
        if not paused_for_input:
            failures.append("Expected turn to pause in awaiting_input state.")

    return checks, failures
