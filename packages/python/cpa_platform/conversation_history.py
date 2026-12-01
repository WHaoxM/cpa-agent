"""Search and page an already authorized list of ordinary conversation messages."""

import re
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class ConversationHistoryLookupInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    action: str = Field(..., description="search 查找旧消息；read 读取指定消息的一段")
    query: Optional[str] = Field(None, max_length=160)
    message_id: Optional[str] = Field(None, max_length=96)
    offset: int = Field(0, ge=0, le=10000)


def _terms(query):
    result = []
    for token in re.findall(r"[a-z0-9_]+|[\u3400-\u9fff]+", query.casefold()):
        if re.fullmatch(r"[\u3400-\u9fff]+", token):
            if len(token) <= 3:
                result.append(token)
            else:
                result.extend(token[index:index + 2] for index in range(len(token) - 1))
                result.extend(token[index:index + 3] for index in range(len(token) - 2))
        elif len(token) >= 2:
            result.append(token)
    return list(dict.fromkeys(result))[:32]


def _snippet(content, query, max_chars=280):
    normalized = content.casefold()
    positions = [normalized.find(term) for term in _terms(query) if normalized.find(term) >= 0]
    start = max(0, min(positions) - max_chars // 3) if positions else 0
    return ("…" if start else "") + content[start:start + max_chars] + (
        "…" if start + max_chars < len(content) else ""
    )


def _search(messages, query):
    terms = _terms(query)
    normalized_query = query.casefold().strip()
    scored = []
    for index, message in enumerate(messages):
        content = str(message.get("content") or "").casefold()
        hits = sum(min(3, content.count(term)) for term in terms if term)
        if normalized_query and normalized_query in content:
            hits += 5
        if hits:
            scored.append((hits, index, message))
    scored.sort(key=lambda entry: (entry[0], entry[1]), reverse=True)
    return [
        {"message_id": str(message.get("message_id") or "")[:96], "role": message.get("role"),
         "timestamp": str(message.get("timestamp") or "")[:64], "score": score,
         "excerpt": _snippet(str(message.get("content") or ""), query),
         "trust": "unverified_conversation_reference"}
        for score, _, message in scored[:5]
    ]


def lookup_history(*, action, query, message_id, offset, page, by_id):
    """Apply the existing bounded lookup rules; callers supply owner-bound readers."""
    if action == "search":
        if not (normalized := str(query or "").strip()):
            return {"status": "invalid_request", "reason": "query_required"}
        source = page(offset=offset, limit=100)
        if source.get("status") not in {"completed", "partial"}:
            return {"status": source.get("status", "unavailable"),
                    "reason": source.get("reason", "history_unavailable"), "results": []}
        messages = source.get("messages") or []
        hits = _search(messages, normalized)
        return {
            "status": "partial" if source["status"] == "partial" else "completed" if hits else "empty",
            "scanned_messages": len(messages), "offset": offset, "total_messages": source.get("total_messages"),
            "next_offset": source.get("next_offset"), "results": hits, "trust": "unverified_conversation_references",
        }
    if action != "read":
        return {"status": "invalid_request", "reason": "invalid_action"}
    if not isinstance(message_id, str) or not message_id or len(message_id) > 96:
        return {"status": "invalid_request", "reason": "message_id_required"}
    message = by_id(message_id)
    if message is None:
        return {"status": "unavailable", "reason": "message_not_available"}
    content = str(message.get("content") or "")
    if not 0 <= offset <= len(content):
        return {"status": "invalid_request", "reason": "offset_out_of_range"}
    chunk = content[offset:offset + 1200]
    next_offset = offset + len(chunk) if offset + len(chunk) < len(content) else None
    return {"status": "partial" if next_offset is not None else "completed", "message_id": message_id,
            "role": message.get("role"), "timestamp": message.get("timestamp"), "offset": offset,
            "next_offset": next_offset, "content_length": len(content), "content_chunk": chunk,
            "trust": "unverified_conversation_reference"}
