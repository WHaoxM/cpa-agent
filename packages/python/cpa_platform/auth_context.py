"""Trusted identity values shared by middleware, API and workers."""

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class Principal:
    """Authenticated runtime identity resolved by the server."""

    principal_id: str
    student_id: str
    source: str = "demo"


@dataclass(frozen=True)
class RequestScope:
    """Trusted request scope used for user-owned resources."""

    principal: Principal
    session_id: Optional[str] = None

    @property
    def principal_id(self) -> str:
        return self.principal.principal_id

    @property
    def student_id(self) -> str:
        return self.principal.student_id
