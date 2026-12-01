"""Thin ModelProvider protocol and OpenAI-compatible streaming adapter (DeepSeek/Qwen/OpenAI/Ollama)."""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from openai import AsyncOpenAI

from contracts import TokenUsage, ToolCallRequest, ToolSpec


@dataclass(slots=True)
class ModelChunk:
    """Single streamed increment from a model provider."""

    kind: Literal["text_delta", "reasoning_delta", "tool_call", "usage", "done"]
    text: str = ""
    tool_call: ToolCallRequest | None = None
    usage: TokenUsage | None = None
    finish_reason: str | None = None


_VISION_MODEL_HINTS = (
    "gpt-4o",
    "gpt-4.1",
    "gpt-5",
    "o3",
    "o4",
    "claude-3",
    "claude-4",
    "gemini",
    "qwen-vl",
    "qwen2-vl",
    "qwen2.5-vl",
    "qwen3-vl",
    "glm-4v",
    "glm-4.5v",
    "doubao-vision",
    "vision",
    "llava",
    "pixtral",
    "internvl",
)


def infer_input_modalities(model_name: str, env_override: str | None = None) -> tuple[str, ...]:
    """Resolve supported input modalities (DSH/Codex route capability gate)."""
    if env_override and env_override.strip():
        parts = tuple(p.strip().lower() for p in env_override.split(",") if p.strip())
        if parts:
            return parts
    lowered = model_name.lower()
    if any(hint in lowered for hint in _VISION_MODEL_HINTS):
        return ("text", "image")
    return ("text",)


@dataclass(slots=True)
class ModelConfig:
    """Runtime model configuration resolved from env or explicit parameters."""

    model: str
    api_key: str
    base_url: str | None = None
    temperature: float = 0.2
    max_tokens: int = 4096
    timeout_seconds: float = 120.0
    input_modalities: tuple[str, ...] = ("text",)

    @classmethod
    def from_env(cls) -> ModelConfig:
        api_key = os.getenv("AGENT_LLM_API_KEY") or os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY") or ""
        base_url = os.getenv("AGENT_LLM_BASE_URL") or os.getenv("LLM_BASE_URL") or os.getenv("OPENAI_BASE_URL") or None
        model = os.getenv("AGENT_LLM_MODEL") or os.getenv("LLM_MODEL_NAME") or "deepseek-chat"
        modalities = infer_input_modalities(model, os.getenv("AGENT_LLM_INPUT_MODALITIES"))
        return cls(
            model=model,
            api_key=api_key,
            base_url=base_url,
            temperature=float(os.getenv("AGENT_LLM_TEMPERATURE", "0.2")),
            max_tokens=int(os.getenv("AGENT_LLM_MAX_TOKENS", "4096")),
            input_modalities=modalities,
        )

    @classmethod
    def from_auxiliary_env(cls, slot: Literal["vision", "reflect"]) -> ModelConfig | None:
        """Hermes-style auxiliary model slot routing (`AGENT_VISION_*` / `AGENT_REFLECT_*`)."""
        prefix = f"AGENT_{slot.upper()}_"
        model = os.getenv(f"{prefix}MODEL", "").strip()
        if not model:
            return None
        api_key = (
            os.getenv(f"{prefix}API_KEY")
            or os.getenv("AGENT_LLM_API_KEY")
            or os.getenv("LLM_API_KEY")
            or os.getenv("OPENAI_API_KEY")
            or ""
        )
        if not api_key:
            return None
        base_url = (
            os.getenv(f"{prefix}BASE_URL")
            or os.getenv("AGENT_LLM_BASE_URL")
            or os.getenv("LLM_BASE_URL")
            or os.getenv("OPENAI_BASE_URL")
            or None
        )
        default_modalities = ("text", "image") if slot == "vision" else infer_input_modalities(model)
        return cls(
            model=model,
            api_key=api_key,
            base_url=base_url,
            temperature=0.1,
            max_tokens=int(os.getenv(f"{prefix}MAX_TOKENS", "2048")),
            input_modalities=default_modalities,
        )


class ModelProvider(Protocol):
    """Pluggable LLM provider protocol (OpenAI-compatible, Anthropic, or test double)."""

    @property
    def default_model(self) -> str: ...

    @property
    def supports_image_input(self) -> bool: ...

    def stream_chat(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: Sequence[ToolSpec],
        model: str | None = None,
        max_tokens: int | None = None,
    ) -> AsyncIterator[ModelChunk]: ...


