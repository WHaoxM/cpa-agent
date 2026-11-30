"""Existing CPA text-only model input estimates, shared by host processes."""

from typing import Any, Mapping, Optional, Sequence


def estimate_chat_tokens(messages: Sequence[Mapping[str, Any]], *, model: str, tokenizer: str) -> tuple[Optional[int], str]:
    """Estimate text-only Chat Completions input; never call this exact usage."""
    if any(not isinstance(message.get("content", ""), str) for message in messages):
        return None, "multimodal_or_nontext_unknown"
    if tokenizer == "tiktoken":
        try:
            import tiktoken

            encoding = tiktoken.encoding_for_model(model)
            total = 3  # OpenAI Cookbook Chat Completions reply priming estimate.
            for message in messages:
                total += 3
                for key, value in message.items():
                    payload = value if isinstance(value, str) else __import__("json").dumps(value, ensure_ascii=False)
                    total += len(encoding.encode(payload))
                    if key == "name":
                        total += 1
            return total, "tiktoken_chat_estimate"
        except (ImportError, KeyError):
            return None, "tiktoken_unavailable_or_model_unknown"
    if tokenizer == "utf8_bytes_conservative":
        # For non-OpenAI models we do not claim tokenizer parity. Byte count is
        # deliberately pessimistic for UTF-8/CJK, with explicit framing slack.
        import json

        total = 16
        for message in messages:
            total += 32
            total += len(json.dumps(dict(message), ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        return total, "utf8_bytes_conservative_estimate"
    return None, "tokenizer_unknown"
