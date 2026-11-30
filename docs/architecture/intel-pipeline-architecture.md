# `domains/intel-pipeline/` 数据采集与分析域架构设计（逻辑模型 · 物理模型 · 目录与依赖）

> **定位**：与 [`domains/agent-cloud/`](../../domains/agent-cloud/)（通用 Personal Agent OS）、`domains/cpa-core/`（在线职业规划业务域）平级的**独立数据情报域**。
>
> **核心职责**：把外部活水与平台内部脱敏反哺持续转化为**新鲜、可溯源、带时间衰减、全平台统一口径**的 Gold 指标、实体库与公共知识图谱，供 `cpa-core` 前端页面与 `agent-cloud` 只读消费。

---

## 1. 域边界：外部服务 vs 内部服务

| 归属 | 服务清单 | 职责与隔离红线 |
|---|---|---|
| **外部服务（可替换适配器，不持有业务真相）** | 1. 联网搜索（Bocha / Tavily / Exa）<br>2. 网页抓取渲染（Fetch MCP / Firecrawl / Playwright）<br>3. 代码与文档源（GitHub API / DeepWiki / Context7）<br>4. 抽取小模型（LLM，如 `deepseek-chat` / `qwen-plus`）<br>5. Embedding 模型（可选，用于语义去重/检索） | 只负责“拿原文”或“无状态结构化抽取”，全部藏在 `collectors/` 与 `processors/` 适配器之后 |
| **内部服务（本域 5 大核心引擎）** | 1. **采集调度与限流引擎**：按日/周/准实时分频触发、控频防封<br>2. **动态本体与新词治理服务**：MySQL 权威标准表 + `taxonomy_candidates` 候选池 + Redis 版本化缓存<br>3. **结构化抽取与去重服务**：Bronze 原文 → Pydantic 校验 → Silver 事实（含 `published_at` / `expires_at`）<br>4. **Gold 聚合、衰减与图谱投影引擎**：确定性 SQL/Python 算指标（30d/90d 衰减）+ 增量刷新 Neo4j 3 张公共子图<br>5. **只读查询与回流门面**：MCP Server（4 工具）+ Query API + 异步回流接收口 | 严禁触碰 `cpa-core` 私有用户表与 Neo4j 私有个人图谱；严禁直接 import `agent-cloud` 或 `cpa-core` 源码 |

---

## 2. 逻辑模型（持续迭代 + 回流进 Gold 闭环）

```mermaid
flowchart LR
    subgraph Inputs["4 路输入源"]
        I1["岗位/招聘<br/>(JD种子 + 搜索 + 校招RSS)"]
        I2["地域/行业舆情<br/>(社区RSS + 热词搜索)"]
        I3["知识/开源项目<br/>(GitHub + DeepWiki + 课程)"]
        I4["平台内部反哺<br/>(前台live检索 + 脱敏面经 + 脱敏简历分布)"]
    end

    subgraph Bronze["Bronze 原始情报层"]
        B1["raw_documents<br/>(url · sha256幂等 · fetched_at)"]
    end

    subgraph Taxonomy["动态本体与新词治理"]
        T1["MySQL 标准表<br/>std_skills / std_skill_aliases<br/>std_role_families / std_regions"]
        T2["taxonomy_candidates<br/>(未命中词自动记频 + 周度聚类晋升/合并/拉黑)"]
        T1 <-->|未命中入池 / 晋升回刷| T2
    end

    subgraph Silver["Silver 结构化事实层 (MySQL)"]
        S1["job_postings<br/>(active / expired 60d过期)"]
        S2["market_signals<br/>(地域 · 情绪 · 论点 · URL)"]
        S3["learning_projects<br/>(GitHub · 难度 · 技能 · 学时)"]
    end

    subgraph Gold["Gold 权威产出层 (定时 + 回流增量重算)"]
        G1["MySQL 聚合快照<br/>region_role_metrics (30d/90d衰减)"]
        G2["Neo4j 3 张公共子图<br/>(统一锚点 :Skill {skill_id})"]
        G3["活跃实体检索引擎<br/>(MySQL FTS / 向量)"]
    end

    subgraph Consumers["4 类消费端"]
        C1["探索页前端图表<br/>(地域舆情 / 行业岗位)"]
        C2["岗位探索 & 学习资源页"]
        C3["成长页技能图谱 & 职途导航"]
        C4["domains/agent-cloud/<br/>(只读 MCP 4 工具 + Career Brief)"]
    end

    I1 & I2 & I3 & I4 --> B1
    B1 -->|LLM 严格 Schema 抽取 + 去重| S1 & S2 & S3
    B1 -.->|技能/岗位/城市归一化| T1
    T1 -.->|版本递增触发30d回刷| S1 & S2 & S3
    S1 & S2 & S3 -->|确定性 SQL/Python 统计 + 时间衰减| G1
    S1 & S3 -->|增量投影边权与节点| G2
    S1 & S2 & S3 --> G3

    G1 --> C1 & C4
    G2 --> C3 & C4
    G3 --> C2 & C4
```

