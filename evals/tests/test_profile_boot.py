"""End-to-end 3-domain profile boot test verifying deploy/profiles/mobile-career-pa.yaml loads live."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from fixtures.seeded_intel import build_seeded_intel_snapshot

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
AGENT_CLOUD_ROOT = REPO_ROOT / "domains" / "agent-cloud"
AGENT_CLOUD_PYTHON = AGENT_CLOUD_ROOT / ".venv" / "bin" / "python"
PROFILE_YAML = REPO_ROOT / "deploy" / "profiles" / "mobile-career-pa.yaml"

_BOOT_VERIFY_SCRIPT = r"""
import asyncio
import json
import sys
from pathlib import Path

from runtime import AgentCloudRuntime
from services.model.provider import ScriptedModelProvider, ScriptedResponse

work_dir = Path(sys.argv[1])
profile_path = Path(sys.argv[2])

async def main():
    rt = AgentCloudRuntime.create(
        data_dir=work_dir / "data",
        model=ScriptedModelProvider([ScriptedResponse(text_chunks=["ok"])]),
        profile_path=profile_path,
        enable_scheduler=False,
    )
    await rt.start()
    try:
        skill_names = sorted(s["name"] for s in rt.skills.list_catalog())
        tool_names = sorted(t.name for t in rt.tools.list_specs())
        intel_tools = [n for n in tool_names if n.startswith("mcp__intel__intel_")]
        cpa_tools = [n for n in tool_names if n.startswith("mcp__cpa_private__cpa_")]
        print(json.dumps({
            "app_id": rt.default_app_id,
            "skill_names": skill_names,
            "intel_tools": intel_tools,
            "cpa_tools": cpa_tools,
            "has_inbox_ranker": rt.inbox_ranker is not None,
            "has_async_clip": rt.async_clip is not None,
        }, ensure_ascii=False))
    finally:
        await rt.close()

asyncio.run(main())
"""


def test_mobile_career_pa_profile_boots_all_three_domains_live(tmp_path: Path) -> None:
    intel_dir = build_seeded_intel_snapshot(tmp_path / "intel_data")
    cpa_db = tmp_path / "cpa_workbench.sqlite3"
    cpa_root = REPO_ROOT / "domains" / "cpa-core"
    py_exe = str(AGENT_CLOUD_PYTHON) if AGENT_CLOUD_PYTHON.exists() else sys.executable

    subprocess.run(
        [
            py_exe,
            "-c",
            (
                "import sys; from pathlib import Path; "
                "from cpa_core.mobile_mcp import PrivateWorkbenchStore; "
                "PrivateWorkbenchStore(Path(sys.argv[1])).seed_owner_profile("
                "owner_key='t1:boot_user', school_name='杭州电子科技大学', degree='本科')"
            ),
            str(cpa_db),
        ],
        env={**os.environ, "PYTHONPATH": str(cpa_root)},
        check=True,
        capture_output=True,
        text=True,
    )

    env = {
        **os.environ,
        "PYTHONPATH": str(AGENT_CLOUD_ROOT),
        "INTEL_DATA_DIR": str(intel_dir),
        "CPA_OWNER_KEY": "t1:boot_user",
        "CPA_WORKBENCH_DB": str(cpa_db),
        "BOCHA_API_KEY": "",
        "TAVILY_API_KEY": "",
    }
    proc = subprocess.run(
        [py_exe, "-c", _BOOT_VERIFY_SCRIPT, str(tmp_path / "agent_work"), str(PROFILE_YAML)],
        cwd=str(REPO_ROOT),
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=90,
    )
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out["app_id"] == "mobile_career_pa"
    assert len(out["skill_names"]) == 6
    assert len(out["intel_tools"]) == 5
    assert len(out["cpa_tools"]) == 6
    assert out["has_inbox_ranker"] is True
    assert out["has_async_clip"] is True
