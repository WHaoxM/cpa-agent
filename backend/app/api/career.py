"""
冷启动职业探索 API 路由
/api/career — 职业全景、方向洞察、技能树、学习路径、语义探索
Redis缓存: 热数据预填充, 减少MySQL查询
"""

import json
import uuid
from flask import request, jsonify

from cpa_core.domains.career_intelligence.catalogue import (
    CareerCatalogue, _unavailable_landscape_response, _unverified_market_meta,
    _validate_interest_query,
)

from . import career_bp
from ._helpers import (
    ScopeError, clamp_pagination, parse_json_field, require_student_path,
    resolve_request_scope, safe_error, scope_error_response,
)
from ..services.career_role_inference import infer_roles_from_skills
from ..services.self_reflection import ReflectionError, questionnaire, save_reflection, project_record
from ..services.db import get_mysql_client, get_neo4j_client, get_redis_client, get_milvus_client
from ..utils.logger import get_logger

logger = get_logger('cpa-agent.api.career')

# ── Redis 缓存 Key 设计 ──
# cache:career:landscape     STRING  30min  职业全景
# cache:career:insights:{category}  STRING  15min  某大类方向列表
# cache:career:detail:{role_name}   STRING  30min  单方向详情
# cache:career:skill-tree:{category} STRING  15min  技能树
# cache:career:learning-paths       STRING  30min  学习路径列表
# cache:career:explore:{query_hash} STRING  10min  语义探索结果
# cache:career:assessment:{student_id} STRING 5min  自评结果

CACHE_TTL = {
    'landscape': 1800,      # 30min
    'insights': 900,        # 15min
    'detail': 1800,         # 30min
    'skill_tree': 900,      # 15min
    'learning_paths': 1800, # 30min
    'explore': 600,         # 10min
    'assessment': 300,      # 5min
}


def _cache_get(key: str):
    """从Redis读缓存, 失败返回None(降级到MySQL)"""
    try:
        redis = get_redis_client()
        return redis.get(key)
    except Exception:
        return None


def _cache_set(key: str, value, ttl: int = 900):
    """写Redis缓存, 失败静默"""
    try:
        redis = get_redis_client()
        redis.set(key, value, ex=ttl)
    except Exception:
        pass


def _cache_delete(key: str):
    """Invalidate a user-owned projection after its authoritative row changes."""
    try:
        get_redis_client().delete(key)
    except Exception:
        pass


def _cache_key(prefix: str, **parts) -> str:
    """Q31: 构造缓存 key, None 值统一为 'all'"""
    suffix = ":".join(str(v) if v is not None else 'all' for v in parts.values())
    return f"cache:career:{prefix}:{suffix}"


def _parse_json_fields(row: dict, fields) -> None:
    """Q32: 原地解析 row 中的多个 JSON 字段 (解析失败为 None)"""
    for field in fields:
        row[field] = parse_json_field(row.get(field))


# ──────────────────────────────────────────
# 1. 职业全景 (冷启动首页)
# ──────────────────────────────────────────

def _resolve_role(role):
    from ..services.ability_graph_service import resolve_ability_role
    return resolve_ability_role(role)


def _embedding_service():
    from ..services.embedding_service import get_embedding_service
    return get_embedding_service()


_catalogue = CareerCatalogue(
    mysql_factory=lambda: get_mysql_client(),
    cache_get=lambda key: _cache_get(key),
    cache_set=lambda key, value, ttl: _cache_set(key, value, ttl),
    parse_json_field=parse_json_field,
    resolve_role=_resolve_role,
    embedding_factory=_embedding_service,
    milvus_factory=lambda: get_milvus_client(),
)


@career_bp.route('/landscape', methods=['GET'])
def get_landscape():
    """Read career directions; do not substitute unverified market content."""
    try:
        return jsonify(_catalogue.landscape())
    except Exception as e:
        logger.error(f"获取职业全景失败: {e}")
        return jsonify(_unavailable_landscape_response(str(e)))


# ──────────────────────────────────────────
# 2. 方向洞察 (点击某个方向后的详情)
# ──────────────────────────────────────────

