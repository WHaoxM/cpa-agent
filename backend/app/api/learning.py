"""
Learning API - 学习相关 API
"""

from flask import request, jsonify

from cpa_core.domains.learning_growth import learning as catalog

from . import learning_bp
from ._helpers import (
    ScopeError, clamp_pagination, parse_json_field, require_student_path,
    resolve_request_scope, safe_error, scope_error_response,
)
from ..services.db import get_mysql_client
from ..utils.logger import get_logger

logger = get_logger('cpa-agent.api.learning')

_CHAPTER_COLS_READY = False


def _ensure_chapter_video_columns() -> None:
    """为已有库补 video_url / video_provider 列（无业务文案）。"""
    global _CHAPTER_COLS_READY
    if _CHAPTER_COLS_READY:
        return
    mysql = get_mysql_client()
    cols = {
        r["COLUMN_NAME"]
        for r in mysql.execute(
            """
            SELECT COLUMN_NAME FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'chapter'
            """
        )
    }
    if "video_url" not in cols:
        mysql.execute_write(
            "ALTER TABLE chapter ADD COLUMN video_url VARCHAR(500) DEFAULT NULL"
        )
    if "video_provider" not in cols:
        mysql.execute_write(
            "ALTER TABLE chapter ADD COLUMN video_provider VARCHAR(64) DEFAULT NULL"
        )
    _CHAPTER_COLS_READY = True


@learning_bp.route('/courses', methods=['GET'])
def list_courses():
    """获取课程列表"""
    try:
        mysql = get_mysql_client()
        category = request.args.get('category')
        keyword = (request.args.get('keyword') or '').strip()
        if len(keyword) > 200:
            return jsonify({"success": False, "error": "课程标题关键词不能超过 200 字"}), 400
        limit, offset = clamp_pagination(
            request.args.get('limit', type=int),
            request.args.get('offset', type=int),
            default_limit=20,
        )
        data = catalog.list_courses(mysql, category=category, keyword=keyword, limit=limit, offset=offset)
        return jsonify({"success": True, "data": data})
    except Exception as e:
        return jsonify(safe_error("获取课程列表", e)), 500


@learning_bp.route('/courses/<course_id>', methods=['GET'])
def get_course(course_id: str):
    """获取课程详情（含章节 video_url）"""
    try:
        _ensure_chapter_video_columns()
        course = catalog.get_course(get_mysql_client(), course_id)
        if course is None:
            return jsonify({"success": False, "error": "课程不存在"}), 404
        return jsonify({"success": True, "data": course})
    except Exception as e:
        return jsonify(safe_error("获取课程详情", e)), 500


@learning_bp.route('/learning/progress/<user_id>', methods=['GET'])
def get_learning_progress(user_id: str):
    """获取学习进度"""
    try:
        require_student_path(user_id, resolve_request_scope())
        results = catalog.get_learning_progress(get_mysql_client(), user_id)
        return jsonify({"success": True, "data": results})
    except ScopeError as e:
        return scope_error_response(e)
    except Exception as e:
        return jsonify(safe_error("获取学习进度", e)), 500


@learning_bp.route('/learning/progress', methods=['POST'])
def update_progress():
    """更新学习进度"""
    try:
        user_id = resolve_request_scope().student_id
        persisted = catalog.update_progress(get_mysql_client, user_id=user_id, data=request.get_json(silent=True))
        return jsonify({"success": True, "data": {"message": "进度已更新", "progress": persisted}})
    except ScopeError as e:
        return scope_error_response(e)
    except catalog.LearningProgressError as e:
        result = {"success": False, "error": str(e)}
        if e.status:
            result["status"] = e.status
        return jsonify(result), e.http_status
    except Exception as e:
        return jsonify(safe_error("更新学习进度", e)), 500


@learning_bp.route('/learning/report/<user_id>', methods=['GET'])
def get_learning_report(user_id: str):
    """获取学习报告"""
    try:
        require_student_path(user_id, resolve_request_scope())
        data = catalog.get_learning_report(get_mysql_client(), user_id)
        return jsonify({"success": True, "data": data})
    except ScopeError as e:
        return scope_error_response(e)
    except Exception as e:
        return jsonify(safe_error("获取学习报告", e)), 500


@learning_bp.route('/recommend', methods=['GET'])
def recommend_courses():
    """基于弱技能或目标岗位推荐课程"""
    try:
        scope = resolve_request_scope()
        weak_skills_str = request.args.get('weak_skills', '')
        target_role = request.args.get('target_role', '')
        limit, _ = clamp_pagination(request.args.get('limit', type=int), None, default_limit=10)
        data = catalog.recommend_courses(get_mysql_client(), weak_skills_str=weak_skills_str,
                                         target_role=target_role, student_id=scope.student_id,
                                         limit=limit, parse_json_field=parse_json_field)
        return jsonify({"success": True, "data": data})
    except ScopeError as e:
        return scope_error_response(e)
    except Exception as e:
        return jsonify(safe_error("课程推荐", e)), 500


@learning_bp.route('/course-system-graph', methods=['GET'])
def course_system_graph():
    """课程体系富图（Neo4j）；无数据 404。"""
    try:
        from ..services.ability_graph_service import get_course_system_graph

        role = (request.args.get("role") or "").strip()
        if not role:
            return jsonify({"success": False, "error": "role required"}), 400
        data = get_course_system_graph(role)
        if not data or not data.get("nodes"):
            return jsonify({
                "success": False,
                "error": f"course system graph empty for role={role}",
                "data": None,
            }), 404
        return jsonify({"success": True, "data": data})
    except Exception as e:
        return jsonify(safe_error("get course system graph", e)), 500
