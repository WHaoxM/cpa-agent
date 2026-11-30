"""Student-submitted practice evidence; never marks plan steps complete."""

from typing import Any, Dict, Optional

from sqlalchemy import text


def normalize_practice_summary(*, plan_id, step_id, student_id, summary, attachment_file_id, sanitize):
    if (not plan_id or not step_id or not student_id or not isinstance(summary, str)
            or not 1 <= len(summary.strip()) <= 2000
            or (attachment_file_id is not None and not isinstance(attachment_file_id, str))):
        return None
    cleaned = sanitize(summary.strip(), max_len=2000).strip()
    if not cleaned or len(cleaned) > 2000:
        return None
    return cleaned


def persist_practice_evidence(mysql, *, plan_id, step_id, student_id, cleaned, attachment_file_id, now):
    with mysql.engine.begin() as conn:
        lock = " FOR UPDATE" if conn.dialect.name == "mysql" else ""
        row = conn.execute(text("""
            SELECT e.summary, e.attachment_file_id, s.step_id AS owned_step_id
            FROM agent_action_plan_step s
            JOIN agent_action_plan p ON p.plan_id = s.plan_id
            LEFT JOIN agent_action_plan_step_evidence e
              ON e.step_id = s.step_id AND e.plan_id = p.plan_id
            WHERE p.plan_id = :plan_id AND p.student_id = :student_id
              AND s.step_id = :step_id
        """ + lock), {"plan_id": plan_id, "student_id": student_id, "step_id": step_id}).mappings().first()
        if not row:
            return False
        if (row["summary"] == cleaned
                and row["attachment_file_id"] == attachment_file_id):
            pass
        elif row["summary"] is None:
            conn.execute(text("""
                INSERT INTO agent_action_plan_step_evidence
                (step_id, plan_id, student_id, summary, attachment_file_id, created_at, updated_at)
                VALUES (:step_id, :plan_id, :student_id, :summary, :attachment_file_id, :now, :now)
            """), {
                "step_id": step_id, "plan_id": plan_id, "student_id": student_id,
                "summary": cleaned, "attachment_file_id": attachment_file_id, "now": now,
            })
        else:
            conn.execute(text("""
                UPDATE agent_action_plan_step_evidence
                SET summary = :summary, attachment_file_id = :attachment_file_id, updated_at = :now
                WHERE step_id = :step_id AND plan_id = :plan_id AND student_id = :student_id
            """), {
                "step_id": step_id, "plan_id": plan_id, "student_id": student_id,
                "summary": cleaned, "attachment_file_id": attachment_file_id, "now": now,
            })
            conn.execute(text("""
                UPDATE agent_action_plan SET updated_at = :now
                WHERE plan_id = :plan_id AND student_id = :student_id
            """), {"now": now, "plan_id": plan_id, "student_id": student_id})
    return True


def project_step_evidence(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    attachment_file_id = row.get("attachment_file_id")
    attachment = None
    if attachment_file_id:
        attachment = {
            "file_id": str(attachment_file_id),
            "filename": None,
            "ingest_status": "unavailable",
            "read_status": "unavailable",
        }
    return {
        "summary": str(row.get("summary") or ""),
        "source": "student_submitted",
        "verified": False,
        "attachment": attachment,
        "created_at": str(row.get("created_at") or ""),
        "updated_at": str(row.get("updated_at") or ""),
    }