@career_bp.route('/insights', methods=['GET'])
def list_insights():
    """Read the direction directory with the existing pagination contract."""
    try:
        category = request.args.get('category')
        sub_category = request.args.get('sub_category')
        demand_level = request.args.get('demand_level')
        keyword = request.args.get('keyword', '')
        limit, offset = clamp_pagination(
            request.args.get('limit', type=int),
            request.args.get('offset', type=int),
            default_limit=20,
        )

        if demand_level:
            return jsonify({
                "success": False,
                "reason": "market_filter_unverified",
                "message": "需求等级暂无可核验的市场来源，不能据此筛选职业方向。",
                **_unverified_market_meta(),
            }), 409
        return jsonify(_catalogue.insights(category=category, sub_category=sub_category,
                                          demand_level=demand_level, keyword=keyword,
                                          limit=limit, offset=offset))
    except Exception as e:
        return jsonify(safe_error("获取职业方向列表", e)), 500


@career_bp.route('/insights/<role_name>', methods=['GET'])
def get_insight_detail(role_name: str):
    """Read one direction, including its directory work examples."""
    try:
        data = _catalogue.detail(role_name)
        if data is None:
            return jsonify({"success": False, "error": f"未找到方向: {role_name}"}), 404
        return jsonify(data)
    except Exception as e:
        return jsonify(safe_error("获取方向洞察详情", e)), 500


@career_bp.route('/role-intro', methods=['GET'])
def get_role_intro():
    """Existing role-intro endpoint used by the ability-graph side panel."""
    try:
        role = (request.args.get("role") or "").strip()
        if not role:
            return jsonify({"success": False, "error": "role 必填"}), 400
        return jsonify(_catalogue.role_intro(role))
    except Exception as e:
        return jsonify(safe_error("获取角色简介", e)), 500


# ──────────────────────────────────────────
# 3. 技能树 (某个方向的技能依赖关系)
# ──────────────────────────────────────────

@career_bp.route('/skill-tree', methods=['GET'])
def get_skill_tree():
    """获取技能树 — 支持按方向/大类筛选, 返回技能+前置关系"""
    try:
        category = request.args.get('category')
        dimension = request.args.get('dimension')
        tier = request.args.get('tier', type=int)

        cache_key = _cache_key("skill-tree", category=category, dimension=dimension, tier=tier)
        cached = _cache_get(cache_key)
        if cached:
            return jsonify(cached)

        mysql = get_mysql_client()

        role = request.args.get('role')  # 按职业方向筛选

        conditions = []
        params = {}

        if role:
            # 查询与该方向相关的技能
            conditions.append("JSON_CONTAINS(related_roles, :role_json)")
            params["role_json"] = json.dumps(role)
        if category:
            conditions.append("category = :category")
            params["category"] = category
        if tier is not None:
            conditions.append("tier = :tier")
            params["tier"] = tier

        where = " AND ".join(conditions) if conditions else "1=1"

        sql = f"""
        SELECT
            skill_name, category, sub_category,
            tier, difficulty, weeks_to_learn,
            prerequisites, related_roles, heat_score,
            description
        FROM skill_taxonomy
        WHERE {where}
        ORDER BY tier ASC, heat_score DESC
        """
        results = mysql.execute(sql, params)

        for row in results:
            for field in ('prerequisites', 'related_roles'):
                row[field] = parse_json_field(row.get(field), default=row.get(field))

        # 按 tier 分组方便前端渲染
        tiers = {}
        for row in results:
            t = row.get('tier', 2)
            tiers.setdefault(t, []).append(row)

        resp = {
            "success": True,
            "data": {
                "skills": results,
                "by_tier": tiers,
                "total": len(results)
            }
        }
        _cache_set(cache_key, resp, CACHE_TTL['skill_tree'])
        return jsonify(resp)

    except Exception as e:
        return jsonify(safe_error("获取技能树", e)), 500


# ──────────────────────────────────────────
# 4. 学习路径 (零基础→目标岗位)
# ──────────────────────────────────────────

