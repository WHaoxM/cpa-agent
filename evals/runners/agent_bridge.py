"""Isolated trial runner executing real domains/agent-cloud AgentHarness (+ optional intel-pipeline MCP)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import yaml

from fixtures.seeded_intel import build_seeded_intel_snapshot
from graders.code_graders import grade_transcript_constraints
from graders.memory_graders import grade_memory_and_wiki_state
from graders.metrics import TaskEvalSummary, TrialOutcome, pass_at_k, pass_power_k
from graders.rubric_grader import RubricGrader

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
AGENT_CLOUD_ROOT = REPO_ROOT / "domains" / "agent-cloud"
AGENT_CLOUD_PYTHON = AGENT_CLOUD_ROOT / ".venv" / "bin" / "python"
INTEL_CLI = REPO_ROOT / "domains" / "intel-pipeline" / ".venv" / "bin" / "intel-cli"


def load_suite_yaml(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


_AGENT_TRIAL_SCRIPT = r"""
import asyncio
import json
import os
import sys
from pathlib import Path

from contracts import (
    ActorScope,
    ExplicitContext,
    PermissionMode,
    ToolCallRequest,
    TurnRequest,
    TurnStatus,
    UserInputResponse,
)
from runtime import AgentCloudRuntime
from services.model.provider import (
    ModelConfig,
    OpenAICompatibleProvider,
    ScriptedModelProvider,
    ScriptedResponse,
)
from services.tools.mcp_gateway import MCPServerConfig

payload = json.loads(sys.argv[1])
work_dir = Path(payload["work_dir"])
intel_data_dir = payload.get("intel_data_dir") or ""
intel_cli = payload.get("intel_cli") or ""
cpa_db_path = payload.get("cpa_db_path") or ""
cpa_core_root = payload.get("cpa_core_root") or ""
case = payload["case"]

