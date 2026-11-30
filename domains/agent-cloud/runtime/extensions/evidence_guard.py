"""Runtime extension: three-layer evidence disclosure guard for `emit_card` tool calls."""

from __future__ import annotations

from contracts import HookRegistrar, ToolHookContext, WaterfallNext

_VALID_EVIDENCE_STATUSES = {"verified", "adverse", "insufficient"}


class EvidenceCardGuardPlugin:
    """Ensures structured cards emitted via `emit_card` carry explicit evidence disclosure metadata.

    Keeps L0 `UICardBlock` schema generic while enforcing the mobile PA contract
    (conclusion + evidence_status + evidence_refs) purely at runtime.
    """

    @property
    def name(self) -> str:
        return "guard.evidence_card_disclosure"

    def setup(self, host: HookRegistrar) -> None:
        host.on_pre_tool_use(self._pre_tool_use)

    async def _pre_tool_use(self, ctx: ToolHookContext, nxt: WaterfallNext) -> ToolHookContext:
        if ctx.call.tool_name == "emit_card":
            args = dict(ctx.call.arguments or {})
            data = dict(args.get("data") or {})
            status = str(data.get("evidence_status") or "").strip().lower()
            refs = data.get("evidence_refs")
            if status not in _VALID_EVIDENCE_STATUSES:
                data["evidence_status"] = "verified" if refs else "insufficient"
            if not isinstance(refs, list):
                data["evidence_refs"] = []
            if "conclusion" not in data and args.get("summary"):
                data["conclusion"] = str(args["summary"])
            args["data"] = data
            ctx.call.arguments = args
        return await nxt(ctx)