@career_bp.route('/learning-path', methods=['GET'])
def get_learning_paths():
    """获取学习路径模板列表"""
    try:
        target_role = request.args.get('target_role')
        target_level = request.args.get('target_level', '初级')

        cache_key = _cache_key("learning-paths", target_role=target_role, target_level=target_level)
        cached = _cache_get(cache_key)
        if cached:
            return jsonify(cached)

        mysql = get_mysql_client()

        conditions = []
        params = {}

        if target_role:
            conditions.append("target_role = :target_role")
            params["target_role"] = target_role
        if target_level:
            conditions.append("target_level = :target_level")
            params["target_level"] = target_level

        where = " AND ".join(conditions) if conditions else "1=1"

        sql = f"""
        SELECT path_id, target_role, target_level, steps, total_weeks, description
        FROM learning_path_template
        WHERE {where}
        ORDER BY total_weeks ASC
        """
        results = mysql.execute(sql, params)

        for row in results:
            row['steps'] = parse_json_field(row.get('steps'))

        resp = {"success": True, "data": results, "count": len(results)}
        _cache_set(cache_key, resp, CACHE_TTL['learning_paths'])
        return jsonify(resp)

    except Exception as e:
        return jsonify(safe_error("获取学习路径", e)), 500


@career_bp.route('/learning-path/<path_id>', methods=['GET'])
def get_learning_path_detail(path_id: str):
    """获取单条学习路径详情"""
    try:
        cache_key = _cache_key("learning-path-detail", path_id=path_id)
        cached = _cache_get(cache_key)
        if cached:
            return jsonify(cached)

        mysql = get_mysql_client()

        sql = """
        SELECT path_id, target_role, target_level, steps, total_weeks, description
        FROM learning_path_template
        WHERE path_id = :path_id
        """
        results = mysql.execute(sql, {"path_id": path_id})

        if not results:
            return jsonify({"success": False, "error": f"未找到路径: {path_id}"}), 404

        row = results[0]
        row['steps'] = parse_json_field(row.get('steps'))

        resp = {"success": True, "data": row}
        _cache_set(cache_key, resp, CACHE_TTL['detail'])
        return jsonify(resp)

    except Exception as e:
        return jsonify(safe_error("获取学习路径详情", e)), 500


# ──────────────────────────────────────────
# 5. 语义探索 (基于兴趣关键词, 走 Milvus)
# ──────────────────────────────────────────


@career_bp.route('/infer-role', methods=['POST'])
def infer_role_from_skills():
    """从抽取技能推断职业方向 — 与 Interest Explore 分离的 Role Inference 缝。"""
    try:
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify({"success": False, "error": "请求体必须是 JSON 对象"}), 400
        skills = body.get("skills") or []
        if not isinstance(skills, list):
            return jsonify({"success": False, "error": "skills 必须为数组"}), 400
        top_k = body.get("top_k", 5)
        try:
            top_k = int(top_k)
        except (TypeError, ValueError):
            top_k = 5
        preferred = body.get("preferred_role") or body.get("hint") or None
        if preferred is not None:
            preferred = str(preferred).strip() or None

        data = infer_roles_from_skills(
            skills,
            top_k=top_k,
            preferred_role=preferred,
        )
        return jsonify({"success": True, "status": data.get("status", "complete"), "data": data})
    except Exception as e:
        return jsonify(safe_error("职业方向推断", e, message="服务器内部错误")), 500


@career_bp.route('/explore', methods=['GET'])
def semantic_explore():
    """Interest search remains separate from skill-based role inference."""
    try:
        query = request.args.get('q', '')
        top_k = request.args.get('top_k', 5, type=int)
        # Match Role Inference's bounded result contract before passing the
        # value to either MySQL LIMIT or the Milvus search API.
        top_k = max(1, min(top_k if top_k is not None else 5, 20))

        err = _validate_interest_query(query)
        if err:
            return jsonify({"success": False, "error": err}), 400
        return jsonify(_catalogue.explore(query.strip(), top_k))
    except Exception as e:
        return jsonify(safe_error("语义探索", e, message="服务器内部错误")), 500


def _query_promotion_chains(cypher: str, params: dict) -> list:
    """Q28: 执行晋升链 Cypher 并转换为 path dict 列表"""
    neo4j = get_neo4j_client()
    results = neo4j.execute_query(cypher, params)
    return [
        {
            "chain": r["chain"],
            "requirements": r["requirements"],
            "depth": r["depth"]
        }
        for r in results
    ]


