"""
词典加载器 — 阶段二 2A

加载 config/defaults/dictionaries/*.yaml，提供向后兼容的 Python 模块常量。
正则模式（PII/DATE）保留在代码中，仅词表走 YAML。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import yaml

from cpa_core.domains.document_intelligence import dictionary_loader as _document_dictionaries
from cpa_core.domains.document_intelligence.dictionary_loader import (
    get_skill_extractor_dict,
    get_skill_extractor_skills,
    get_skill_extractor_aliases,
    get_skill_extractor_proficiency_levels,
    get_skill_extractor_context_keywords,
    get_llm_skill_aux,
    get_tech_context_negative,
    get_soft_skill_keywords,
    get_high_confidence_skills,
    get_level_confidence_mapping,
    get_soft_skill_discount,
    get_default_confidence,
    get_llm_category_map,
    get_llm_skill_to_category,
    get_degree_keywords,
    get_role_keywords,
    get_company_suffixes,
)

from .loader import _backend_root, RulesConfigError

_CACHE: Dict[str, Any] = {}


def _dict_dir() -> Path:
    return _backend_root() / "config" / "defaults" / "dictionaries"


def _load_yaml(name: str) -> Dict[str, Any]:
    if name in _CACHE:
        return _CACHE[name]
    path = _dict_dir() / name
    if not path.is_file():
        raise RulesConfigError(f"词典文件不存在: {path}")
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict):
        raise RulesConfigError(f"词典 YAML 根节点必须是对象: {path}")
    _CACHE[name] = data
    return data


def get_skill_categories() -> Dict[str, List[str]]:
    """技能分类词表 (6大类)"""
    data = _load_yaml("skill_lexicon.yaml")
    return data.get("skill_categories", {})


def get_known_skills_flat() -> List[str]:
    """扁平化的已知技能列表 (跨类别合并, 去重保序) — 供 KB fallback 关键词匹配"""
    seen: set = set()
    flat: List[str] = []
    for skills in get_skill_categories().values():
        for s in skills:
            if s not in seen:
                seen.add(s)
                flat.append(s)
    return flat


def get_position_categories() -> Dict[str, List[str]]:
    """具体岗位名分类词表 — 供 KB fallback 关键词匹配"""
    data = _load_yaml("position_lexicon.yaml")
    return data.get("position_categories", {})


def get_position_names_flat() -> List[str]:
    """扁平化的具体岗位名列表 (跨类别合并, 去重保序)"""
    seen: set = set()
    flat: List[str] = []
    for positions in get_position_categories().values():
        for p in positions:
            if p not in seen:
                seen.add(p)
                flat.append(p)
    return flat


# ── 实体规范库种子数据 (entity_seeds.yaml) ─────────────────────────
# 供 app/services/entity_normalizer.py:seed_canonical_entities 加载

def get_entity_seeds() -> Dict[str, Any]:
    """实体规范库种子数据完整数据"""
    return _load_yaml("entity_seeds.yaml")


def get_skill_category_map() -> Dict[str, str]:
    """skill_lexicon 英文分类 → 中文显示名映射"""
    return get_entity_seeds().get("skill_category_map", {})


def get_common_majors() -> List[str]:
    """常见专业列表"""
    return get_entity_seeds().get("common_majors", [])


def get_common_positions() -> List[str]:
    """常见职位列表"""
    return get_entity_seeds().get("common_positions", [])


def get_degree_seeds() -> Dict[str, List[str]]:
    """学历层次种子: {canonical_name: [aliases]}"""
    return get_entity_seeds().get("degree_seeds", {})


def get_cert_seeds() -> List[Dict[str, Any]]:
    """证书种子列表: [{canonical_name, category, aliases}]"""
    return get_entity_seeds().get("cert_seeds", [])


def get_ethics_sensitive_keywords() -> Dict[str, List[str]]:
    return _load_yaml("pii_patterns.yaml").get("ethics_sensitive_keywords", {})


def reload() -> None:
    """清空缓存，强制重新加载"""
    _CACHE.clear()
    _document_dictionaries.reload()