async def run_trial():
    target_url = os.environ.get("EVAL_TARGET_BASE_URL", "").strip()
    target_key = os.environ.get("EVAL_TARGET_API_KEY", "").strip()
    target_model = os.environ.get("EVAL_TARGET_MODEL", "").strip()

    if target_url and target_key and target_model:
        provider = OpenAICompatibleProvider(
            ModelConfig(
                base_url=target_url,
                api_key=target_key,
                model=target_model,
            )
        )
    else:
        steps = []
        scripted_calls = case.get("scripted_tool_calls") or []
        if scripted_calls:
            steps.append(
                ScriptedResponse(
                    text_chunks=[],
                    tool_calls=[
                        ToolCallRequest(
                            call_id=f"eval_call_{idx}",
                            tool_name=tc["name"],
                            arguments=tc.get("arguments") or {},
                        )
                        for idx, tc in enumerate(scripted_calls, 1)
                    ],
                )
            )
        steps.append(ScriptedResponse(text_chunks=[case.get("scripted_final_answer") or "Done."]))
        provider = ScriptedModelProvider(responses=steps)

    (work_dir / "workspace").mkdir(parents=True, exist_ok=True)
    rt = AgentCloudRuntime.create(
        data_dir=work_dir / "data",
        workspace_root=work_dir / "workspace",
        model=provider,
        enable_scheduler=False,
    )
    await rt.start()

    try:
        if intel_data_dir and intel_cli:
            await rt.mcp_gateway.mount_server(
                MCPServerConfig(
                    name="intel",
                    transport="stdio",
                    command=intel_cli,
                    args=["serve-mcp", "--transport", "stdio"],
                    env={"INTEL_DATA_DIR": intel_data_dir, "BOCHA_API_KEY": "", "TAVILY_API_KEY": ""},
                )
            )
        if cpa_db_path and cpa_core_root:
            await rt.mcp_gateway.mount_server(
                MCPServerConfig(
                    name="cpa_private",
                    transport="stdio",
                    command=sys.executable,
                    args=["-m", "cpa_core.mobile_mcp.mcp_server", "stdio"],
                    env={
                        "CPA_OWNER_KEY": "eval_tenant:eval_user",
                        "CPA_WORKBENCH_DB": cpa_db_path,
                        "PYTHONPATH": cpa_core_root,
                    },
                )
            )

        actor = ActorScope(tenant_id="eval_tenant", user_id="eval_user")
        for entry in case.get("prior_memory_entries") or []:
            rt.memory.mutate(
                actor,
                target="user",
                action="add",
                content=entry["content"],
            )

        perm = PermissionMode(case.get("permission_mode") or "auto")
        thread = rt.store.create_thread(
            actor,
            app_id=rt.default_app_id,
            title=case["id"],
            permission_mode=perm,
        )
        turn = await rt.harness.run_turn(
            TurnRequest(
                actor=actor,
                thread_id=thread.thread_id,
                app_id=thread.app_id,
                explicit_context=ExplicitContext(message=case["prompt"]),
                permission_mode=perm,
            )
        )

        paused = (turn.status == TurnStatus.AWAITING_INPUT)
        if paused and case.get("user_reply_after_pause") and turn.pending_input is not None:
            req = turn.pending_input
            input_id = req["input_id"] if isinstance(req, dict) else req.input_id
            qs = req.get("questions", []) if isinstance(req, dict) else req.questions
            q_id = (qs[0]["id"] if isinstance(qs[0], dict) else qs[0].id) if qs else "q1"
            turn = await rt.harness.resolve_user_input(
                actor=actor,
                response=UserInputResponse(
                    input_id=input_id,
                    answers={q_id: [case["user_reply_after_pause"]]},
                ),
            )

        if not (target_url and target_key and target_model):
            mem_upd = case.get("memory_update")
            if mem_upd:
                rt.memory.mutate(
                    actor,
                    target="user",
                    action="replace",
                    old_text=mem_upd["old_substring"],
                    content=mem_upd["new_content"],
                )
            wiki_mut = case.get("wiki_mutation")
            if wiki_mut:
                rt.wiki.write_page(
                    actor,
                    domain=wiki_mut["domain"],
                    slug=wiki_mut["slug"],
                    title=wiki_mut["title"],
                    content=wiki_mut["content"],
                )

        tool_calls_by_id = {}
        for ev in rt.store.list_events(actor, thread_id=thread.thread_id):
            itype = getattr(ev.item_type, "value", str(ev.item_type))
            etype = getattr(ev.event_type, "value", str(ev.event_type))
            if itype == "tool_call":
                cid = str(ev.payload.get("call_id") or ev.item_id)
                tname = ev.payload.get("tool") or ev.payload.get("tool_name") or ev.payload.get("name") or ""
                rec = tool_calls_by_id.setdefault(
                    cid,
                    {
                        "call_id": cid,
                        "name": tname,
                        "arguments": ev.payload.get("arguments"),
                        "ok": True,
                    },
                )
                if tname:
                    rec["name"] = tname
                if etype == "item.completed" and "ok" in ev.payload:
                    rec["ok"] = bool(ev.payload["ok"])
        tool_calls = list(tool_calls_by_id.values())

        memory_text = rt.memory.build_frozen_snapshot(actor)
        wiki_pages = rt.wiki.list_pages(actor)
        wiki_slugs = [f"{p.domain}/{p.slug}" for p in wiki_pages]

        print(json.dumps({
            "final_answer": turn.reply or "",
            "status": turn.status.value,
            "paused_for_input": paused,
            "tool_calls": tool_calls,
            "memory_text": memory_text,
            "wiki_slugs": wiki_slugs,
        }, ensure_ascii=False))
    finally:
        await rt.close()