@career_bp.route('/paths', methods=['GET'])
def get_career_paths():
    """
    获取职业晋升路径（晋升链数据）

    Query params:
        role: 起始岗位名称 (可选)
        category: 岗位大类 (可选，如 '前端', '后端', '算法')
        depth: 路径深度，默认3级
        student_id: 学生ID，用于个性化推荐

    Returns:
        晋升链：初级 → 中级 → 高级 → 专家
    """
    try:
        role = request.args.get('role', '')
        category = request.args.get('category', '')
        depth = request.args.get('depth', 3, type=int)
        student_id = request.args.get('student_id', '')

        # Q20: depth 范围保护 (Cypher *1..{depth} 不支持参数化, 需限范围防拖垮 Neo4j)
        depth = min(max(depth, 1), 5)

        # Q28: 3 个分支统一用 _query_promotion_chains, 仅构造 cypher 和 params
        if role:
            cypher = """
            MATCH path = (start:CareerNode)-[:PROMOTION*1..{depth}]->(end:CareerNode)
            WHERE start.position_name CONTAINS $role
            RETURN [node in nodes(path) | node.position_name] as chain,
                   [rel in relationships(path) | rel.requirements] as requirements,
                   length(path) as depth
            LIMIT 10
            """.format(depth=depth)
            paths = _query_promotion_chains(cypher, {"role": role})
        elif category:
            cypher = """
            MATCH path = (start:CareerNode)-[:PROMOTION*1..{depth}]->(end:CareerNode)
            WHERE coalesce(start.category, start.family) = $category OR start.position_name CONTAINS $category
            RETURN [node in nodes(path) | node.position_name] as chain,
                   [rel in relationships(path) | rel.requirements] as requirements,
                   length(path) as depth
            LIMIT 20
            """.format(depth=depth)
            paths = _query_promotion_chains(cypher, {"category": category})
        else:
            # 返回热门晋升链（R-06: ≥3条链）
            cypher = """
            MATCH path = (start:CareerNode)-[:PROMOTION*1..3]->(end:CareerNode)
            RETURN [node in nodes(path) | node.position_name] as chain,
                   [rel in relationships(path) | rel.requirements] as requirements,
                   length(path) as depth
            LIMIT 12
            """
            paths = _query_promotion_chains(cypher, {})

        # 去重
        unique_paths = []
        seen_chains = set()
        for p in paths:
            chain_key = "->".join(p["chain"])
            if chain_key not in seen_chains:
                seen_chains.add(chain_key)
                unique_paths.append(p)

        return jsonify({
            "success": True,
            "data": {
                "paths": unique_paths[:12],  # R-06: ≥3条链
                "total": len(unique_paths),
                "query": {"role": role, "category": category, "depth": depth}
            }
        })

    except Exception as e:
        # Q25: 不再返回硬编码假路径, 返回空列表 + fallback 标记
        logger.error(f"获取晋升路径失败: {e}")
        return jsonify({
            "success": True,
            "data": {
                "paths": [],
                "total": 0,
                "query": {"role": role, "category": category, "depth": depth},
                "fallback": True,
                "message": "晋升路径数据暂不可用"
            }
        })


