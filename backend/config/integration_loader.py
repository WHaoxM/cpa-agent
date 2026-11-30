"""
集成配置加载器 — 阶段二 2B

加载 config/defaults/integrations/*.yaml，与 .env 配合：
- .env: 密钥 (LLM_API_KEY, LLM_BASE_URL, LLM_MODEL_NAME, CPA_MILVUS_URI, MYSQL_HOST, ...)
- YAML:  业务默认值 (provider presets, model names, dimensions, agent params)
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

from cpa_platform.config_runtime import integration_loader as _platform

from .loader import _backend_root

_CACHE: Dict[str, Any] = {}


def _integrations_dir() -> Path:
    return _backend_root() / "config" / "defaults" / "integrations"


def _load_yaml(name: str) -> Dict[str, Any]:
    return _platform.load_integration_yaml(_integrations_dir(), _CACHE, name)


# ── LLM Provider ────────────────────────────────────────────────

def get_llm_provider_presets() -> Dict[str, Dict[str, Any]]:
    """LLM Provider presets (base_url + model)"""
    return _load_yaml("llm.yaml").get("providers", {})


def get_provider_presets() -> Dict[str, Dict[str, Any]]:
    """get_llm_provider_presets 的别名（与 app/config.py 命名一致）"""
    return get_llm_provider_presets()


def get_default_provider() -> str:
    return _load_yaml("llm.yaml").get("defaults", {}).get("provider", "openai")


def get_default_timeout() -> int:
    return _load_yaml("llm.yaml").get("defaults", {}).get("timeout", 120)


def get_failover_order() -> list:
    return _platform.get_failover_order(_load_yaml, get_default_provider)


def resolve_provider_api_key(provider: str) -> Optional[str]:
    return _platform.resolve_provider_api_key(provider, get_default_provider)


def get_provider_config(provider: Optional[str] = None) -> Dict[str, Any]:
    return _platform.get_provider_config(
        provider,
        get_default_provider=get_default_provider,
        get_llm_provider_presets=get_llm_provider_presets,
        resolve_provider_api_key=resolve_provider_api_key,
        get_default_timeout=get_default_timeout,
    )


# ── Embedding ────────────────────────────────────────────────────

def get_embedding_config() -> Dict[str, Any]:
    """Embedding 服务配置"""
    return _load_yaml("embedding.yaml").get("model", {})


def get_embedding_model_name() -> str:
    return get_embedding_config().get("name", "BAAI/bge-m3")


def get_embedding_dimension() -> int:
    return get_embedding_config().get("dimension", 1024)


# ── Agent ────────────────────────────────────────────────────────

def get_react_agent_config() -> Dict[str, Any]:
    return _load_yaml("agent.yaml").get("react_agent", {})


def get_langgraph_agent_config() -> Dict[str, Any]:
    return _load_yaml("agent.yaml").get("langgraph_agent", {})


def get_ethics_filter_config() -> Dict[str, Any]:
    return _load_yaml("agent.yaml").get("ethics_filter", {})


# ── 缓存清理 ─────────────────────────────────────────────────────

def reload() -> None:
    _CACHE.clear()