### 逻辑流核心不变量
1. **所有回流必进 Gold**：前台 `live_intel_search` 与社区脱敏面经写入 Bronze 后，走同一条 `Bronze → Silver → Gold` 异步增量链路刷新统计快照与 Neo4j 边权，绝不散落在聊天记录里。
2. **时间衰减与淘汰**：岗位超 60 天未复现自动标 `expired` 移出活跃列表；薪资分位与技能频次按 30 天/90 天滑动窗口加权计算。
3. **数字口径确定性**：所有统计数字（样本量、P25/P50/P75 薪资、技能出现率、趋势涨跌）严格由 SQL/Python 产出，LLM 只负责抽取与叙事解读。

---

## 3. 物理模型（MySQL + Redis + Neo4j 4 类子图边界）

### 3.1 MySQL 权威表（本地单测可经薄 `Store` 接口无缝退回 SQLite）

| 分层 | 表名 | 关键字段与索引 |
|---|---|---|
| **本体标准层** | `std_skills` | `skill_id (PK)`, `canonical_name`, `category`, `status (active\|merged\|deprecated)`, `merged_into_id`, `updated_at` |
| **本体标准层** | `std_skill_aliases` | `alias_lower (PK)`, `skill_id (FK)`, `source (seed\|auto\|manual)` |
| **本体标准层** | `std_role_families` / `std_regions` | 标准岗位族表、标准城市/大区表（同构配别名表） |
| **新词治理层** | `taxonomy_candidates` | `term_lower (PK)`, `entity_type`, `hit_count`, `distinct_sources`, `sample_contexts_json`, `llm_suggestion_json`, `status (pending\|approved\|merged\|rejected)` |
| **新词治理层** | `taxonomy_meta` | `key ('taxonomy_version')`, `version_num`, `updated_at` |
| **Bronze 层** | `intel_raw_documents` | `doc_id (PK)`, `source_type`, `url`, `content_sha256 (UNIQUE)`, `raw_text`, `fetched_at`, `extract_status` |
| **Silver 层** | `intel_job_postings` | `job_id (PK)`, `role_family_id`, `region_id`, `company`, `salary_min`, `salary_max`, `skill_ids_json`, `source_url`, `published_at`, `expires_at`, `status (active\|expired)` |
| **Silver 层** | `intel_market_signals` | `signal_id (PK)`, `region_id`, `role_family_id`, `topic`, `sentiment`, `summary`, `confidence`, `source_url`, `published_at` |
| **Silver 层** | `intel_learning_projects` | `project_id (PK)`, `repo_url (UNIQUE)`, `name`, `difficulty`, `stars`, `skill_ids_json`, `est_hours`, `summary`, `updated_at` |
| **Gold 层** | `intel_region_role_metrics` | `(region_id, role_family_id, window_days, snapshot_date) PK`, `sample_count`, `salary_p25`, `salary_p50`, `salary_p75`, `top_skills_json`, `sentiment_dist_json`, `trend_delta` |

### 3.2 Redis 缓存层
- `taxonomy:aliases:v{N}`：全量技能/岗位/城市别名映射（< 1MB，查询 `<0.1ms`），供 `intel-pipeline` 与 `cpa-core` 共用，按 `taxonomy_version` 自动刷新；
- `intel:metrics:{region}:{role}:{window}`：高频 Gold 聚合快照缓存（TTL 10 分钟）。

### 3.3 Neo4j 物理模型（4 类子图边界 + 统一 `(:Skill {skill_id})` 锚点）

> **修复老代码断链**：统一收口老 `backend/` 中分裂的 `:Skill` / `:PublicSkill` / `:AbilityNode` 为全平台唯一锚点 **`(:Skill {skill_id})`**（`skill_id` 严格对齐 MySQL `std_skills`）。

| 子图 | 节点与关系 | 写入归属（硬红线） |
|---|---|---|
| **① 岗位画像—技能本体图（公共）** | `(:JobPortrait)-[:REQUIRES \| :PREFERS \| :BONUS {weight, freq_30d}]->(:Skill)`<br>`(:Skill)-[:PREREQUISITE]->(:Skill)`<br>`(:Skill)-[:BELONGS_TO]->(:SkillCategory)` | **`intel-pipeline` 独占写入** |
| **② 职业发展与转岗图（公共）** | `(:CareerNode)-[:PROMOTION]->(:CareerNode)`<br>`(:CareerNode)-[:TRANSFER {skill_overlap}]->(:CareerNode)`<br>`(:CareerNode)-[:MAPS_TO]->(:JobPortrait)` | **`intel-pipeline` 重算边权写入** |
| **③ 技能—课程—项目学习图（公共）** | `(:Skill)-[:PRACTICED_BY]->(:ProjectNode)`<br>`(:Skill)-[:COVERED_BY]->(:CourseNode)` | **`intel-pipeline`（项目）+ `cpa-core/learning_growth`（课程）写入** |
| **④ 个人实体图谱与对齐桥（私有）** | `(:PersonalGraphSnapshot {owner_id})-[:HAS_ENTITY]->(:PersonalEntityMention)-[:EQUIVALENT_TO]->(:Skill)`<br>`(:PersonalGraphSnapshot)-[:TARGETS]->(:CareerNode)` | **`cpa-core` 独占写入，`intel-pipeline` 严禁读写！** |

