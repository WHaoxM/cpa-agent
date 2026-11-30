"""Verified report creation and owner-bound readback, independent of L3 scoring."""

import json
import uuid


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


def persist_report(mysql, sid, sources, *, canonical_json, content_sha256, source_unavailable):
    jid = sources["publication"]["job_portrait_id"]
    rows = mysql.fetch_all(
        "SELECT id, student_id, job_portrait_id, result_json FROM match_result "
        "WHERE student_id=:sid AND job_portrait_id=:jid LIMIT 1", {"sid": sid, "jid": jid})
    row = rows[0] if rows else {}
    match = _json(row.get("result_json") or {})
    tasks = mysql.fetch_all(
        "SELECT student_id, pipeline, status, result_json FROM pipeline_task WHERE task_id=:task_id LIMIT 1",
        {"task_id": match.get("source_match_task_id")}) if isinstance(match, dict) and match.get("source_match_task_id") else []
    task = tasks[0] if tasks else {}
    outcome = _json(task.get("result_json") or {})
    valid = (row.get("id") and row.get("student_id") == sid and row.get("job_portrait_id") == jid
             and isinstance(match, dict) and match.get("sources") == sources["references"]
             and task.get("student_id") == sid and task.get("pipeline") == "L3_run_match"
             and task.get("status") in {"completed", "partial"} and outcome.get("verified") is True
             and str(outcome.get("match_id")) == str(row.get("id"))
             and outcome.get("match_sha256") == content_sha256(match))
    if not valid:
        raise source_unavailable("verified_match_unavailable", "run_match",
                                        "匹配缺失、版本已变化或回读不一致，请重新匹配", sources["references"])
    rid = "report_" + uuid.uuid4().hex
    report = {"schema_version": "evidence-snapshot-v1", "report_id": rid, "student_id": sid,
              "status": "partial", "sources": {**sources["references"], "match_id": str(row["id"]),
              "match_sha256": content_sha256(match)}, "match_snapshot": match,
              "missing_sections": ["validated_scoring_policy", "evidence_based_action_plan", "verified_resource_recommendations"],
              "summary": "画像、岗位与匹配证据已固化；行动计划和资源推荐尚无来源，不填充模板建议"}
    mysql.execute(
        "INSERT INTO career_report (report_id,student_id,job_portrait_id,title,status,report_json,created_at,updated_at) "
        "VALUES (:rid,:sid,:jid,:title,'partial',:payload,NOW(),NOW())",
        {"rid": rid, "sid": sid, "jid": jid, "title": "职业规划证据报告", "payload": canonical_json(report)}, commit=True)
    saved = mysql.fetch_all(
        "SELECT report_id, student_id, status, report_json FROM career_report "
        "WHERE report_id=:rid AND student_id=:sid LIMIT 1", {"rid": rid, "sid": sid})
    if (not saved or saved[0].get("report_id") != rid or saved[0].get("student_id") != sid
            or saved[0].get("status") != "partial" or _json(saved[0].get("report_json")) != report):
        raise RuntimeError("报告写入未通过 owner/内容回读验证")
    return {"status": "partial", "verified": True, "report_id": rid, "student_id": sid,
            "job_portrait_id": jid, "resource_type": "career_report", "resource_id": rid,
            "reason": "recommendation_evidence_unavailable", "next_action": "provide_recommendation_sources",
            "sources": report["sources"], "summary": report["summary"]}
