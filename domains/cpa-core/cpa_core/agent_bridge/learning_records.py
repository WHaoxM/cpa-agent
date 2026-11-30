"""Original career://me/learning-progress projection, independent of the Agent engine."""

from cpa_platform.redaction import redact_text

LEARNING_PROGRESS_URI = "career://me/learning-progress"
_SOURCE_NOTE = "仅为当前用户记录的学习进度；课程内容源需逐项核验。"


def check_page(offset: int, limit: int) -> None:
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        raise ValueError("offset 必须是非负整数")
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 3:
        raise ValueError("limit 必须为 1 至 3")


def page_coverage(total: int, offset: int, returned: int) -> dict:
    next_offset = offset + returned
    has_more = next_offset < total
    return {
        "total": total, "offset": offset, "returned": returned,
        "complete": not has_more, "has_more": has_more,
        "next_offset": next_offset if has_more else None,
    }


def learning_progress_summary(mysql, *, student_id: str) -> dict:
    if not student_id:
        raise PermissionError("缺少服务端学生身份")
    rows = mysql.fetch_all(
        "SELECT COUNT(*) AS n, MAX(updated_at) AS changed FROM learning_progress WHERE user_id=:sid",
        {"sid": student_id},
    )
    row = rows[0] if rows else {}
    count = int(row.get("n") or 0)
    return {"count": count, "version": f"{count}:{row.get('changed') or 'none'}"}


def read_learning_progress(mysql, *, student_id: str, section: str = "overview",
                           offset: int = 0, limit: int = 3) -> dict:
    if not student_id:
        raise PermissionError("缺少服务端学生身份")
    check_page(offset, limit)
    summary = learning_progress_summary(mysql, student_id=student_id)
    if not summary["count"]:
        raise LookupError("当前用户没有此类已记录资料")
    base = {"success": True, "uri": LEARNING_PROGRESS_URI, "version": summary["version"], "status": "recorded"}
    if section == "overview":
        if offset:
            raise ValueError("overview 不支持 offset")
        return {**base, "coverage": "overview_only",
                "data": {"count": summary["count"], "source_note": _SOURCE_NOTE},
                "continuation": "按 section=items 分页读取，不要把概览当作全部记录。"}
    if section != "items":
        raise ValueError("个人资料集合仅支持 overview/items")
    rows = mysql.fetch_all(
        "SELECT lp.id,lp.course_id,lp.chapter_id,lp.progress,lp.completed,lp.updated_at,"
        " c.course_id AS source_course_id,c.title AS course_title,"
        "ch.title AS chapter_title,ch.id AS source_chapter_id "
        "FROM learning_progress lp LEFT JOIN course c ON c.course_id=lp.course_id "
        "LEFT JOIN chapter ch ON ch.id=lp.chapter_id AND ch.course_id=lp.course_id "
        "WHERE lp.user_id=:sid ORDER BY lp.updated_at DESC,lp.id DESC "
        "LIMIT :limit OFFSET :offset", {"sid": student_id, "limit": limit, "offset": offset},
    )
    data = [{"record_id": r["id"], "course_id": r["course_id"], "chapter_id": r["chapter_id"],
             "course_title": redact_text(str(r.get("course_title") or ""), max_len=None),
             "chapter_title": redact_text(str(r.get("chapter_title") or ""), max_len=None),
             "progress": r.get("progress"), "completed": bool(r.get("completed")),
             "source_status": "course_and_chapter_found" if r.get("source_course_id") and r.get("source_chapter_id") else "source_missing",
             "updated_at": str(r.get("updated_at") or "")}
            for r in rows]
    coverage = page_coverage(summary["count"], offset, len(data))
    return {**base, "section": "items", "coverage": coverage, "data": data, "source_note": _SOURCE_NOTE,
            "continuation": "使用相同 URI 和 next_offset 继续读取" if coverage["has_more"] else None}
