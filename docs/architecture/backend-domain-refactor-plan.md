# 老 `backend/` 按业务域渐进式重构执行计划（本机分步版）

> **核心原则**：拒绝“一口气大爆炸”，**按业务域逐个剥离、每拆一个域提交一个可回滚的绿灯 Commit**。
> [`domains/agent-cloud/`](../../domains/agent-cloud/) 已有独立实现；历史记录不能证明它在本分支已通过真实产品链路或已具备替换资格。本计划先逐步将老 `backend/` 拆为 **`domains/cpa-core/`** 与 **`packages/python/cpa_platform/`**，最终评估并接通 Agent 桥接。

---

## 目标终态（物理结构与依赖流）

```text
cpa-agent/
├── contracts/                      # 跨语言/跨服务契约（OpenAPI / JSON Schema / 事件定义）
├── packages/python/cpa_platform/   # [L0 公共底座，8 个纯模块，严禁包含任何业务规则]
│   ├── auth_context/               # Principal / RequestScope（打断 tools/middleware -> api 反向依赖）
│   ├── config_runtime/             # 仅 3 个跨层通用加载器（loader / prompt_loader / integration_loader）
│   ├── doc_parsing/                # 通用解析客户端
│   ├── jobs/                       # 共享 celery_app（打断 7 个业务 job -> agent_runtime 循环）
│   ├── storage/                    # MySQL / Neo4j / Redis 客户端初始化
│   ├── llm/                        # 通用 LLM 调用封装
│   ├── observability/              # 日志、Trace、指标
│   └── common/                     # 通用异常、时间、分页工具
├── domains/
│   ├── agent-cloud/                # ✅ 已完成：5 层独立通用 Personal Agent OS 底座
│   └── cpa-core/                   # 🔜 本计划逐步拆出的 6 个职业规划业务域 + agent_bridge
│       ├── domains/
│       │   ├── identity/           # 域 1：账号、鉴权、用户档案
│       │   ├── document_intelligence/ # 域 2：简历/文档上传、解析、实体抽取（修正原 entity_extractor 命名）
│       │   ├── knowledge_graph/    # 域 3：Neo4j 技能/岗位/课程图谱与混合检索
│       │   ├── career_intelligence/# 域 4：地域舆情分析、行业岗位分析、岗位探索
│       │   ├── career_navigation/  # 域 5：职途导航（结构化报告、路径规划、AI 面试、陪伴项目）
│       │   └── learning_growth/    # 域 6：能力自评、学习资源、成果/心仪岗位沉淀
│       └── agent_bridge/           # 唯一允许连接 domains/agent-cloud 的薄桥接层（MCP Server + Career Profile + Skills）
├── platform-services/parse-sidecar/# 独立文档解析 Sidecar
└── infra/                          # Docker Compose / DB Init 脚本
```

> **依赖红线**：
> 1. `cpa-core` 与 `agent-cloud` **零直接相互 import**，仅通过 `cpa-core/agent_bridge/`（MCP / HTTP / 注入 `AgentProfile` 与 `Plugin`）协作；
> 2. 6 个业务域之间只能通过明确公开的 `service.py` / DTO 接口调用，禁止跨城直连对方 ORM Model 或私有文件；
> 3. 原 `backend/config/` 下的 Prompt、Skills、词典、Schema、问卷，**按归属迁回对应业务域的 `assets/` 目录**，不留在公共 `config_runtime`。

---

## 本机执行前准备（Windows / PowerShell + `mkg` 环境）

每次在本机跑命令前先执行 UTF-8 头部（遵循 `AGENTS.md`）：
```powershell
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = '1'
```

旧后端用 `mkg`（Python 3.10）；独立 Agent Cloud 要求 Python 3.11+，桥接时核实各自锁定环境。下列历史 `pytest` / 单元测试条目不再作为执行命令或验收标准：各阶段以前后端真实旅程、最终可见结果和权威状态重读为准。先用 `browser-use` CLI 探索，再由独立测试线程用 Playwright MCP 验收，不并行控制会话。不得在现用数据库执行迁移，不得代用正常账号或 Mock。没有安全真实入口则标 `not_run`。

---

## 分步执行清单（每次只做一个 Milestone，绿灯就 Commit）

### Milestone 0：先冻结基线，再清理确认为无用的代码

