"""L2 processor: Lightweight LLM 1-Pass Classifier & Summarizer with Confidence-Gated Triage.

Uses INTEL_EXTRACT_MODEL (OpenAI-compatible API) for semantic genre classification, clean summary,
viewpoint extraction, and empirical effort hints — NOT brittle keyword presets.
Honestly reports `classified_by = "llm_not_configured"` when API key is absent.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Literal

import httpx

GenreKind = Literal[
    "job_post",
    "interview_exp",
    "career_viewpoint",
    "project_showcase",
    "industry_news",
    "noise",
    "unclassified",
]
TriageRoute = Literal["early_exit", "accept_native", "escalate_deep"]

LlmInvokeFn = Callable[[str, str], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class LlmDocumentAnalysis:
    classified_by: str
    genre: GenreKind
    clean_summary: str
    key_viewpoints: list[str] = field(default_factory=list)
    effort_hours_hint: float | None = None
    sentiment: Literal["positive", "neutral", "caution"] = "neutral"
    confidence: float = 0.0
    info_density: float = 0.0
    triage_route: TriageRoute = "accept_native"


def route_triage_decision(
    *,
    genre: GenreKind,
    confidence: float,
    info_density: float,
) -> TriageRoute:
    """Confidence-Gated Triage routing: early exit noise, escalate high-value uncertain docs."""
    if genre == "noise" or info_density < 0.30:
        return "early_exit"
    if confidence < 0.75 and info_density >= 0.70:
        return "escalate_deep"
    return "accept_native"


_SYSTEM_PROMPT = (
    "You are a career intelligence analyst. Given a cleaned Markdown document from a tech/recruitment platform, "
    "return STRICT JSON with keys: genre (job_post|interview_exp|career_viewpoint|project_showcase|industry_news|noise), "
    "clean_summary (1-2 concise Chinese sentences), key_viewpoints (array of strings), "
    "effort_hours_hint (number or null if real project/prep hours mentioned), "
    "sentiment (positive|neutral|caution), confidence (0..1), info_density (0..1)."
)


class LightweightLlmClassifier:
    """1-Pass lightweight LLM classifier & summarizer with honest unconfigured degradation."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        invoker: LlmInvokeFn | None = None,
        max_input_chars: int = 2500,
    ) -> None:
        self._api_key = (api_key if api_key is not None else os.getenv("INTEL_LLM_API_KEY", "")).strip()
        self._base_url = (
            base_url if base_url is not None else os.getenv("INTEL_LLM_BASE_URL", "https://api.openai.com/v1")
        ).strip().rstrip("/")
        self._model = (model if model is not None else os.getenv("INTEL_EXTRACT_MODEL", "qwen-turbo")).strip()
        self._invoker = invoker
        self._max_input_chars = max_input_chars

    def is_configured(self) -> bool:
        return self._invoker is not None or bool(self._api_key)

    async def _default_invoke(self, system_prompt: str, user_text: str) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=25.0) as client:
            resp = await client.post(
                f"{self._base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"},
                json={
                    "model": self._model,
                    "temperature": 0.1,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_text},
                    ],
                },
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
            return json.loads(content)

    async def analyze(self, clean_markdown: str, *, platform: str = "") -> LlmDocumentAnalysis:
        if not self.is_configured():
            return LlmDocumentAnalysis(
                classified_by="llm_not_configured",
                genre="unclassified",
                clean_summary=clean_markdown[:180].strip(),
                confidence=0.0,
                info_density=0.5,
                triage_route="accept_native",
            )

        snippet = f"[platform={platform}]\n{clean_markdown[: self._max_input_chars]}"
        fn = self._invoker or self._default_invoke
        raw = await fn(_SYSTEM_PROMPT, snippet)

        genre = str(raw.get("genre") or "unclassified")
        valid_genres = {
            "job_post",
            "interview_exp",
            "career_viewpoint",
            "project_showcase",
            "industry_news",
            "noise",
            "unclassified",
        }
        norm_genre: GenreKind = genre if genre in valid_genres else "unclassified"  # type: ignore[assignment]
        conf = max(0.0, min(1.0, float(raw.get("confidence", 0.5))))
        density = max(0.0, min(1.0, float(raw.get("info_density", 0.5))))
        sentiment_raw = str(raw.get("sentiment") or "neutral")
        sentiment = sentiment_raw if sentiment_raw in {"positive", "neutral", "caution"} else "neutral"
        effort_raw = raw.get("effort_hours_hint")
        effort = float(effort_raw) if isinstance(effort_raw, (int, float)) and effort_raw > 0 else None

        route = route_triage_decision(genre=norm_genre, confidence=conf, info_density=density)
        return LlmDocumentAnalysis(
            classified_by=f"llm:{self._model}",
            genre=norm_genre,
            clean_summary=str(raw.get("clean_summary") or "").strip(),
            key_viewpoints=[str(v).strip() for v in (raw.get("key_viewpoints") or []) if str(v).strip()],
            effort_hours_hint=effort,
            sentiment=sentiment,  # type: ignore[arg-type]
            confidence=round(conf, 3),
            info_density=round(density, 3),
            triage_route=route,
        )
