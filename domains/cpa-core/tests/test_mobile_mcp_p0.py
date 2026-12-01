"""P0 verification tests for domains/cpa-core/ mobile private MCP & declarative Skills.

Verifies:
1. All 6 school-context-skill.md fixtures + scoring_effect='none' + zero D1 mutation.
2. Strict server-bound owner_key isolation (owner B cannot read owner A; anonymous refused).
3. Live stdio MCP server exposing all 3 P0 read-only tools.
4. Live cross-domain mount of cpa-core private MCP + skills/ into domains/agent-cloud/.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
CPA_CORE_ROOT = REPO_ROOT / "domains" / "cpa-core"
AGENT_CLOUD_ROOT = REPO_ROOT / "domains" / "agent-cloud"

if str(CPA_CORE_ROOT) not in sys.path:
    sys.path.insert(0, str(CPA_CORE_ROOT))

from cpa_core.mobile_mcp import (  # noqa: E402
    PrivateWorkbenchStore,
    SchoolContextInterpreter,
    build_cpa_private_mcp_server,
)


def test_school_context_all_six_spec_fixtures_and_zero_d1_effect() -> None:
    interp = SchoolContextInterpreter()

    # 1. Ordinary undergraduate (confirmed non-985/211/DFC)
    r1 = interp.interpret(
        profile_version="v1",
        school_name="杭州电子科技大学",
        degree="本科",
        major="计算机科学与技术",
    )
    assert r1["status"] == "interpretable"
    assert r1["scoring_effect"] == "none"
    facts1 = {f["label"]: f["state"] for f in r1["institution_facts"]}
    assert facts1 == {"985": "no", "211": "no", "双一流": "no"}
    assert "985/211" in r1["common_context"]["text"]

    # 2. 211 + Double-First-Class (verified alias)
    r2 = interp.interpret(profile_version="v1", school_name="苏大", degree="本科")
    assert r2["school_identity"]["match_basis"] == "verified_alias"
    facts2 = {f["label"]: f["state"] for f in r2["institution_facts"]}
    assert facts2 == {"985": "no", "211": "yes", "双一流": "yes"}

    # 3. Ambiguous school name -> unknown, never guesses a 985
    r3 = interp.interpret(profile_version="v1", school_name="理工学院", degree="本科")
    assert r3["status"] == "ambiguous_school_name"
    assert all(f["state"] == "unknown" for f in r3["institution_facts"])
    assert r3["unresolved"]

    # 4. Unlisted school in partial snapshot -> MUST be unknown, NEVER 'no'
    r4 = interp.interpret(profile_version="v1", school_name="某地方示范学院", degree="本科")
    assert r4["status"] == "unlisted_in_snapshot"
    assert all(f["state"] == "unknown" for f in r4["institution_facts"])

    # 5. Coexistence: user wrote "双非", snapshot shows 双一流
    r5 = interp.interpret(
        profile_version="v1",
        school_name="南京邮电大学",
        degree="本科",
        self_described_tags=["双非"],
    )
    facts5 = {f["label"]: f["state"] for f in r5["institution_facts"]}
    assert facts5 == {"985": "no", "211": "no", "双一流": "yes"}
    assert any("双非" in u and "双一流" in u for u in r5["unresolved"])

    # 6. Verified job condition kept separate from general context
    r6 = interp.interpret(
        profile_version="v1",
        school_name="浙江大学",
        degree="硕士",
        job_requirement_text="要求计算机相关专业本科及以上学历",
    )
    assert r6["job_condition"]["status"] == "verified"
    assert "本科及以上" in r6["job_condition"]["text"]
    assert r6["scoring_effect"] == "none"


def test_owner_isolation_and_refuse_anonymous_startup(tmp_path: Path) -> None:
    store = PrivateWorkbenchStore(tmp_path / "wb.sqlite3")
    store.seed_owner_profile(
        owner_key="t1:student_a",
        profile_version="pv_10",
        school_name="苏州大学",
        degree="本科",
        major="软件工程",
        d1_status="partial",
    )
    store.seed_personal_graph_entity(
        owner_key="t1:student_a",
        entity_id="pe_1",
        entity_type="SkillMention",
        name="Python",
        aligned_skill_id="skill_python",
    )

    # Owner A reads own data; Owner B cannot see Owner A
    wb_a = store.get_workbench_profile("t1:student_a")
    wb_b = store.get_workbench_profile("t1:student_b")
    assert wb_a["found"] is True
    assert wb_a["profile"]["d1_status"] == "partial"
    assert wb_b["found"] is False
    assert store.query_personal_graph("t1:student_b")["entity_count"] == 0

    # Refuses anonymous server startup
    with pytest.raises(ValueError, match="CPA_OWNER_KEY"):
        build_cpa_private_mcp_server(owner_key="", store=store)


@pytest.mark.asyncio
async def test_p0_private_mcp_stdio_and_agent_cloud_skill_discovery(tmp_path: Path) -> None:
    db_path = tmp_path / "wb_mcp.sqlite3"
    store = PrivateWorkbenchStore(db_path)
    store.seed_owner_profile(
        owner_key="t1:student_a",
        profile_version="pv_20",
        school_name="杭州电子科技大学",
        degree="本科",
        major="计算机科学与技术",
        target_direction="AI 大模型应用开发",
        confirmed_skills=["Python", "FastAPI"],
        d1_status="partial",
    )
    store.seed_personal_graph_entity(
        owner_key="t1:student_a",
        entity_id="pe_py",
        entity_type="SkillMention",
        name="Python",
        aligned_skill_id="skill_python",
    )

    env = {
        **os.environ,
        "CPA_OWNER_KEY": "t1:student_a",
        "CPA_WORKBENCH_DB": str(db_path),
        "PYTHONPATH": str(CPA_CORE_ROOT),
    }
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "cpa_core.mobile_mcp.mcp_server", "stdio"],
        cwd=str(CPA_CORE_ROOT),
        env=env,
    )
    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            tools = await session.list_tools()
            names = {t.name for t in tools.tools}
            assert names == {
                "cpa_get_workbench_profile",
                "cpa_interpret_school_context",
                "cpa_query_personal_graph",
                "cpa_diagnose_resume",
                "cpa_record_learning_and_mock",
                "cpa_log_and_diagnose_funnel",
            }

            wb_res = await session.call_tool("cpa_get_workbench_profile", {})
            wb_data = json.loads(wb_res.content[0].text)
            assert wb_data["found"] is True
            assert wb_data["profile"]["school_name"] == "杭州电子科技大学"

            sc_res = await session.call_tool("cpa_interpret_school_context", {})
            sc_data = json.loads(sc_res.content[0].text)
            assert sc_data["status"] == "interpretable"
            assert sc_data["scoring_effect"] == "none"

            pg_res = await session.call_tool("cpa_query_personal_graph", {"target_role_id": "role_ai_engineer"})
            pg_data = json.loads(pg_res.content[0].text)
            assert pg_data["subgraph"] == "personal_private_4"
            assert pg_data["aligned_skill_ids"] == ["skill_python"]

            # P1: Resume-vs-JD fact-boundary diff (Python/FastAPI verified; Kubernetes/Flink flagged do_not_fabricate)
            diag_res = await session.call_tool(
                "cpa_diagnose_resume",
                {
                    "target_role": "AI 后端工程师",
                    "target_jd_text": "要求熟练掌握 Python, FastAPI, Kubernetes, Flink 实时计算",
                },
            )
            diag_data = json.loads(diag_res.content[0].text)
            assert diag_data["fact_boundary_guard"] == "strict_no_fabrication"
            assert set(diag_data["matched_verified_skills"]) == {"Python", "FastAPI"}
            assert set(diag_data["do_not_fabricate"]) == {"Kubernetes", "Flink"}

            # P1: Record mock interview weaknesses (owner-bound)
            mock_res = await session.call_tool(
                "cpa_record_learning_and_mock",
                {
                    "record_type": "mock_interview",
                    "topic": "FastAPI 异步并发与超时控制",
                    "summary": "L2 架构权衡回答清晰，L3 连接池排障细节不足",
                    "weaknesses": "连接池耗尽定位;背压限流策略",
                    "next_actions": "补齐压测复盘文档",
                },
            )
            mock_data = json.loads(mock_res.content[0].text)
            assert mock_data["owner_bound"] is True
            assert len(mock_data["weaknesses"]) == 2

            # P2: Funnel log & diagnosis (<5 samples MUST return insufficient)
            fnl_res = await session.call_tool(
                "cpa_log_and_diagnose_funnel",
                {
                    "action": "log",
                    "company": "某大厂",
                    "role_family": "后端开发工程师",
                    "region": "北京",
                    "stage_reached": "no_reply",
                    "hard_gate_flags": "school_tier_filter",
                },
            )
            fnl_data = json.loads(fnl_res.content[0].text)
            assert fnl_data["diagnosis"]["diagnosis_code"] == "insufficient_samples"
            assert fnl_data["diagnosis"]["evidence_status"] == "insufficient"

    # Confirm D1 status remained untouched ('partial') and owner B cannot read owner A's records
    after = store.get_workbench_profile("t1:student_a")
    assert after["profile"]["d1_status"] == "partial"
    assert len(store.list_learning_or_mock("t1:student_a")) == 1
    assert len(store.list_learning_or_mock("t1:student_b")) == 0
    assert len(store.list_application_funnel("t1:student_a")) == 1
    assert len(store.list_application_funnel("t1:student_b")) == 0

    # Verify agent-cloud's SkillRegistry discovers all 6 P0+P1+P2 declarative skills cleanly
    if str(AGENT_CLOUD_ROOT) not in sys.path:
        sys.path.insert(0, str(AGENT_CLOUD_ROOT))
    from services.skills.registry import SkillRegistry  # noqa: E402

    reg = SkillRegistry(skill_dirs=[CPA_CORE_ROOT / "skills"])
    catalog_names = {s["name"] for s in reg.list_catalog()}
    assert catalog_names == {
        "onboarding-career-stage",
        "school-context-interpreter",
        "resume-jd-tailor",
        "targeted-mock-interviewer",
        "mentor-handoff-brief",
        "funnel-triage-and-pivot",
    }


def test_funnel_attribution_decision_tree() -> None:
    from cpa_core.mobile_mcp import diagnose_application_funnel

    # <5 samples -> insufficient
    d_small = diagnose_application_funnel([{"stage_reached": "no_reply"}] * 3)
    assert d_small["diagnosis_code"] == "insufficient_samples"
    assert d_small["evidence_status"] == "insufficient"

    # Low screen pass + hard gate flags -> adverse + pivot
    d_adverse = diagnose_application_funnel(
        [{"stage_reached": "screen_rejected", "hard_gate_flags": ["degree_master_only"]}] * 5
    )
    assert d_adverse["diagnosis_code"] == "hard_gate_adverse"
    assert d_adverse["evidence_status"] == "adverse"
    assert "intel_skill_graph" in d_adverse["recommended_tools"]

    # Low screen pass, no hard gates -> 2-week recoverable resume rewrite
    d_recov = diagnose_application_funnel([{"stage_reached": "no_reply", "hard_gate_flags": []}] * 6)
    assert d_recov["diagnosis_code"] == "resume_recoverable_2w"
    assert d_recov["evidence_status"] == "verified"

    # Good screen pass, low interview conversion -> interview_gap
    d_int = diagnose_application_funnel(
        [{"stage_reached": "interview_1"}] * 4 + [{"stage_reached": "no_reply"}] * 2
    )
    assert d_int["diagnosis_code"] == "interview_gap"
    assert d_int["evidence_status"] == "verified"
