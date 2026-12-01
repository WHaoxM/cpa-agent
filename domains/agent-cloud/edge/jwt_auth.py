"""Cross-language HS256 JWT verifier & plan-based TurnBudget ceiling for agent-cloud L4 HTTP edge.

Matches `packages/contracts/auth_jwt_claims.schema.json` issued by `domains/account-billing`.
Uses Python stdlib only (`hmac`, `hashlib`, `base64`, `json`) to keep edge dependencies minimal.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any

from contracts import TurnBudget


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def verify_hs256_jwt(
    token: str,
    secret: str,
    *,
    expected_issuer: str | None = "cpa-account-billing",
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Verify an HS256 JWT and return its validated claims dict. Raises ValueError on any failure."""
    parts = token.strip().split(".")
    if len(parts) != 3:
        raise ValueError("Malformed JWT: expected 3 segments.")

    header_b64, payload_b64, sig_b64 = parts
    try:
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception as exc:
        raise ValueError("Malformed JWT JSON payload.") from exc

    if not isinstance(header, dict) or header.get("alg") != "HS256":
        raise ValueError("Unsupported JWT algorithm (expected HS256).")
    if not isinstance(payload, dict):
        raise ValueError("Invalid JWT claims object.")

    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = _b64url_encode(hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest())
    if not hmac.compare_digest(expected_sig, sig_b64):
        raise ValueError("Invalid JWT signature.")

    now = time.time() if now_ts is None else now_ts
    exp = payload.get("exp")
    if not isinstance(exp, (int, float)) or now >= float(exp):
        raise ValueError("JWT expired.")

    if expected_issuer is not None and payload.get("iss") != expected_issuer:
        raise ValueError("Invalid JWT issuer.")

    sub = str(payload.get("sub") or "").strip()
    if not sub:
        raise ValueError("JWT missing subject (sub).")

    return payload


_PLAN_BUDGET_CEILINGS: dict[str, tuple[int, int]] = {
    # (max_steps, max_tool_calls)
    "free": (4, 6),
    "campus": (8, 16),
    "pro": (12, 24),
}


def clamp_turn_budget_for_plan(plan: str | None, requested: TurnBudget | None) -> TurnBudget:
    """Enforce per-plan TurnBudget ceiling so free-tier requests cannot exhaust LLM spend."""
    base = requested.model_copy() if requested is not None else TurnBudget()
    if not plan:
        return base
    max_steps_cap, max_tools_cap = _PLAN_BUDGET_CEILINGS.get(plan.lower(), _PLAN_BUDGET_CEILINGS["free"])
    return base.model_copy(
        update={
            "max_steps": min(base.max_steps, max_steps_cap),
            "max_tool_calls": min(base.max_tool_calls, max_tools_cap),
        }
    )
