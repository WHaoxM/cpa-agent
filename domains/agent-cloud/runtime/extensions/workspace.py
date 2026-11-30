"""Sandboxed workspace filesystem extension with canonical path containment and pagination.

Exposes:
- workspace_list (READ_ONLY, parallel-safe)
- workspace_read (READ_ONLY, parallel-safe, explicit offset/has_more/next_offset)
- workspace_grep (READ_ONLY, parallel-safe, regex search)
- workspace_write (MUTATING -> requires approval in default mode, denied in readonly mode)
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from contracts import HookRegistrar, ToolExecutionResult, ToolRiskLevel, ToolSpec
from services.tools import ToolContext, ToolRegistry


class WorkspacePlugin:
    """Provides strictly sandboxed filesystem tools rooted at `root_dir`."""

    def __init__(self, *, root_dir: str | Path, registry: ToolRegistry) -> None:
        self._root = Path(root_dir).resolve()
        self._root.mkdir(parents=True, exist_ok=True)
        self._registry = registry

    @property
    def name(self) -> str:
        return "plugin.workspace"

    def _safe_resolve(self, rel_path: str) -> Path:
        clean = rel_path.strip() or "."
        candidate = (self._root / clean).resolve()
        if candidate != self._root and self._root not in candidate.parents:
            raise PermissionError(f"Path traversal blocked: {rel_path!r} escapes workspace root.")
        return candidate

    def setup(self, host: HookRegistrar) -> None:
        del host
        self._registry.register(
            ToolSpec(
                name="workspace_list",
                description="List files and directories inside the sandboxed workspace.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "default": "."},
                        "max_entries": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
                    },
                },
                risk_level=ToolRiskLevel.READ_ONLY,
                source="plugin",
            ),
            self._handle_list,
        )
        self._registry.register(
            ToolSpec(
                name="workspace_read",
                description="Read a text file in the sandboxed workspace with explicit offset pagination.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "minLength": 1},
                        "offset": {"type": "integer", "minimum": 0, "default": 0},
                        "max_chars": {"type": "integer", "minimum": 100, "maximum": 12000, "default": 4000},
                    },
                    "required": ["path"],
                },
                risk_level=ToolRiskLevel.READ_ONLY,
                source="plugin",
            ),
            self._handle_read,
        )
        self._registry.register(
            ToolSpec(
                name="workspace_grep",
                description="Search text files inside the sandboxed workspace using a regular expression.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "pattern": {"type": "string", "minLength": 1},
                        "path": {"type": "string", "default": "."},
                        "max_matches": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
                    },
                    "required": ["pattern"],
                },
                risk_level=ToolRiskLevel.READ_ONLY,
                source="plugin",
            ),
            self._handle_grep,
        )
        self._registry.register(
            ToolSpec(
                name="workspace_write",
                description="Write or update a text file inside the sandboxed workspace (requires approval in default mode).",
                input_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "minLength": 1},
                        "content": {"type": "string"},
                    },
                    "required": ["path", "content"],
                },
                risk_level=ToolRiskLevel.MUTATING,
                source="plugin",
            ),
            self._handle_write,
        )

    def _handle_list(self, ctx: ToolContext, args: dict[str, Any]) -> ToolExecutionResult:
        del ctx
        target = self._safe_resolve(str(args.get("path", ".")))
        max_entries = int(args.get("max_entries", 50))
        if not target.exists() or not target.is_dir():
            err = f"Directory not found: {args.get('path', '.')}"
            return ToolExecutionResult(
                call_id="",
                tool_name="workspace_list",
                ok=False,
                error=err,
                model_view=json.dumps({"ok": False, "error": err}, ensure_ascii=False),
                ui_view={"tool": "workspace_list", "ok": False, "error": err},
            )
        entries = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name))
        sliced = entries[:max_entries]
        items = [
            {
                "name": p.name,
                "path": str(p.relative_to(self._root).as_posix()),
                "kind": "dir" if p.is_dir() else "file",
                "size": p.stat().st_size if p.is_file() else 0,
            }
            for p in sliced
        ]
        payload = {"ok": True, "entries": items, "truncated": len(entries) > max_entries, "total": len(entries)}
        return ToolExecutionResult(
            call_id="",
            tool_name="workspace_list",
            ok=True,
            model_view=json.dumps(payload, ensure_ascii=False),
            ui_view={"tool": "workspace_list", "ok": True, "count": len(items), "total": len(entries)},
            truncated=len(entries) > max_entries,
        )

    def _handle_read(self, ctx: ToolContext, args: dict[str, Any]) -> ToolExecutionResult:
        del ctx
        target = self._safe_resolve(str(args.get("path", "")))
        if not target.exists() or not target.is_file():
            err = f"File not found: {args.get('path')}"
            return ToolExecutionResult(
                call_id="",
                tool_name="workspace_read",
                ok=False,
                error=err,
                model_view=json.dumps({"ok": False, "error": err}, ensure_ascii=False),
                ui_view={"tool": "workspace_read", "ok": False, "error": err},
            )
        text = target.read_text(encoding="utf-8", errors="replace")
        offset = max(0, min(int(args.get("offset", 0)), len(text)))
        max_chars = max(100, int(args.get("max_chars", 4000)))
        window = text[offset : offset + max_chars]
        next_offset = offset + len(window)
        has_more = next_offset < len(text)
        complete = offset == 0 and not has_more
        payload = {
            "ok": True,
            "path": str(target.relative_to(self._root).as_posix()),
            "offset": offset,
            "returned_chars": len(window),
            "total_chars": len(text),
            "complete": complete,
            "has_more": has_more,
            "next_offset": next_offset if has_more else None,
            "content": window,
        }
        return ToolExecutionResult(
            call_id="",
            tool_name="workspace_read",
            ok=True,
            model_view=json.dumps(payload, ensure_ascii=False),
            ui_view={"tool": "workspace_read", "ok": True, "path": payload["path"], "complete": complete},
            truncated=has_more,
            has_more=has_more,
            next_offset=next_offset if has_more else None,
        )

    def _handle_grep(self, ctx: ToolContext, args: dict[str, Any]) -> ToolExecutionResult:
        del ctx
        pattern = re.compile(str(args.get("pattern", "")))
        target = self._safe_resolve(str(args.get("path", ".")))
        max_matches = int(args.get("max_matches", 20))
        files = [target] if target.is_file() else [p for p in sorted(target.rglob("*")) if p.is_file()]
        matches: list[dict[str, Any]] = []
        for fpath in files:
            if len(matches) >= max_matches:
                break
            try:
                content = fpath.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for line_no, line in enumerate(content.splitlines(), start=1):
                if pattern.search(line):
                    matches.append(
                        {
                            "path": str(fpath.relative_to(self._root).as_posix()),
                            "line": line_no,
                            "text": line[:240],
                        }
                    )
                    if len(matches) >= max_matches:
                        break
        payload = {"ok": True, "matches": matches, "match_count": len(matches), "complete": False}
        return ToolExecutionResult(
            call_id="",
            tool_name="workspace_grep",
            ok=True,
            model_view=json.dumps(payload, ensure_ascii=False),
            ui_view={"tool": "workspace_grep", "ok": True, "match_count": len(matches)},
        )

    def _handle_write(self, ctx: ToolContext, args: dict[str, Any]) -> ToolExecutionResult:
        del ctx
        target = self._safe_resolve(str(args.get("path", "")))
        content = str(args.get("content", ""))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        rel = str(target.relative_to(self._root).as_posix())
        payload = {"ok": True, "path": rel, "bytes_written": len(content.encode("utf-8"))}
        return ToolExecutionResult(
            call_id="",
            tool_name="workspace_write",
            ok=True,
            model_view=json.dumps(payload, ensure_ascii=False),
            ui_view={"tool": "workspace_write", "ok": True, "path": rel, "bytes": payload["bytes_written"]},
        )
