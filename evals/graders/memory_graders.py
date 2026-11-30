"""L2 Personal Agent memory & LLM Wiki evolution graders (LongMemEval / DolphinBench style)."""

from __future__ import annotations

from typing import Any


def grade_memory_and_wiki_state(
    *,
    memory_text: str,
    wiki_slugs: set[str],
    expectations: dict[str, Any],
) -> tuple[dict[str, bool], list[str]]:
    """Verify persistent memory updates, conflict overwrites, and Wiki page creation."""
    checks: dict[str, bool] = {}
    failures: list[str] = []

    mem_low = memory_text.lower()
    for must_have in expectations.get("memory_must_contain") or []:
        ok = must_have.lower() in mem_low
        checks[f"memory_has:{must_have}"] = ok
        if not ok:
            failures.append(f"Persistent memory missing updated fact: {must_have!r}")

    for stale in expectations.get("memory_must_not_contain_active") or []:
        ok = stale.lower() not in mem_low
        checks[f"memory_superseded:{stale}"] = ok
        if not ok:
            failures.append(f"Stale/conflicting fact still active in memory: {stale!r}")

    for slug in expectations.get("wiki_must_exist") or []:
        ok = slug in wiki_slugs
        checks[f"wiki_exists:{slug}"] = ok
        if not ok:
            failures.append(f"Expected Wiki page not found: {slug!r}")

    return checks, failures
