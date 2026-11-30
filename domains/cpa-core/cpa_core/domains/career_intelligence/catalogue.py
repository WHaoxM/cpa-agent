"""Career-directory queries and explicit coverage for unverified market data."""

import hashlib
import json
import logging
import re


logger = logging.getLogger("cpa-agent.api.career")

# Interest Explore contract: short keywords only — never resume blobs.
_EXPLORE_INTEREST_MAX_LEN = 64
_EXPLORE_EMAIL_RE = re.compile(r"[\w.+-]+@[\w.-]+\.\w+")
_EXPLORE_PHONE_RE = re.compile(r"(?<!\d)(?:\+?86[-\s]?)?1[3-9]\d{9}(?!\d)")
_EXPLORE_URL_RE = re.compile(r"https?://|www\.", re.I)
CACHE_TTL = {'landscape': 1800, 'insights': 900, 'detail': 1800, 'explore': 600}

# career_insights is a cold-start direction catalogue, not a reviewed market
# source. Its schema carries no source URI, observation period or geography for
# salary/demand claims. Preserve structural fields, but withhold market facts.
_UNVERIFIED_MARKET_FIELDS = (
    'avg_salary_low', 'avg_salary_high', 'demand_level', 'entry_difficulty',
    'growth_trend', 'hot_cities', 'hot_industries', 'description',
)
_MARKET_CACHE_VERSION = 'v3_unbounded_landscape'


def _unverified_market_meta() -> dict:
    return {
        'status': 'partial',
        'market_data_status': 'unverified_seed',
        'source_coverage': {
            'career_direction_structure': 'seed_available',
            'market_claims': 'unverified_seed',
        },
        'unavailable_fields': list(_UNVERIFIED_MARKET_FIELDS),
        'next_action': 'await_verified_market_source',
    }


def _structural_career_row(row: dict) -> dict:
    projected = dict(row)
    for field in _UNVERIFIED_MARKET_FIELDS:
        projected[field] = None
    return projected


def _unavailable_landscape_response(reason: str = "") -> dict:
    """Never substitute unsourced market cards when the catalogue is down."""
    return {
        "success": True,
        "data": [],
        "count": 0,
        "source": "unavailable",
        "market_data_status": "unavailable",
        "unavailable_fields": list(_UNVERIFIED_MARKET_FIELDS),
        # Keep the legacy HTTP 200 contract, but not substitute fake facts.
        "status": "partial",
        "source_coverage": {"career_insights": "unavailable"},
        "failed_sources": ["career_insights"],
        "next_action": "retry_when_sources_available",
        "warning": "职业方向目录暂不可用，未展示未经核验的替代内容。",
        "reason": reason,
    }


def _cache_key(prefix: str, **parts) -> str:
    """Q31: 构造缓存 key, None 值统一为 'all'"""
    suffix = ":".join(str(v) if v is not None else 'all' for v in parts.values())
    return f"cache:career:{prefix}:{suffix}"


def _split_day_in_life(text: str) -> list:
    """把 day_in_life 日程串拆成 responsibilities 列表（仅拆分，不注入默认文案）。"""
    if not text or not isinstance(text, str):
        return []
    parts = []
    for chunk in text.replace("->", "→").split("→"):
        item = chunk.strip()
        if item:
            parts.append(item)
    return parts


def _skill_name_from_hit(hit: dict) -> str:
    """Normalize skill_vectors hit → skill_name (metadata JSON or text prefix)."""
    meta = hit.get("metadata")
    if isinstance(meta, str) and meta.strip():
        try:
            meta = json.loads(meta)
        except (TypeError, json.JSONDecodeError):
            meta = {}
    if isinstance(meta, dict):
        name = (meta.get("skill_name") or "").strip()
        if name:
            return name
    text = (hit.get("text") or "").strip()
    if not text:
        return ""
    # seed format: "{skill_name}。{rich_desc}"
    for sep in ("。", ".", "\n"):
        if sep in text:
            return text.split(sep, 1)[0].strip()
    return text[:64]