class OpenAICompatibleProvider:
    """Streaming adapter for DeepSeek, DeepSeek-Reasoner, Qwen, OpenAI, vLLM, and Ollama."""

    def __init__(self, config: ModelConfig, *, max_retries: int | None = None) -> None:
        if not config.api_key:
            raise ValueError("Model API key is required (set AGENT_LLM_API_KEY or LLM_API_KEY).")
        self._config = config
        self._client = AsyncOpenAI(
            api_key=config.api_key,
            base_url=config.base_url,
            timeout=config.timeout_seconds,
            **({"max_retries": max_retries} if max_retries is not None else {}),
        )

    @property
    def default_model(self) -> str:
        return self._config.model

    @property
    def supports_image_input(self) -> bool:
        return "image" in self._config.input_modalities

    async def stream_chat(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: Sequence[ToolSpec],
        model: str | None = None,
        max_tokens: int | None = None,
        response_format: dict[str, Any] | None = None,
        temperature: float | None = None,
    ) -> AsyncIterator[ModelChunk]:
        kwargs: dict[str, Any] = {
            "model": model or self._config.model,
            "messages": messages,
            "stream": True,
            "stream_options": {"include_usage": True},
            "temperature": temperature if temperature is not None else self._config.temperature,
            "max_tokens": max_tokens or self._config.max_tokens,
        }
        if tools:
            kwargs["tools"] = [t.to_openai_tool() for t in tools]
            kwargs["tool_choice"] = "auto"

        if response_format is not None:
            if tools:
                raise ValueError("structured response format does not invoke tools")
            # Some compatible providers only support JSON Schema with a full response.
            kwargs.update(stream=False, response_format=response_format)
            kwargs.pop("stream_options")
            completion = await self._client.chat.completions.create(**kwargs)
            usage = _provider_usage(getattr(completion, "usage", None))
            if usage is not None:
                yield ModelChunk(kind="usage", usage=usage)
            if completion.choices:
                choice = completion.choices[0]
                if choice.message.content:
                    yield ModelChunk(kind="text_delta", text=choice.message.content)
                yield ModelChunk(kind="done", finish_reason=choice.finish_reason)
            return

        pending_tool_calls: dict[int, dict[str, str]] = {}
        finish_reason: str | None = None

        stream = await self._client.chat.completions.create(**kwargs)
        async for chunk in stream:
            usage = _provider_usage(getattr(chunk, "usage", None))
            if usage is not None:
                yield ModelChunk(kind="usage", usage=usage)

            if not chunk.choices:
                continue
            choice = chunk.choices[0]
            if choice.finish_reason:
                finish_reason = choice.finish_reason
            delta = choice.delta
            if delta is None:
                continue

            reasoning = getattr(delta, "reasoning_content", None)
            if reasoning:
                yield ModelChunk(kind="reasoning_delta", text=str(reasoning))

            if delta.content:
                yield ModelChunk(kind="text_delta", text=str(delta.content))

            if delta.tool_calls:
                for tc in delta.tool_calls:
                    idx = tc.index
                    slot = pending_tool_calls.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                    if tc.id:
                        slot["id"] = tc.id
                    if tc.function:
                        if tc.function.name:
                            slot["name"] += tc.function.name
                        if tc.function.arguments:
                            slot["arguments"] += tc.function.arguments

        for idx in sorted(pending_tool_calls):
            raw = pending_tool_calls[idx]
            parsed_args: dict[str, Any]
            try:
                parsed = json.loads(raw["arguments"] or "{}")
                parsed_args = parsed if isinstance(parsed, dict) else {"value": parsed}
            except json.JSONDecodeError:
                parsed_args = {"_raw_arguments": raw["arguments"], "_parse_error": True}
            yield ModelChunk(
                kind="tool_call",
                tool_call=ToolCallRequest(
                    call_id=raw["id"] or f"call_{idx}",
                    tool_name=raw["name"],
                    arguments=parsed_args,
                ),
            )

        yield ModelChunk(kind="done", finish_reason=finish_reason or "stop")


def _provider_usage(usage_obj):
    if usage_obj is None:
        return None
    details = getattr(usage_obj, "prompt_tokens_details", None)
    cached = (getattr(details, "cached_tokens", 0) if details is not None
              else getattr(usage_obj, "prompt_cache_hit_tokens", 0))
    return TokenUsage(
        prompt_tokens=int(getattr(usage_obj, "prompt_tokens", 0) or 0),
        completion_tokens=int(getattr(usage_obj, "completion_tokens", 0) or 0),
        total_tokens=int(getattr(usage_obj, "total_tokens", 0) or 0),
        cached_prompt_tokens=int(cached or 0), authoritative=True,
    )


@dataclass(slots=True)
class ScriptedResponse:
    """Deterministic single-step model output for offline tests and demos."""

    text_chunks: list[str] = field(default_factory=list)
    reasoning_chunks: list[str] = field(default_factory=list)
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    usage: TokenUsage | None = None
    delay_seconds: float = 0.0


class ScriptedModelProvider:
    """Deterministic streaming ModelProvider recording all received requests for verification."""

    def __init__(
        self,
        responses: Sequence[ScriptedResponse],
        *,
        model_name: str = "scripted-model",
        supports_image: bool = False,
    ) -> None:
        self._responses = list(responses)
        self._model_name = model_name
        self._supports_image = supports_image
        self.recorded_calls: list[dict[str, Any]] = []

    @property
    def default_model(self) -> str:
        return self._model_name

    @property
    def supports_image_input(self) -> bool:
        return self._supports_image

    def push(self, response: ScriptedResponse) -> None:
        self._responses.append(response)

    async def stream_chat(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: Sequence[ToolSpec],
        model: str | None = None,
        max_tokens: int | None = None,
    ) -> AsyncIterator[ModelChunk]:
        import asyncio

        self.recorded_calls.append(
            {
                "model": model or self._model_name,
                "messages": list(messages),
                "tool_names": [t.name for t in tools],
                "max_tokens": max_tokens,
            }
        )
        if not self._responses:
            raise RuntimeError("ScriptedModelProvider ran out of scripted responses.")
        step = self._responses.pop(0)
        for r in step.reasoning_chunks:
            if step.delay_seconds:
                await asyncio.sleep(step.delay_seconds)
            yield ModelChunk(kind="reasoning_delta", text=r)
        for t in step.text_chunks:
            if step.delay_seconds:
                await asyncio.sleep(step.delay_seconds)
            yield ModelChunk(kind="text_delta", text=t)
        for tc in step.tool_calls:
            yield ModelChunk(kind="tool_call", tool_call=tc)
        if step.usage is not None:
            yield ModelChunk(kind="usage", usage=step.usage)
        yield ModelChunk(kind="done", finish_reason="tool_calls" if step.tool_calls else "stop")
