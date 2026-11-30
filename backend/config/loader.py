"""
业务规则配置加载器 — 阶段一

加载顺序: config/defaults/rules/*.yaml → workspace/overrides/rules.yaml（白名单校验）
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

from cpa_platform.config_runtime.loader import (
    RulesConfigError,
    _deep_merge,
    _load_yaml,
    load_rule_layers,
    resolve_workspace_dir as _resolve_workspace_dir,
)

_RULES: Optional["RulesConfig"] = None


@dataclass(frozen=True)
class RulesConfig:
    """合并后的业务规则配置（只读视图）"""

    matching: Dict[str, Any]
    thresholds: Dict[str, Any]
    scoring_tables: Dict[str, Any]

    @property
    def dimension_weights(self) -> Dict[str, float]:
        return self.matching["dimension_weights"]

    @property
    def semantic_weight(self) -> float:
        return float(self.matching["skill_coverage_formula"]["semantic_weight"])

    @property
    def match_gates(self) -> Dict[str, float]:
        return self.matching["match_gates"]

    @property
    def alias_threshold(self) -> float:
        return float(self.thresholds["entity_normalizer"]["alias"])

    @property
    def related_threshold(self) -> float:
        return float(self.thresholds["entity_normalizer"]["related"])

    @property
    def semantic_cosine_threshold(self) -> float:
        return float(self.thresholds["semantic"]["cosine"])

    @property
    def competitiveness_levels(self) -> Dict[str, int]:
        return self.thresholds["portrait"]["competitiveness_levels"]

    @property
    def match_level_thresholds(self) -> Dict[str, int]:
        """match_level 阈值: {excellent, good, fair}"""
        return self.thresholds["match_level"]

    @property
    def d3_params(self) -> Dict[str, Any]:
        """D3 软技能评分参数 (matcher._calc_d3_detailed 使用)"""
        return self.thresholds["d3"]


def _backend_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _repo_root() -> Path:
    backend = _backend_root()
    parent = backend.parent
    if (parent / "workspace").is_dir() or (parent / "CONTEXT.md").is_file():
        return parent
    return backend


def _defaults_rules_dir() -> Path:
    return _backend_root() / "config" / "defaults" / "rules"


def resolve_workspace_dir() -> Optional[Path]:
    return _resolve_workspace_dir(_repo_root())


def _load_defaults() -> Dict[str, Any]:
    rules_dir = _defaults_rules_dir()
    merged: Dict[str, Any] = {}
    for name in ("matching.yaml", "thresholds.yaml", "scoring_tables.yaml"):
        path = rules_dir / name
        section = _load_yaml(path)
        merged = _deep_merge(merged, section)
    return merged


def _build_rules_config() -> RulesConfig:
    defaults = _load_defaults()
    merged = load_rule_layers(
        defaults,
        whitelist_path=_defaults_rules_dir() / "override_whitelist.yaml",
        resolve_workspace_dir=resolve_workspace_dir,
    )

    for section in ("matching", "thresholds", "scoring_tables"):
        if section not in merged:
            raise RulesConfigError(f"合并后缺少配置段: {section}")

    return RulesConfig(
        matching=merged["matching"],
        thresholds=merged["thresholds"],
        scoring_tables=merged["scoring_tables"],
    )


def init_rules_config(*, force: bool = False) -> RulesConfig:
    """启动时加载规则配置（失败则抛 RulesConfigError）"""
    global _RULES
    if _RULES is not None and not force:
        return _RULES
    _RULES = _build_rules_config()
    return _RULES


def get_rules_config() -> RulesConfig:
    if _RULES is None:
        return init_rules_config()
    return _RULES


def competitiveness_level(score: float, rules: Optional[RulesConfig] = None) -> str:
    levels = (rules or get_rules_config()).competitiveness_levels
    if score >= levels["extreme"]:
        return "极强"
    if score >= levels["strong"]:
        return "强"
    if score >= levels["medium"]:
        return "中等"
    if score >= levels["weak"]:
        return "偏弱"
    return "弱"


# ---------------------------------------------------------------------------
# grep / llm_extraction / chunking 配置加载器
# ---------------------------------------------------------------------------

_GREP_CONFIG: Optional[Dict[str, Any]] = None
_EXTRACTION_CONFIG: Optional[Dict[str, Any]] = None
_CHUNKING_CONFIG: Optional[Dict[str, Any]] = None


def _load_rules_yaml(filename: str) -> Dict[str, Any]:
    """加载 config/defaults/rules/{filename}.yaml"""
    path = _defaults_rules_dir() / filename
    return _load_yaml(path)


def get_grep_config() -> Dict[str, Any]:
    """加载 grep 搜索配置（含关键词库 + 语义匹配配置）"""
    global _GREP_CONFIG
    if _GREP_CONFIG is None:
        _GREP_CONFIG = _load_rules_yaml("grep.yaml")
    return _GREP_CONFIG


def get_extraction_config() -> Dict[str, Any]:
    """加载 LLM 抽取配置（含窗口大小 + 归一化规则）"""
    global _EXTRACTION_CONFIG
    if _EXTRACTION_CONFIG is None:
        _EXTRACTION_CONFIG = _load_rules_yaml("llm_extraction.yaml")
    return _EXTRACTION_CONFIG


def get_chunking_config() -> Dict[str, Any]:
    """加载分块策略配置（含语义分块 + 文件类型配置）"""
    global _CHUNKING_CONFIG
    if _CHUNKING_CONFIG is None:
        _CHUNKING_CONFIG = _load_rules_yaml("chunking.yaml")
    return _CHUNKING_CONFIG


def reload_all_configs() -> None:
    """强制刷新所有配置缓存（包括 rules、grep、extraction、chunking）"""
    global _RULES, _GREP_CONFIG, _EXTRACTION_CONFIG, _CHUNKING_CONFIG
    _RULES = None
    _GREP_CONFIG = None
    _EXTRACTION_CONFIG = None
    _CHUNKING_CONFIG = None
