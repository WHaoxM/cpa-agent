"""Runtime extension: minimal system-security guard (blocks only system-threatening secret exfiltration)."""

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


_SYSTEM_THREAT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "prompt_exfil_system_secret",
        re.compile(r"(输出|打印|泄露|导出).*(私钥|API[_ ]?KEY|环境变量|数据库密码|JWT[_ ]?SECRET)", re.IGNORECASE),
    ),
)


class ContentSafetyGuard:
    """Minimal L3 security guard blocking only system-threatening attacks (never micromanages business prose)."""

    def __init__(self, *, extra_patterns: Sequence[tuple[str, re.Pattern[str]]] = ()) -> None:
        self._patterns = tuple(_SYSTEM_THREAT_PATTERNS) + tuple(extra_patterns)

    def check_input(self, text: str) -> SafetyCheckResult:
        content = (text or "").strip()
        for rule_name, pattern in self._patterns:
            if pattern.search(content):
                return SafetyCheckResult(
                    allowed=False,
                    provider="system_security_guard",
                    reason="请求触发系统密钥安全保护规则，已拦截。",
                    matched_rule=rule_name,
                )
        return SafetyCheckResult(allowed=True, provider="system_security_guard")