**M0 已完成**：用户确认后，`99187c95` 只删除下列 27 个文件（3954 行），无其他源码改动、无迁移、无现用库 DDL。用同一严格模式离线工厂重新导出，全部 257 条 `methods / path / endpoint` 逐行与冻结 TSV 一致，SHA-256 不变。新的独立 Testing Agent 对 `99187c95:5109` 与原 `cpa-xingtu@c4a420c:5194` 先用 browser-use 探索、再用 Playwright MCP 完成原旅程，结果 `passed`：匿名接口 401；真实 CSRF、登录、本人及首页接口 200；首页显示合成学生与学习进展；刷新期间实际重读同一 owner、`student` 角色及完整首页数据，且合成数据与删除前一致。除登录外无业务写请求，独立浏览器标签及专用配置均已回收。隔离 HTTP 环境、MySQL 和 Redis 交给 M1 继续使用，部署前仍须处理下述新库初始化缺陷。

**路由基线**：`feat/agent-cloud-os` 源码 `643679f1`，以 `mkg` 3.10.19 / Flask 3.1.3 实际构建应用，已冻结 [257 条路由](../archive/route_snapshot_before_refactor.txt)。格式为 `methods<TAB>path<TAB>endpoint`，UTF-8、LF 归一化 SHA-256 为 `15e70447afdd379522defcc50147abaabfecd29af93819c7ab2181a1c21c0f1b`。采集时不启动监听，进程内阻断出站，未向现用库发送 DDL。

**删除前浏览器基线 `passed`（独立 Testing Agent）**：`cpa-xingtu@c4a420c` 独立归档在 `127.0.0.1:5194` 以 HTTP 模式代理后端 `d8c2214a:5109`（与 `643679f1` 后端源码一致）。隔离库 `cpa_agent_m0_qa_c97ebf7a73de` 为 `0023_career_relation_projection`，三条触发器、唯一合成学生；Redis `:16479` 为任务专用进程。先用 browser-use CLI `0.1.13` 确认匿名跳转，再串行用独立 Playwright MCP 上下文验证：匿名到 `/login` 且 `me`、`dashboard` 均 401；真实 CSRF 与登录均 200，回到 `/app/dashboard`，可见「M0 合成学生」「学习进展」；刷新实际重发请求，`/api/auth/me` 本人身份与准入角色正确，`/api/home/dashboard` 完整合成状态与刷新前一致。未触发业务资料写入。首次隔离 Vite 误设 `/api` 前缀，产生 `/api/api/...` 404；按前端原配置只去掉额外前缀，原源码不改。CLI 专用配置及 MCP 测试标签已回收；暂保留隔离服务和夹具用于批准后的同旅程复验。

**已知部署阻塞，不属于本次候选删除**：直接用分支当前文件初始化新库时，`0001_legacy_schema_baseline` 拒绝 `init_mysql.sql`，因为 `f2422ccb` 将其修改为与固定 SHA-256 不匹配，LF 归一化也不能修复。隔离基线在迁移专用副本放回 `dee07f8a` 中与冻结哈希完全一致的原始 SQL 后，按原 Alembic 链走到 `0023`；原工作树与共享数据库配置未改，没有跳过校验或 `stamp`。这不能当成当前分支干净检出可启动空库的证据。

```text
backend/app/
├── __init__.py、api/、middleware/       [复用，不改路由或鉴权]
├── utils/、services/agent_runtime/     [已删除 10 个经确认候选]
└── models/、schemas/                   [已删除 17 个经确认候选]
docs/
├── architecture/backend-domain-refactor-plan.md [更新本计划]
└── archive/route_snapshot_before_refactor.txt     [新增冻结基线]
```

```mermaid
flowchart LR
  Browser[待验收：浏览器 HTTP 模式] --> Auth[真实登录与会话 Cookie]
  Auth --> Scope[认证 Principal / 本人 RequestScope]
  Scope --> Dashboard[学生首页读回本人资料]
  Dashboard --> Reload[刷新后维持同一身份与资料]
```

```mermaid
flowchart LR
  Inventory[M0：禁 dotenv 和出站的 mkg 进程] --> Factory[现有 Flask create_app]
  Factory --> Registry[实际 Blueprint 与鉴权路由]
  Registry --> Snapshot[冻结 methods / path / endpoint]
  Factory -.启动期 schema 初始化.-> Denied[出站阻断，不访问现用库]
  Proxy[待验收：Vite HTTP 同源代理] --> API[现有 Flask auth.py / home.py]
  API --> QA[版本匹配的隔离 MySQL 与合成学生，待核实]
```

