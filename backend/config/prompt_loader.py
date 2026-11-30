"""
Prompt 注册表加载器 — 阶段一

加载顺序: config/prompts/<prompt_id>/base.md (只读) + tone.md
→ workspace/overrides/prompts/<prompt_id>/tone.md (若存在则覆盖 tone)

registry.yaml 为唯一索引; base.md 不可被 workspace 覆盖。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from cpa_core.domains import career_navigation
from cpa_platform.config_runtime.prompt_loader import (
    PromptRegistry as _PlatformPromptRegistry,
    PromptRegistryError,
)

from .loader import _backend_root, resolve_workspace_dir

_PROMPT_CACHE: Optional["PromptRegistry"] = None
_NAVIGATION_ROOT = Path(career_navigation.__file__).parent / "assets" / "prompts"
_NAVIGATION_ASSETS = frozenset(
    f"{prompt_id}/{layer}.md"
    for prompt_id in ("report.resume_diagnostic.user", "report.role_directions.user", "report.summary.user")
    for layer in ("base", "tone")
)


class PromptRegistry(_PlatformPromptRegistry):
    """Compatibility entrypoint using the existing CPA asset roots."""

    def __init__(self):
        super().__init__(
            _backend_root() / "config" / "prompts",
            lambda: resolve_workspace_dir(),
        )

    def _repo_asset_path(self, relative: str) -> Path:
        if relative in _NAVIGATION_ASSETS:
            return _NAVIGATION_ROOT / relative
        return super()._repo_asset_path(relative)


def init_prompt_registry(*, force: bool = False) -> PromptRegistry:
    """启动时加载 Prompt 注册表"""
    global _PROMPT_CACHE
    if _PROMPT_CACHE is not None and not force:
        return _PROMPT_CACHE
    _PROMPT_CACHE = PromptRegistry()
    return _PROMPT_CACHE


def get_prompt_registry() -> PromptRegistry:
    if _PROMPT_CACHE is None:
        return init_prompt_registry()
    return _PROMPT_CACHE


def load_prompt(prompt_id: str, **variables: Any) -> str:
    """便捷函数: 加载并组装 prompt"""
    return get_prompt_registry().load(prompt_id, **variables)