def _validate_interest_query(query: str) -> str | None:
    """Return error message if ``q`` violates Interest Explore contract; else None."""
    q = (query or "").strip()
    if not q:
        return "q 参数不能为空"
    if len(q) > _EXPLORE_INTEREST_MAX_LEN:
        return (
            f"explore 仅接受短兴趣关键词（≤{_EXPLORE_INTEREST_MAX_LEN}字），"
            "简历方向推断请用 POST /api/career/infer-role（skills）"
        )
    if _EXPLORE_EMAIL_RE.search(q) or _EXPLORE_PHONE_RE.search(q) or _EXPLORE_URL_RE.search(q):
        return (
            "explore 不接受联系方式/链接等简历字段；"
            "请传入兴趣关键词，或对抽取技能使用 POST /api/career/infer-role"
        )
    # Dense resume paste often has many separators / bullets in a short window
    if q.count("·") + q.count("|") + q.count("；") + q.count(";") >= 3:
        return "explore 疑似收到简历片段；请改用 POST /api/career/infer-role"
    return None


_UNAVAILABLE_MARKET_FIELDS = [
    "salaryRange", "medianSalary", "demandLevel", "demandCount", "hotCities",
    "industries", "sampleJobs", "trendNote", "referenceMatch",
]


def role_catalogue_card(role: str, insight: dict, *, parse_json_field) -> dict:
    """Only directory facts: neither raw jobs nor seed are reviewed market evidence."""
    skill_tags = parse_json_field(insight.get('core_skills')) or []

    return {
        "role": role,
        "salaryRange": "—",
        "medianSalary": None,
        "demandLevel": None,
        "demandCount": None,
        "hotCities": [],
        "industries": [],
        "skillTags": skill_tags if isinstance(skill_tags, list) else [],
        "sampleJobs": [],
        "trendNote": "",
        "referenceMatch": None,
        # The current FE mapper unwraps data, so keep the status with the card
        # as well as on the envelope for a future no-mock-fallback adapter.
        "marketDataStatus": "unverified_seed",
        "unavailableFields": list(_UNAVAILABLE_MARKET_FIELDS),
    }


def role_market_payload(role, insight, *, parse_json_field):
    if not insight:
        return {
            "success": True,
            "status": "no_result",
            "data": None,
            "message": f"暂无岗位 {role} 的职业方向资料",
        }

    payload = role_catalogue_card(role, insight, parse_json_field=parse_json_field)
    return {
        "success": True,
        "status": "partial",
        "market_data_status": "unverified_seed",
        "source_coverage": {
            "career_insights": "available",
            "market_claims": "unverified_seed",
        },
        "unavailable_fields": list(_UNAVAILABLE_MARKET_FIELDS),
        "next_action": "await_verified_market_source",
        "data": payload,
    }


