"""Shared YAML/layer mechanics without CPA rule types or asset paths."""

from __future__ import annotations

import os
from copy import deepcopy
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set

import yaml


class RulesConfigError(Exception):
    """规则配置加载或校验失败"""


def resolve_workspace_dir(repo_root: Path) -> Optional[Path]:
    explicit = os.environ.get("WORKSPACE_PATH", "").strip()
    if explicit:
        path = Path(explicit)
        if not path.is_dir():
            raise RulesConfigError(f"WORKSPACE_PATH 目录不存在: {path}")
        return path

    workspace_id = os.environ.get("WORKSPACE_ID", "default")
    path = repo_root / "workspace" / workspace_id
    return path if path.is_dir() else None


def _load_yaml(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        raise RulesConfigError(f"配置文件不存在: {path}")
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict):
        raise RulesConfigError(f"YAML 根节点必须是对象: {path}")
    return data


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    result = deepcopy(base)
    for key, value in override.items():
        if (
            key in result
            and isinstance(result[key], dict)
            and isinstance(value, dict)
        ):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


def _leaf_paths(data: Dict[str, Any], prefix: str = "") -> Set[str]:
    paths: Set[str] = set()
    for key, value in data.items():
        path = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict) and value:
            paths.update(_leaf_paths(value, path))
        else:
            paths.add(path)
    return paths


def _is_path_allowed(path: str, allowed: List[str]) -> bool:
    return any(path == item or path.startswith(item + ".") for item in allowed)


def _validate_workspace_override(
    override: Dict[str, Any],
    allowed: List[str],
) -> None:
    if not override:
        return
    invalid = [
        p for p in sorted(_leaf_paths(override))
        if not _is_path_allowed(p, allowed)
    ]
    if invalid:
        raise RulesConfigError(
            "workspace overrides/rules.yaml 含未授权键: "
            + ", ".join(invalid)
            + f"；允许路径见 override_whitelist.yaml: {allowed}"
        )


def load_rule_layers(
    defaults: Dict[str, Any],
    *,
    whitelist_path: Path,
    resolve_workspace_dir: Callable[[], Optional[Path]],
) -> Dict[str, Any]:
    whitelist = _load_yaml(whitelist_path)
    allowed = whitelist.get("allowed") or []
    if not isinstance(allowed, list):
        raise RulesConfigError("override_whitelist.yaml: allowed 必须是列表")

    workspace_dir = resolve_workspace_dir()
    override_path = (
        workspace_dir / "overrides" / "rules.yaml"
        if workspace_dir
        else None
    )
    override: Dict[str, Any] = {}
    if override_path and override_path.is_file():
        with override_path.open("r", encoding="utf-8") as f:
            raw_override = yaml.safe_load(f)
        # workspace override 允许为空（仅注释）→ 视作无覆盖
        if raw_override is None:
            override = {}
        elif isinstance(raw_override, dict):
            override = raw_override
        else:
            raise RulesConfigError(
                f"workspace overrides/rules.yaml 根节点必须是对象: {override_path}"
            )
        _validate_workspace_override(override, allowed)

    return _deep_merge(defaults, override)