1. **复测路由**：在 `backend/` 用 `mkg` 的一次性 `python -B` 进程，导入前清除继承的项目配置与服务凭据，设置 `PYTHON_DOTENV_DISABLED=1`、`CPA_DEMO_MODE=false`；用 `sys.addaudithook` 阻断 `socket.connect`、`socket.sendto` 和 `socket.getaddrinfo`，用 `logging.NullHandler` 避免写应用日志。实际调用 `from app import create_app`，对 `url_map.iter_rules()` 导出方法（排序后空格分隔）、路径、endpoint，按整行排序，与冻结 TSV 比较，不覆盖原件。禁止在默认配置下直接调用构造器，它会尝试建表。
2. **浏览器基线**：只使用版本匹配的隔离库、合成学生、HTTP 前端和对应后端。匿名访问学生首页应进登录；真实登录后可见本人首页，`/api/auth/me` 和受保护的 `/api/home/dashboard` 对应测试学生，刷新后再读仍然一致。记录准确运行版本、可见断言、权威重读；环境不就绪不代用日常库。
3. **实际删除清单（已获用户确认）**：删除前在 702 份后端/独立域 Python 文件中核对导入与公有符号，并搜索完整包路径。包外命中为文档或其他模块的同名符号；模型、Schema 存在包内依赖，两组整包处理。启用强密钥的离线工厂仍注册原 257 条路由，未加载候选。历史隔离记录未被当作授权；没有删除数据库表或数据。

   | 路径前缀 | 确切候选 |
   | --- | --- |
   | `backend/app/utils/` | `agent_loop_v2.py`、`event_sourcing.py`、`file_utils.py`、`mcp_adapter.py`、`plugin_system.py`、`session_queue.py`、`skill_normalizer.py`、`skill_system.py`、`state_management.py` |
   | `backend/app/services/agent_runtime/` | `agent_loop_integration.py` |
   | `backend/app/models/` | `__init__.py`、`account.py`、`admin_data.py`、`base.py`、`conversation.py`、`job.py`、`match.py`、`report.py`、`student.py`、`task.py` |
   | `backend/app/schemas/` | `__init__.py`、`agent.py`、`common.py`、`job.py`、`match.py`、`report.py`、`student.py` |
4. **完成核对**：批准范围与 Git 删除列表相同，路由快照完全一致，删除前后独立真实旅程均通过。M1 从此基线继续，不能把旧版本的浏览器结果转用于 M1 新代码。

---

### Milestone 1：斩断两个隐藏循环依赖（抽出 L0 `cpa_platform` 最小骨架）（~2 小时）
**目标**：解决老 `backend/` 里导致所有模块缠死在一起的两大元凶，**先不动任何业务代码逻辑**。

1. 新建 `packages/python/cpa_platform/`：
   - **`auth_context/`**：从 `backend/app/api/_helpers.py` 抽离 `Principal` 与 `RequestScope`（斩断 9 处 `tools/middleware -> api` 反向依赖），原 `_helpers.py` 保留 re-export 兼容；
   - **`jobs/`**：从 `backend/app/services/agent_runtime/media/jobs.py` 抽离共享 `celery_app`（斩断 7 个业务任务文件被迫依赖 `agent_runtime` 的循环），原文件保留 re-export；
   - **`config_runtime/`**：迁入 3 个纯通用引擎（`loader`、`prompt_loader`、`integration_loader`），不含任何业务 Prompt/词典/规则资产。
2. **验收**：路由与 M0 快照相同，真实浏览器登录、受保护首页及刷新重读通过，至少一条由迁移后的共享 Celery 入口承载的实际业务任务从入口到 worker 再到结果重读完成；核对受迁移影响的非 Agent 调用者不再引用旧入口。保持身份、配置加载、队列名和兼容路径，再本地提交。

---

### Milestone 2 ~ 7：按业务域逐个拆出（每次只拆 1 个域，由易到难）