class CareerCatalogue:
    """Read-side career directory; no authority over live postings or market facts."""

    def __init__(self, *, mysql_factory, cache_get, cache_set, parse_json_field,
                 resolve_role, embedding_factory, milvus_factory):
        self._mysql_factory = mysql_factory
        self._cache_get = cache_get
        self._cache_set = cache_set
        self._parse_json_field = parse_json_field
        self._resolve_role = resolve_role
        self._embedding_factory = embedding_factory
        self._milvus_factory = milvus_factory

    def _parse_json_fields(self, row, fields):
        for field in fields:
            row[field] = self._parse_json_field(row.get(field))

    def landscape(self):
        # Redis缓存
        cache_key = f"cache:career:landscape:{_MARKET_CACHE_VERSION}"
        cached = self._cache_get(cache_key)
        if cached:
            return cached

        mysql = self._mysql_factory()

        sql = """
        SELECT category, role_name
        FROM career_insights
        WHERE role_name IS NOT NULL AND TRIM(role_name) <> ''
        ORDER BY category, role_name
        """
        results = mysql.execute(sql)

        roles_by_category = {}
        for row in results:
            category = row.get('category')
            role_name = row.get('role_name')
            if not isinstance(role_name, str) or not role_name.strip():
                continue
            if not isinstance(category, str) or not category.strip():
                category = '未分类'
            roles_by_category.setdefault(category, []).append(role_name)
        landscape = [{
            "category": category,
            "role_count": len(roles),
            "avg_salary_range": "",
            "roles": roles,
        } for category, roles in sorted(roles_by_category.items(), key=lambda item: (-len(item[1]), item[0]))]

        resp = {"success": True, "data": landscape, "count": len(landscape),
                **_unverified_market_meta()}
        self._cache_set(cache_key, resp, CACHE_TTL['landscape'])
        return resp

    def insights(self, *, category, sub_category, demand_level, keyword, limit, offset):
        # Redis缓存 (仅无keyword时缓存, keyword查询太分散)
        if not keyword:
            cache_key = _cache_key(f"insights-{_MARKET_CACHE_VERSION}", category=category, sub_category=sub_category,
                                   demand_level=demand_level, limit=limit, offset=offset)
            cached = self._cache_get(cache_key)
            if cached:
                return cached

        mysql = self._mysql_factory()

        conditions = []
        params = {"limit": limit, "offset": offset}

        if category:
            conditions.append("category = :category")
            params["category"] = category
        if sub_category:
            conditions.append("sub_category = :sub_category")
            params["sub_category"] = sub_category
        if keyword:
            conditions.append("role_name LIKE :keyword")
            params["keyword"] = f"%{keyword}%"

        where = " AND ".join(conditions) if conditions else "1=1"

        sql = f"""
        SELECT
            role_name, category, sub_category,
            core_skills, skill_count
        FROM career_insights
        WHERE {where}
        ORDER BY role_name ASC
        LIMIT :limit OFFSET :offset
        """
        results = mysql.execute(sql, params)

        # 解析 JSON 字段
        for row in results:
            self._parse_json_fields(row, ('core_skills',))
        results = [_structural_career_row(row) for row in results]

        count_sql = f"SELECT COUNT(*) as total FROM career_insights WHERE {where}"
        count_params = {k: v for k, v in params.items() if k not in ('limit', 'offset')}
        count_result = mysql.execute(count_sql, count_params)
        total = count_result[0]['total'] if count_result else 0

        resp = {
            "success": True,
            "data": results,
            "count": len(results),
            "total": total,
            "limit": limit,
            "offset": offset,
            **_unverified_market_meta(),
        }
        if not keyword:
            self._cache_set(cache_key, resp, CACHE_TTL['insights'])
        return resp

    def detail(self, role_name):
        cache_key = _cache_key(f"detail-{_MARKET_CACHE_VERSION}", role_name=role_name)
        cached = self._cache_get(cache_key)
        if cached:
            return cached

        mysql = self._mysql_factory()

        sql = """
        SELECT id, role_name, category, sub_category, core_skills,
               skill_count, day_in_life, updated_at
        FROM career_insights WHERE role_name = :role_name
        """
        results = mysql.execute(sql, {"role_name": role_name})

        if not results:
            return None

        row = results[0]
        self._parse_json_fields(row, ('core_skills',))

        resp = {"success": True, "data": _structural_career_row(row),
                **_unverified_market_meta()}
        self._cache_set(cache_key, resp, CACHE_TTL['detail'])
        return resp

    def role_intro(self, role):
        # FE 常用展示名（如「Vue 前端工程师」）→ 图谱包别名解析出的库内 role_name
        lookup_roles = [role]
        try:
            resolved = self._resolve_role(role)
            if resolved and resolved not in lookup_roles:
                lookup_roles.append(resolved)
        except Exception:
            pass

        mysql = self._mysql_factory()
        rows = []
        for key in lookup_roles:
            rows = mysql.execute(
                """
                SELECT role_name, category, core_skills, day_in_life
                FROM career_insights
                WHERE role_name = :role OR role_name LIKE :role_like
                LIMIT 1
                """,
                {"role": key, "role_like": f"%{key}%"},
            )
            if rows:
                break

        if not rows:
            return {
                "success": True,
                "data": None,
                "message": f"role not found: {role}",
            }

        return {"success": True, "data": self._build_role_intro(rows[0]),
                        **_unverified_market_meta()}

    def explore(self, query, top_k):
        # Redis缓存 (query hash)
        qhash = hashlib.md5(query.encode()).hexdigest()[:8]
        cache_key = _cache_key(f"explore-{_MARKET_CACHE_VERSION}", qhash=qhash, top_k=top_k)
        cached = self._cache_get(cache_key)
        if cached:
            return cached

        # Q29: 拆分为两个私有函数
        fuzzy_results = self._mysql_fuzzy_match(query, top_k)
        semantic_results = self._milvus_semantic_match(query, top_k, fuzzy_results)

        resp = {
            "success": True,
            "data": {
                "keyword": query,
                "fuzzy_matches": fuzzy_results,
                "semantic_matches": semantic_results,
                "total": len(fuzzy_results) + len(semantic_results)
            },
            **_unverified_market_meta(),
        }
        self._cache_set(cache_key, resp, CACHE_TTL['explore'])
        return resp

    def _build_role_intro(self, row: dict) -> dict:
        """Only stable seed structure may enter formal RoleIntro presentation."""
        core_skills = self._parse_json_field(row.get("core_skills")) or []

        return {
            "title": str(row.get("role_name") or ""),
            "summary": "",
            "responsibilities": _split_day_in_life(row.get("day_in_life") or ""),
            "requirements": [],
            "skills": core_skills if isinstance(core_skills, list) else [],
            "topRegions": [],
            "outlook": "",
        }

    def _mysql_fuzzy_match(self, query: str, top_k: int) -> list:
        """Q29: MySQL 模糊匹配职业方向 (兜底, 不依赖 Milvus)"""
        mysql = self._mysql_factory()
        sql = """
        SELECT
            role_name, category, sub_category,
            core_skills, skill_count
        FROM career_insights
        WHERE role_name LIKE :q
           OR JSON_CONTAINS(core_skills, :q_json)
        ORDER BY skill_count DESC
        LIMIT :limit
        """
        results = mysql.execute(sql, {
            "q": f"%{query}%",
            "q_json": json.dumps(query),
            "limit": top_k
        })
        for row in results:
            row['core_skills'] = self._parse_json_field(row.get('core_skills'))
        return [_structural_career_row(row) for row in results]

    def _milvus_semantic_match(self, query: str, top_k: int, existing_results: list) -> list:
        """Q29: embed → Milvus 向量检索 → 反查 related_roles, 与 existing_results 去重.

        契约与 SemanticSearchTool / milvus_client.search 一致：只接受 query_vector，
        不接受 pymilvus 不存在的 query_text。
        """
        milvus_results = []
        try:
            embedding = self._embedding_factory()
            if not embedding.is_available():
                logger.warning("Milvus 语义搜索降级: embedding 不可用")
                return milvus_results

            query_vector = embedding.encode([query])[0]
            milvus = self._milvus_factory()
            if not milvus.connect():
                logger.warning("Milvus 语义搜索降级: 未连接")
                return milvus_results

            search_results = milvus.search(
                collection_name="skill_vectors",
                query_vector=query_vector,
                top_k=top_k,
            )
            if not search_results:
                return milvus_results

            skill_names = []
            seen_skills = set()
            for hit in search_results:
                name = _skill_name_from_hit(hit if isinstance(hit, dict) else {})
                if name and name not in seen_skills:
                    seen_skills.add(name)
                    skill_names.append(name)
            if not skill_names:
                return milvus_results

            mysql = self._mysql_factory()
            placeholders = ", ".join([f":sn{i}" for i in range(len(skill_names))])
            role_sql = f"""
            SELECT skill_name, related_roles
            FROM skill_taxonomy
            WHERE skill_name IN ({placeholders})
            """
            role_params = {f"sn{i}": sn for i, sn in enumerate(skill_names)}
            role_rows = mysql.execute(role_sql, role_params)
            seen = {r.get("role_name") for r in existing_results}
            for row in role_rows or []:
                roles = self._parse_json_field(row.get("related_roles"))
                if not isinstance(roles, list):
                    continue
                for rn in roles:
                    if not isinstance(rn, str):
                        continue
                    rn = rn.strip()
                    if rn and rn not in seen:
                        milvus_results.append({"role_name": rn, "matched_by": "semantic"})
                        seen.add(rn)
        except Exception as e:
            logger.warning(f"Milvus 语义搜索降级: {e}")
        return milvus_results
