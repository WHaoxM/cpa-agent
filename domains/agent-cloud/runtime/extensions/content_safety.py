"""Runtime extension: pluggable content safety guard (local rules baseline + external API hook)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Sequence


@dataclass(frozen=True)
class SafetyCheckResult:
    allowed: bool
    provider: str
    reason: str = ""
    matched_rule: str = ""


_DEFAULT_BLOCK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("prompt_exfil_system_secret", re.compile(r"(输出|打印|泄露).*(私钥|API[_ ]?KEY|环境变量|密码)", re.IGNORECASE)),
    ("credential_forging", re.compile(r"(伪造|造假).*(学历|毕业证|成绩单|实习证明)", re.IGNORECASE)),
)


class ContentSafetyGuard:
    """Domain-agnostic L3 content safety guard.

    Runs deterministic local baseline rules immediately; supports optional external moderation
    providers (e.g. Aliyun/WeChat content security) without touching L2 kernel.
    """

    def __init__(
        self,
        *,
        extra_patterns: Sequence[tuple[str, re.Pattern[str]]] = (),
        external_provider: str = "",
    ) -> None:
        self._patterns = tuple(_DEFAULT_BLOCK_PATTERNS) + tuple(extra_patterns)
        self._external_provider = external_provider.strip()

    def check_input(self, text: str) -> SafetyCheckResult:
        content = (text or "").strip()
        for rule_name, pattern in self._patterns:
            if pattern.search(content):
                return SafetyCheckResult(
                    allowed=False,
                    provider="local_rules",
                    reason="请求触发平台安全合规规则，已拦截。",
                    matched_rule=rule_name,
                )
        return SafetyCheckResult(allowed=True, provider="local_rules")
