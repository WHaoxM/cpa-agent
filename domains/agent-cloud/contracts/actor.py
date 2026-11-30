"""Server-authoritative actor and tenant scope contracts."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ActorScope(BaseModel):
    """Authoritative caller identity injected by edge authentication, never by prompts."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tenant_id: str = Field(default="default", min_length=1, max_length=64)
    user_id: str = Field(min_length=1, max_length=64)
    role: Literal["user", "admin", "service"] = "user"

    @property
    def owner_key(self) -> str:
        return f"{self.tenant_id}:{self.user_id}"