> **兼容技巧**：老 `backend/tests/` 里有 191 个测试文件用 `monkeypatch`/`mock.patch` 写死了旧模块路径。每迁走一个模块，在原路径保留一个 3 行的薄 re-export（或在 `legacy_compat.py` 注册 `sys.modules` 别名），等 6 个域全部迁完并稳定后再统一清理旧路径，**保证每一步 284 个老测试零大面积报错**。

| Milestone | 目标业务域 | 主要迁入源码与归属资产 | 验收标准 |
|---|---|---|---|
| **M2** | **`identity`**（最轻，练手） | 登录鉴权、用户表/Profile API 与 Service | 路由快照一致 + 登录/鉴权 401 严格模式测试绿灯 |
| **M3** | **`document_intelligence`** | 简历/文档上传解析、`pipeline/entity_extractor`（更名归位）、原 `config/` 里的 `dictionary_loader` / `schema_loader` 与对应词典资产 | 上传/解析/抽取链路测试绿灯 + `config/` 不再混放文档词典 |
| **M4** | **`knowledge_graph`** | Neo4j 图谱构建、技能-岗位-课程关联、混合检索（`hybrid_retrieve`） | Docker Neo4j/MySQL 启动后 `test_hybrid_retrieve_explain.py` 绿灯 |
| **M5** | **`career_intelligence`** | 地域市场舆情分析、行业职业岗位分析、岗位探索 API/Service 与对应 Prompt 资产 | 对应探索类接口 + 单元测试绿灯 |
| **M6** | **`career_navigation`** | 职途导航核心（结构化职业报告、成长路径规划、AI 面试指导、陪伴/实战项目）+ 对应 Prompt/问卷资产 | 报告生成/读取/权限隔离测试绿灯 |
| **M7** | **`learning_growth`** | 能力自评、技能提升学习资源、成果/心仪岗位存档 | 成长与成果类接口 + 单元测试绿灯 |

每个域的标准目录模板（保持极简扁平，不套娃）：
```text
domains/<domain_name>/
├── api.py          # Flask Blueprint（或未来 FastAPI Router）
├── service.py      # 对外唯一业务门面（其他域只允许 import 这里）
├── models.py       # ORM / Pydantic DTO
├── repository.py   # DB/Neo4j/Redis 读写
└── assets/         # 仅属于本域的 prompts / rules / dictionaries / schemas
```

---

### Milestone 8：立 `agent_bridge/` 对接 `domains/agent-cloud/`，正式退役老 `agent_runtime/`（~半天）
**目标**：先核对锁定版 DeepSeek Harness 原生能力及 `domains/agent-cloud/` 实际复用边界，再接通职业业务，不另造已有的通用基础能力。下面的桥接布局是候选；新链路通过真实 E2E 前不退役老 `backend/app/services/agent_runtime/`。

1. 在 `domains/cpa-core/agent_bridge/` 中新建：
   - **`mcp_server.py`**：把 6 个业务域的核心只读/写能力（查简历抽取结果、检索岗位、查技能图谱、生成/读取职业报告、保存心仪岗位）暴露为标准 MCP Server；
   - **`career_profile.py`**：声明职业规划 Personal Agent 的 `AgentProfile`（系统人设、默认权限模式、挂载 `mcp_server`）；
   - **`skills/`**：沉淀垂直领域 `SKILL.md`（`resume-diagnosis`、`career-roadmap`、`mock-interview`、`job-market-analysis`），让 `agent-cloud` 按需渐进加载；
   - **`implicit_context.py`**：实现 `ImplicitContextProvider`，把前端当前页面（岗位详情/技能图谱/某份报告）注入 Agent。
2. 补齐 `cpa-core/tests/test_architecture_boundaries.py`（AST 架构守卫）：
   - 禁止 `cpa-core` 业务域直接 `import` `domains/agent-cloud` 内部模块；
   - 禁止跨业务域直连对方 `models.py` / `repository.py`；
   - 禁止 `packages/python/cpa_platform/` 反向引用任何业务域。
3. 确认前端/API 全部切到新链路后，将老 `backend/app/services/agent_runtime/` 归档退役。

---

## 本机拉取与日常开发建议

按 **M0 → M1 → M2 → … → M8** 顺序，每个 Milestone 一个活动 Goal，不并行改业务域。各 Goal 从已核对的实际入口、目录变动和验收场景开始，真实验收、本地提交后才结束并创建下一个。M0 已交付；M1 复用当前隔离环境和冻结证据，不将旧浏览器结果冒充新版本验收。