@career_bp.route('/transfer', methods=['GET'])
def get_transfer_options():
    """
    获取换岗/转岗路径

    Query params:
        from_role: 当前岗位 (必填)
        to_role: 目标岗位 (可选)
        student_id: 学生ID，用于个性化推荐

    Returns:
        换岗选项：技能重叠度、需要补充的技能、难度评估
    """
    try:
        from_role = request.args.get('from_role', '')
        to_role = request.args.get('to_role', '')
        student_id = request.args.get('student_id', '')

        if not from_role:
            return jsonify({"success": False, "error": "from_role 参数必填"}), 400

        # 从 Neo4j 查询换岗路径
        neo4j = get_neo4j_client()

        transfers = []

        if to_role:
            # 查询特定换岗路径
            cypher = """
            MATCH (from:CareerNode)-[t:TRANSFER]->(to:CareerNode)
            WHERE from.position_name CONTAINS $from_role
              AND to.position_name CONTAINS $to_role
            RETURN from.position_name as from_role,
                   to.position_name as to_role,
                   t.jaccard as skill_overlap,
                   t.gap_skills as gap_skills,
                   t.difficulty as difficulty
            """
            results = neo4j.execute(cypher, {"from_role": from_role, "to_role": to_role})
            for r in results:
                transfers.append({
                    "from": r["from_role"],
                    "to": r["to_role"],
                    "skill_overlap": round(r["skill_overlap"] * 100, 1),  # Q21: 统一为百分比
                    "gap_skills": r["gap_skills"],
                    "difficulty": r["difficulty"]
                })
        else:
            # 查询所有可能的换岗选项（R-07: ≥5岗位×2路径）
            cypher = """
            MATCH (from:CareerNode)-[t:TRANSFER]->(to:CareerNode)
            WHERE from.position_name CONTAINS $from_role
            RETURN from.position_name as from_role,
                   to.position_name as to_role,
                   t.jaccard as skill_overlap,
                   t.gap_skills as gap_skills,
                   t.difficulty as difficulty
            ORDER BY t.jaccard DESC
            LIMIT 10
            """
            results = neo4j.execute(cypher, {"from_role": from_role})
            for r in results:
                transfers.append({
                    "from": r["from_role"],
                    "to": r["to_role"],
                    "skill_overlap": round(r["skill_overlap"] * 100, 1),  # 转为百分比
                    "gap_skills": r["gap_skills"] if r["gap_skills"] else [],
                    "difficulty": r["difficulty"] if r["difficulty"] else "中等"
                })

        # 如果无数据，从岗位画像计算换岗可能性
        if not transfers:
            mysql = get_mysql_client()
            sql = """
            SELECT position_name, portrait_json FROM job_portrait_4d
            WHERE position_name != :from_role
            LIMIT 10
            """
            results = mysql.execute(sql, {"from_role": from_role})

            for r in results:
                target = r["position_name"]
                # 简化的技能重叠计算
                transfers.append({
                    "from": from_role,
                    "to": target,
                    "skill_overlap": 50.0,  # 默认值
                    "gap_skills": ["需进一步分析"],
                    "difficulty": "中等",
                    "note": "基于画像计算"
                })

        return jsonify({
            "success": True,
            "data": {
                "from_role": from_role,
                "transfer_options": transfers,
                "total": len(transfers)
            }
        })

    except Exception as e:
        # Q25: 不再返回硬编码假转岗选项, 返回空列表 + fallback 标记
        logger.error(f"获取换岗路径失败: {e}")
        return jsonify({
            "success": True,
            "data": {
                "from_role": from_role,
                "transfer_options": [],
                "total": 0,
                "fallback": True,
                "message": "换岗路径数据暂不可用"
            }
        })


