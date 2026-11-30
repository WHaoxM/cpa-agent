"""Shared public-text redaction policy for CPA's Agent transports."""

import re
from typing import Optional

_PHONE_RE = re.compile(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_ID_CARD_RE = re.compile(r"\b(\d{6})\d{8}(\d{3}[\dXx])\b")


def redact_text(text: str, *, max_len: Optional[int] = 160) -> str:
    if not text:
        return ""
    out = str(text)
    out = _PHONE_RE.sub(r"\1****\2", out)
    out = _EMAIL_RE.sub("[email]", out)
    out = _ID_CARD_RE.sub(r"\1********\2", out)
    if "profile_json=" in out or "posting_json=" in out:
        out = re.sub(r"profile_json=\{[^}]{0,2000}", "profile_json=[redacted]", out)
        out = re.sub(r"posting_json=\{[^}]{0,2000}", "posting_json=[redacted]", out)
    if max_len is not None and len(out) > max_len:
        out = out[:max_len - 1] + "…"
    return out