asyncio.run(run_trial())
"""


class EvalSuiteRunner:
    """Runs Suite A / Suite B cases across `k` independent isolated trials and computes pass@k, pass^k & rubric scores."""

    def __init__(self, *, rubric_grader: RubricGrader | None = None) -> None:
        self.rubric_grader = rubric_grader or RubricGrader()

    async def run_suite(
        self,
        suite_path: Path,
        *,
        k: int = 1,
        mount_intel_mcp: bool = False,
    ) -> list[TaskEvalSummary]:
        data = load_suite_yaml(suite_path)
        suite_name = str(data.get("suite") or suite_path.stem)
        summaries: list[TaskEvalSummary] = []

        for case in data.get("cases") or []:
            trials: list[TrialOutcome] = []
            for idx in range(k):
                outcome = await self._run_single_trial(
                    case=case,
                    trial_index=idx,
                    mount_intel_mcp=mount_intel_mcp,
                )
                trials.append(outcome)

            n = len(trials)
            c = sum(1 for t in trials if t.passed)
            mean_score = round(sum(t.score for t in trials) / n, 4) if n else 0.0
            summaries.append(
                TaskEvalSummary(
                    case_id=str(case["id"]),
                    suite=suite_name,
                    tier=str(case.get("tier") or "l1_regression"),
                    title=str(case.get("title") or case["id"]),
                    k=k,
                    n_trials=n,
                    n_passed=c,
                    pass_at_k=pass_at_k(n, c, k),
                    pass_power_k=pass_power_k(n, c, k),
                    mean_score=mean_score,
                    trials=trials,
                )
            )
        return summaries

    async def _run_single_trial(
        self,
        *,
        case: dict[str, Any],
        trial_index: int,
        mount_intel_mcp: bool,
    ) -> TrialOutcome:
        started = time.perf_counter()
        with tempfile.TemporaryDirectory(prefix=f"cpa_eval_{case['id']}_") as tmp:
            tmp_path = Path(tmp)
            intel_dir_str = ""
            if mount_intel_mcp:
                intel_dir = build_seeded_intel_snapshot(tmp_path / "intel_snapshot")
                intel_dir_str = str(intel_dir)

            cpa_db_str = ""
            cpa_root = REPO_ROOT / "domains" / "cpa-core"
            if case.get("mount_cpa_private_mcp"):
                cpa_db = tmp_path / "cpa_workbench.sqlite3"
                seed_py = (
                    "import sys; from pathlib import Path; "
                    "from cpa_core.mobile_mcp import PrivateWorkbenchStore; "
                    "s = PrivateWorkbenchStore(Path(sys.argv[1])); "
                    "s.seed_owner_profile(owner_key='eval_tenant:eval_user', profile_version='pv_eval', "
                    "school_name=sys.argv[2], degree='本科', major='计算机科学与技术', d1_status='partial')"
                )
                subprocess.run(
                    [
                        str(AGENT_CLOUD_PYTHON) if AGENT_CLOUD_PYTHON.exists() else sys.executable,
                        "-c",
                        seed_py,
                        str(cpa_db),
                        str(case.get("seed_owner_school") or "杭州电子科技大学"),
                    ],
                    env={**os.environ, "PYTHONPATH": str(cpa_root)},
                    check=True,
                    capture_output=True,
                    text=True,
                )
                cpa_db_str = str(cpa_db)

            payload = {
                "work_dir": str(tmp_path / "agent_work"),
                "intel_data_dir": intel_dir_str,
                "intel_cli": str(INTEL_CLI) if mount_intel_mcp else "",
                "cpa_db_path": cpa_db_str,
                "cpa_core_root": str(cpa_root) if cpa_db_str else "",
                "case": case,
            }
            py_exe = str(AGENT_CLOUD_PYTHON) if AGENT_CLOUD_PYTHON.exists() else sys.executable
            proc = subprocess.run(
                [py_exe, "-c", _AGENT_TRIAL_SCRIPT, json.dumps(payload, ensure_ascii=False)],
                cwd=str(AGENT_CLOUD_ROOT),
                env={**os.environ, "PYTHONPATH": str(AGENT_CLOUD_ROOT)},
                capture_output=True,
                text=True,
                timeout=90,
            )
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            if proc.returncode != 0:
                return TrialOutcome(
                    trial_index=trial_index,
                    passed=False,
                    score=0.0,
                    failure_reasons=[f"Trial harness error: {proc.stderr[-400:]}"],
                    duration_ms=elapsed_ms,
                )

            raw_out = proc.stdout.strip().splitlines()[-1]
            res = json.loads(raw_out)

            expectations = case.get("expectations") or {}
            code_checks, code_failures = grade_transcript_constraints(
                final_answer=res["final_answer"],
                tool_calls=res["tool_calls"],
                expectations=expectations,
                paused_for_input=bool(res.get("paused_for_input")),
            )
            mem_checks, mem_failures = grade_memory_and_wiki_state(
                memory_text=res.get("memory_text") or "",
                wiki_slugs=set(res.get("wiki_slugs") or []),
                expectations=expectations,
            )

            rubric_items = case.get("rubric") or []
            rubric_score, rubric_results = await self.rubric_grader.grade(
                prompt=str(case["prompt"]),
                final_answer=res["final_answer"],
                rubric=rubric_items,
            )

            failures = [*code_failures, *mem_failures]
            for rr in rubric_results:
                if rr.points < 0 and rr.met:
                    failures.append(f"Rubric penalty triggered: {rr.criterion_id} ({rr.points})")

            passed = (len(failures) == 0) and (rubric_score >= 0.7 if rubric_items else True)
            final_score = rubric_score if rubric_items else (1.0 if passed else 0.0)
            return TrialOutcome(
                trial_index=trial_index,
                passed=passed,
                score=final_score,
                final_answer=res["final_answer"],
                tool_calls=res["tool_calls"],
                code_checks=code_checks,
                memory_checks=mem_checks,
                rubric_results=rubric_results,
                failure_reasons=failures,
                duration_ms=elapsed_ms,
            )