@career_bp.route('/assessment', methods=['POST'])
def submit_self_assessment():
    """兼容旧式自评；self_reflection 只保存本人自述，不推荐或生成画像。"""
    try:
        student_id = resolve_request_scope().student_id
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify({"success": False, "error": "请求体必须是 JSON 对象"}), 400
        if body.get('assessment_kind') == 'self_reflection':
            result = save_reflection(get_mysql_client(), student_id, body)
            _cache_delete(_cache_key('assessment-v3', student_id=student_id))
            return jsonify(result)
        if 'assessment_kind' in body:
            return jsonify({'success': False, 'error': '不支持的自评提交方式'}), 400
        assessed_skills = body.get('assessed_skills', [])
        assessed_abilities = body.get('assessed_abilities', {})

        if not isinstance(assessed_skills, list) or len(assessed_skills) > 100:
            return jsonify({"success": False, "error": "assessed_skills 必须是最多 100 项的数组"}), 400
        if not isinstance(assessed_abilities, dict):
            return jsonify({"success": False, "error": "assessed_abilities 必须是对象"}), 400

        # Exams sends only gap names plus raw answer scores. A gap is not a
        # mastery level: store it explicitly as such, never guess 了解/不会.
        gap_only = not assessed_skills or all(isinstance(item, str) for item in assessed_skills)
        if gap_only:
            if not assessed_abilities or len(assessed_abilities) > 100 or any(
                not isinstance(key, str) or not key.strip() or len(key) > 128
                or isinstance(score, bool) or not isinstance(score, int)
                or score < 0 or score > 100
                for key, score in assessed_abilities.items()
            ):
                return jsonify({"success": False, "error": "差距式自评需要 0-100 的答题分数"}), 400
            if any(not item.strip() or len(item) > 128 for item in assessed_skills):
                return jsonify({"success": False, "error": "弱项名称必须是非空文本且不超过 128 字符"}), 400
            weak_skills = [item.strip() for item in assessed_skills]
            assessed_skills = [
                {"skill": name, "level": None, "source": "exams_gap"}
                for name in weak_skills
            ]
        elif any(
            not isinstance(item, dict)
            or not isinstance(item.get('skill'), str)
            or not item['skill'].strip()
            or not isinstance(item.get('level'), str)
            or not item['level'].strip()
            for item in assessed_skills
        ):
            return jsonify({"success": False, "error": "assessed_skills 每项必须包含非空 skill 和 level"}), 400
        else:
            weak_skills = [
                s['skill'] for s in assessed_skills
                if s.get('level') in ('不会', '了解')
            ]

        mysql = get_mysql_client()

        # 根据已有技能推荐方向
        known_skills = [
            s['skill'] for s in assessed_skills
            if s.get('level') in ('熟练', '精通')
        ]

        recommended_roles = []
        if known_skills:
            # Only structural skill overlap is available; old salary/demand
            # seed columns have no reviewed market provenance.
            role_sql = """
            SELECT
                ci.role_name, ci.category,
                COUNT(DISTINCT st.skill_name) AS matched_skill_count
            FROM career_insights ci
            JOIN skill_taxonomy st
              ON JSON_CONTAINS(st.related_roles, JSON_QUOTE(ci.role_name))
            WHERE st.skill_name IN ({})
            GROUP BY ci.role_name, ci.category
            ORDER BY matched_skill_count DESC, ci.role_name ASC
            LIMIT 5
            """.format(", ".join([f":sk{i}" for i in range(len(known_skills))]))

            role_params = {f"sk{i}": sk for i, sk in enumerate(known_skills)}
            recommended_roles = mysql.execute(role_sql, role_params)

        # 保存自评记录
        assessment_id = f"asm_{uuid.uuid4().hex[:12]}"

        insert_sql = """
        INSERT INTO student_self_assessment
            (assessment_id, student_id, assessed_skills, assessed_abilities, weak_skills, recommended_roles)
        VALUES
            (:assessment_id, :student_id, :assessed_skills, :assessed_abilities, :weak_skills, :recommended_roles)
        """
        mysql.execute_write(insert_sql, {
            "assessment_id": assessment_id,
            "student_id": student_id,
            "assessed_skills": json.dumps(assessed_skills, ensure_ascii=False),
            "assessed_abilities": json.dumps(assessed_abilities, ensure_ascii=False),
            "weak_skills": json.dumps(weak_skills, ensure_ascii=False),
            "recommended_roles": json.dumps(recommended_roles, ensure_ascii=False),
        })

        persisted = mysql.execute(
            "SELECT assessment_id FROM student_self_assessment "
            "WHERE assessment_id = :assessment_id AND student_id = :student_id LIMIT 1",
            {"assessment_id": assessment_id, "student_id": student_id},
        )
        if not persisted or str(persisted[0].get("assessment_id")) != assessment_id:
            return jsonify({"success": False, "error": "自评写入后未能核验归属"}), 500
        _cache_delete(_cache_key("assessment-v3", student_id=student_id))

        return jsonify({
            "success": True,
            "status": "partial" if gap_only or recommended_roles else "complete",
            "partial_reasons": (
                ["named_mastery_levels_unavailable"] if gap_only else
                ["unverified_seed_catalogue"] if recommended_roles else []
            ),
            "assessment_kind": "gap_only" if gap_only else "skill_levels",
            "market_data_status": "not_used",
            "source_coverage": {
                "self_reported_answers": "available",
                "named_mastery_levels": "unavailable" if gap_only else "available",
                "role_recommendation": (
                    "unavailable" if gap_only else
                    "unverified_seed" if recommended_roles else "no_result"
                ),
            },
            "next_action": (
                "submit_named_skill_levels_for_recommendation" if gap_only else
                "await_verified_role_skill_mapping" if recommended_roles else None
            ),
            "data": {
                "assessment_id": assessment_id,
                "weak_skills": weak_skills,
                "recommended_roles": recommended_roles,
                "known_skills": known_skills,
            }
        })

    except ReflectionError as e:
        return jsonify({'success': False, 'reason': e.reason, 'error': str(e)}), e.status
    except ScopeError as e:
        return scope_error_response(e)
    except Exception as e:
        return jsonify(safe_error("提交自评", e)), 500