---

## 4. `domains/intel-pipeline/` 5 层目录架构与严格依赖流

```text
domains/intel-pipeline/
├── contracts/                         # [L0] 纯 Pydantic 契约（零内部依赖）
│   ├── source.py                      # SourceSpec · RawDocument (Bronze)
│   ├── facts.py                       # JobPosting · MarketSignal · LearningProject (Silver)
│   ├── metrics.py                     # RegionRoleMetrics · IntelBrief (Gold)
│   └── taxonomy.py                    # SkillNode · TaxonomyCandidate · NormalizationResult
│
├── storage/                           # [L1] 持久化适配（MySQL + Redis + Neo4j，单测支持 SQLite）
│   ├── taxonomy_store.py              # std_skills / aliases / candidates / version + Redis 缓存
│   ├── bronze_store.py                # intel_raw_documents（sha256 幂等写入）
│   ├── silver_store.py                # job_postings / market_signals / learning_projects（含过期扫描）
│   ├── gold_store.py                  # region_role_metrics 快照 + Neo4j 3 张公共子图写入器
│   └── seeds/                         # skills.seed.yaml · roles.seed.yaml · regions.seed.yaml
│
├── collectors/                        # [L1] 外部采集适配器（限流/重试/只拿原文）
│   ├── base.py                        # Collector Protocol + 速率限制器
│   ├── mcp_collector.py               # 调 Bocha/Tavily、Fetch、GitHub/DeepWiki MCP
│   ├── rss_collector.py               # 技术/求职 RSS 源抓取
│   └── seed_importer.py               # 导入 cleaning_data/ 离线清洗底库
│
├── processors/                        # [L2] 归一化、新词治理、抽取、去重与确定性聚合
│   ├── normalizer.py                  # 基于 TaxonomyStore 归一化技能/城市/岗位 + 未命中词入候选池
│   ├── taxonomy_curator.py            # 周度新词聚类（merge 别名 / promote 新技能 / reject 噪声）
│   ├── fact_extractor.py              # 调小模型严格按 Pydantic Schema 抽取 Silver 事实
│   ├── deduplicator.py                # 规则 + 语义相似度去重
│   ├── gold_aggregator.py             # 确定性 SQL/Python 计算 30d/90d 衰减指标 & 过期清理
│   └── graph_projector.py             # 投影刷新 Neo4j ①②③ 公共子图（绝不碰 ④ 个人图谱）
│
├── pipelines/                         # [L3] 端到端业务流编排（每条流均闭环到 Gold）
│   ├── job_intel_pipeline.py          # 岗位采集 → 抽取 → 衰减聚合 → 更新 Neo4j ①②
│   ├── sentiment_pipeline.py          # 地域/行业舆情 → 抽取 → 刷新 Gold 地域快照
│   ├── project_radar_pipeline.py      # GitHub 实战项目雷达 → 标注 → 更新 Neo4j ③
│   ├── backfill_pipeline.py           # 前台 live 检索 & 社区脱敏面经 → Bronze → Silver → 增量刷新 Gold
│   └── taxonomy_evolution_pipeline.py # 周度新词治理 → 晋升后回刷近 30d Silver & Gold
│
├── edge/                              # [L4] 独立对外入口
│   ├── mcp_server.py                  # 暴露 4 个只读 MCP 工具给 agent-cloud（market_region_brief / search_jobs / query_skill_graph / live_intel_search）
│   ├── http_api.py                    # 内部只读查询 API + 回流接收口 + 新词候选审核接口
│   ├── cli.py                         # 运维跑批命令（run-jobs / run-sentiment / run-projects / curate-taxonomy / stats）
│   └── scheduler.py                   # 独立定时调度入口（按日/周/准实时分频触发 pipelines/）
│
├── configs/
│   └── sources.yaml                   # 声明式数据源清单（RSS URL、目标城市、岗位族、每日配额）
├── tests/
│   └── test_architecture_boundaries.py # AST 守卫：强制 L0→L1→L2→L3→L4 单向无环 + 禁 import cpa_core/agent_cloud
├── pyproject.toml
└── README.md
```

### 严格依赖流（DAG）

```text
[domains/intel-pipeline/ 内部依赖流 — 严格单向无环]
  L0: contracts
        ↓
  L1: storage          collectors
        └──────┬───────┘
               ↓
  L2:      processors
               ↓
  L3:      pipelines
               ↓
  L4: edge (mcp_server · http_api · cli · scheduler)

[平台根级三域协作关系 — 零源码互导]
  domains/intel-pipeline/ ──(写 MySQL Gold + Neo4j 公共图①②③ + 暴露 MCP)──▶ domains/agent-cloud/
                          └──(共享 MySQL std_skills + Gold 只读查询)───────▶ domains/cpa-core/
  domains/cpa-core/       ──(仅写入 Neo4j 私有图④ + 异步回流脱敏面经)──────▶ 绝不污染公共图谱
```