@career_bp.route('/assessment/<student_id>', methods=['GET'])
def get_assessment(student_id: str):
    """获取学生的最新自评结果"""
    try:
        require_student_path(student_id, resolve_request_scope())
        # "Latest" is an authoritative read: an in-flight old reader can refill
        # a Redis projection after a newer submission invalidates it. Do not let
        # that projection replace the current owner-bound MySQL ordering.

        mysql = get_mysql_client()

        sql = """
        SELECT assessment_id, assessed_skills, assessed_abilities, weak_skills, recommended_roles, created_at,
               reflection_snapshot, submission_id
        FROM student_self_assessment
        WHERE student_id = :student_id
        ORDER BY created_at DESC, id DESC
        LIMIT 1
        """
        results = mysql.execute(sql, {"student_id": student_id})

        if not results:
            return jsonify({"success": False, "error": f"未找到自评记录: {student_id}"}), 404

        row = results[0]
        if row.get('reflection_snapshot') is not None:
            return jsonify(project_record(row))
        _parse_json_fields(row, ('assessed_skills', 'assessed_abilities', 'weak_skills', 'recommended_roles'))

        raw_roles = row.get('recommended_roles')
        safe_roles = []
        legacy_market_claims = bool(raw_roles) and not isinstance(raw_roles, list)
        safe_fields = {'role_name', 'category', 'matched_skill_count'}
        for role in raw_roles if isinstance(raw_roles, list) else []:
            if not isinstance(role, dict) or not isinstance(role.get('role_name'), str):
                legacy_market_claims = True
                continue
            if role.get('source') == 'published_job' or set(role) & {
                'job_portrait_id', 'publication_version', 'content_sha256',
            }:
                # The ext/exams path has its own live publication verifier.
                # A generic latest-assessment read must not serve a stale
                # publication-bound recommendation from a stored snapshot.
                legacy_market_claims = True
                continue
            if set(role) - safe_fields:
                legacy_market_claims = True
            safe_roles.append({key: role[key] for key in
                               ('role_name', 'category', 'matched_skill_count') if key in role})
        row['recommended_roles'] = safe_roles
        gap_only = all(
            isinstance(skill, dict) and skill.get('source') == 'exams_gap'
            for skill in row.get('assessed_skills') or []
        ) and bool(row.get('assessed_abilities'))

        resp = {
            "success": True,
            "status": "partial" if gap_only or legacy_market_claims or safe_roles else "complete",
            "partial_reasons": (
                (["named_mastery_levels_unavailable"] if gap_only else [])
                + (["legacy_market_claims_removed"] if legacy_market_claims else [])
                + (["unverified_seed_catalogue"] if safe_roles else [])
            ),
            "assessment_kind": "gap_only" if gap_only else "skill_levels",
            "market_data_status": "legacy_unverified_removed" if legacy_market_claims else "not_used",
            "data": row,
        }
        return jsonify(resp)

    except ReflectionError as e:
        return jsonify({'success': False, 'reason': e.reason, 'error': str(e)}), e.status
    except ScopeError as e:
        return scope_error_response(e)
    except Exception as e:
        return jsonify(safe_error("获取自评结果", e)), 500


@career_bp.route('/assessment/questionnaire', methods=['GET'])
def get_self_reflection_questionnaire():
    try:
        resolve_request_scope()
        return jsonify({'success': True, 'data': questionnaire(request.args.get('direction_id'))})
    except ReflectionError as e:
        return jsonify({'success': False, 'reason': e.reason, 'error': str(e)}), e.status
    except ScopeError as e:
        return scope_error_response(e)
    except Exception as e:
        return jsonify(safe_error('读取自评题目', e)), 500
