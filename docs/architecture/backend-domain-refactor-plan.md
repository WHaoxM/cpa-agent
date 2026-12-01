# 老 `backend/` 按业务域渐进式重构执行计划（本机分步版）

> **核心原则**：拒绝“一口气大爆炸”，**按业务域逐个剥离、每拆一个域提交一个可回滚的绿灯 Commit**。
> [`domains/agent-cloud/`](../../domains/agent-cloud/) 是独立的通用运行时；历史记录不能证明它在本分支已通过真实产品链路或已具备替换资格。分域迁移将老 `backend/` 的职业业务和公共能力分别拆到 **`domains/cpa-core/`** 与 **`packages/python/cpa_platform/`**。Agent Cloud 接入与替换评估是独立的宿主集成工作，不计入业务域迁移成果。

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
│   └── cpa-core/                   # 6 个职业规划业务域
│       └── cpa_core/domains/
│           ├── identity/           # 域 1：账号、鉴权、用户档案
│           ├── document_intelligence/ # 域 2：简历/文档上传、解析、实体抽取
│           ├── knowledge_graph/    # 域 3：Neo4j 技能/岗位/课程图谱与混合检索
│           ├── career_intelligence/# 域 4：地域舆情分析、行业岗位分析、岗位探索
│           ├── career_navigation/  # 域 5：职途导航（结构化报告、路径规划、AI 面试、陪伴项目）
│           └── learning_growth/    # 域 6：能力自评、学习资源、成果/心仪岗位沉淀
├── backend/agent_cloud_integration/ # 宿主集成：CPA Profile、工具注册、回环传输和 Flask 适配
├── platform-services/parse-sidecar/# 独立文档解析 Sidecar
└── infra/                          # Docker Compose / DB Init 脚本
```

> **依赖红线**：
> 1. 依赖由宿主集成层 `backend/agent_cloud_integration/` 指向 `cpa-core` 的公开业务接口和 `agent-cloud` 的公开运行时接口；两者不相互依赖，也不反向依赖宿主集成层。业务域不放 Agent Cloud 配置、工具注册或运行时代码；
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
**M1 已验收**：实现提交 `4702d741`，从 M0 `0bed7743` 的真实隔离环境复验。只解耦共享机制，不迁业务域、不改业务授权、队列、配置资产或 Agent 运行时。`Principal`/`RequestScope` 与旧 `media.jobs:celery_app` 均为同一对象的兼容导出。

- **路由和打包布局**：源码与按镜像 COPY 路径重建的临时布局都实际初始化了 Flask，257 条路由与冻结表相同；后者也证实从 `platform-src` 加载共享包。BuildKit 检查等待无响应后中止，未构建或发布镜像。原空库初始化哈希阻塞与 M0 相同。
- **独立浏览器 `passed`**：先用 browser-use 0.1.13，后用 Playwright MCP 独立上下文；`cpa-xingtu@c4a420c:5194` → `4702d741:5109`。匿名进入登录，两个本人接口 401；真实 CSRF 与登录 200，显示合成学生及学习进展；刷新实读同一 owner/role 与完整首页结果。
- **实际 Celery 与 MySQL `passed`**：浏览器同源实际 DOCX POST 200，一次提交 `file_49215b0f7b604ccdb2d3f0d23c62e2ca`；任务 `cpa-media-ingest-file_49215b0f7b604ccdb2d3f0d23c62e2ca-1` 在 `app.services.job_runtime:celery_app` 的 `cpa.media` worker（本地 Celery 5.3.6）上确实收到并完成。事件按同一 ID `queued → ingesting → ready`；刷新后本人接口仍读到 `ready` 与预期文本。独立 MySQL 重读确认同一合成 owner、queue `cpa.media`、job `completed`、`full_text` 标记和 SHA-256 `a4d816b03e34e83a322269c5a482454b9e692017c280c7e64bf25f66fae278be`。仅用任务自己的合成资料，无 OCR/模型或现用库操作。
- **收尾**：浏览器、M1 专用 worker、合成 DOCX 与暂存目录、隔离库该文件和三个解析记录已回收。当前 HTTP、前端、合成登录账号及隔离库/Redis 为 M2 继续复用，不启动公共服务或推送。

```mermaid
flowchart LR
  B[真实 HTTP 前端] --> A[现有账号中间件与会话]
  A --> P[相同 Principal / RequestScope]
  P --> H[本人首页与刷新]
  P --> U[本人合成附件上传]
  U --> E[已持久化 queued 与现有任务载荷]
  E --> W[真实 worker 读取和解析]
  W --> R[本人接口重读结果及权威 MySQL 状态]
```

```mermaid
flowchart LR
  subgraph Existing[原依赖]
    Am[账号中间件] --> Ah[API helpers]
    Jm[七个非 Agent jobs 模块] --> Jold[Agent media jobs]
    C0[后端配置入口] --> Y0[原配置和 workspace]
  end
  subgraph Proposed[M1 依赖]
    A1[账号中间件与 API] --> Types[cpa_platform.auth_context]
    J1[主应用与各任务] --> Host[CPA job_runtime 任务组合]
    Host --> Factory[cpa_platform.jobs / 原生 Celery]
    Factory --> Redis[隔离 Redis]
    Redis --> Worker[原任务体，真实 worker]
    Worker --> DB[隔离 MySQL 结果]
    C1[原 config 适配入口] --> C2[cpa_platform.config_runtime]
    C1 --> Y1[原资产路径及配置覆盖]
  end
```

```text
packages/python/cpa_platform/                    [新增唯一公共源码，不含 CPA 资产]
├── auth_context.py                             [迁入不可变认证类型]
├── jobs.py                                     [迁入 Celery 传输默认值和创建机制]
└── config_runtime/{loader,prompt_loader,integration_loader}.py  [迁入通用加载]
backend/
├── _cpa_platform_path.py                        [新增源码路径接入，不改 mkg 安装]
├── app/{api/_helpers,middleware,services}        [修改引用，旧类型和任务入口保留]
├── app/services/job_runtime.py                  [新增 CPA 任务、队列和定时表的唯一组合]
├── config/{loader,prompt_loader,integration_loader}.py  [保留旧入口、路径和资产]
└── Dockerfile                                   [显式加入窄命名构建上下文]
```

1. 身份只迁 `Principal`、`RequestScope` 两个数据类型；Flask 当前 principal、owner 判断与 worker claim 验证留原位。对照 ADR-0003 与本机 DeepSeek Harness `ce7073d512`（MIT，`packages/core/session/src/index.ts`）的会话职责，星途 Flask 账号与 MySQL owner 不是 Harness 会话身份；本阶段不复制或替换其会话和 Agent 行为。
2. 公共 Celery 工厂接收宿主队列、import list 和 Beat 配置；由 `app.services.job_runtime` 创建单一实例，原 `media.jobs:celery_app` 保留别名和媒体任务。复用 [Celery imports 配置](https://docs.celeryq.dev/en/stable/userguide/configuration.html#imports)，不替换任务协议、序列化或 Redis transport。原主题名、任务载荷和旧 worker/Beat 启动路径不变。
3. 规则/Prompt/集成保持已有公开入口、工作区权限白名单、资产定位与 `.env`/YAML 优先级：平台实现通用机制，CPA 适配器继续拥有路径、业务规则类型和资产。容器仍以 `backend/` 为主上下文；从根目录构建 `docker buildx build --build-context cpa_platform_src=./packages/python -f backend/Dockerfile backend`，不把根目录凭据、模型或缓存纳入主构建上下文。旧正式 Compose 继续引用已验证镜像，不重启共享服务。
4. 验收：M0 路由清单逐项不变；实际浏览器严格登录、本人首页与刷新重读；同源真实 DOCX 附件经新共享 Celery 入口和 `cpa.media` 队列进入老任务体，记录同一 file/task ID、权威持久状态与本人接口重读。使用仅含文本的合成 DOCX（普通 `.txt` 走同步路径，不能证明队列），不依赖 OCR 或模型。不把部署镜像构建或 E2E 未验收项标为通过。

---

### Milestone 2 ~ 7：按业务域逐个拆出（每次只拆 1 个域，由易到难）

#### M2 · 身份域（已交付）

基线 `e89ab265`。M2 迁出 `auth` Blueprint 的平台账号功能及其身份服务；`/api/profile/student/...` 的简历、画像、职业资料和可选 `student_profile` 同步仍在旧域，仅将旧档案写入口的 `user_account` 读写委托给身份域。不改变已有路由、端点名称、响应、数据库列或授权；不做数据迁移。

**完成证据**（实现提交 `f88e4af9`）：离线真实应用启动比对全部 257 条 Flask 路由，冻结 SHA-256 不变；旧 Blueprint、`AccountUser` 和 Redis 登出适配器导入指向同一对象。按 Docker COPY 结构还原的临时布局也成功从两个窄目录加载平台包和身份域，未实际构建或部署镜像。

- **独立真人入口 E2E `passed`**：browser-use CLI 后串行 Playwright MCP；`cpa-xingtu@2212a11:5194 → f88e4af9:5109`，只用隔离 MySQL `0023`、Redis `:16479` 和单独合成学生。匿名 `/app/profile` 向登录页跳转，资料和本人接口 401；真实登录后显示本人档案。无 CSRF PATCH 返回 400 且初始签名、rev0 不变；真实表单保存 200，可见保存及回读提示；刷新实际 GET 回到相同账号、新签名和 rev1。
- **持久状态与回收**：隔离 MySQL 确认同一 owner、签名更新、rev1，其他资料和 `auth_epoch=0` 不变、没有学生画像绑定。随后用同一表单恢复初始签名，再刷新回读 rev2；且登出 200 后资料和本人接口均 401。隔离 HTTP Cookie 实测 HttpOnly、SameSite=Lax（仅本地 QA `Secure=false`）。主线程复核 MySQL 恢复状态后只回收 M2 合成账号与夹具；独立浏览器、旧 QA 前端及重复压缩包均已回收，保留当前隔离环境供 M3。没有运行现用库 DDL、修改真实账号或推送。

```mermaid
flowchart LR
  Browser[专用真实个人中心] --> Login[原登录、CSRF、Redis Cookie]
  Login --> Principal[数据库重载账号 → 同一 Principal]
  Principal --> Get[读本人档案和版本]
  Get --> Save[编辑合成签名并保存]
  Save --> MySQL[锁本人行、版本核对与提交]
  MySQL --> Reload[刷新重读同一 owner 和新签名]
```

```mermaid
flowchart LR
  subgraph Before[此前]
    H[backend Flask] --> A[app.api.auth 与中间件直接读写账号]
    P[学生资料旧入口] --> D0[MySQL account 行 + student_profile]
  end
  subgraph After[M2]
    H2[原 Flask 入口与兼容导出] --> API[cpa_core.domains.identity API 与运行接线]
    API --> FS[原生 Flask Login / Session / WTF / Limiter]
    FS --> R[隔离 Redis]
    API --> S[IdentityService，注入现有 MySQL client]
    S --> D[原 user_account / notification 表]
    P2[旧资料入口仍解析 RequestScope] --> S
    P2 --> L[只在旧域执行 student_profile 可选同步]
  end
```

```text
domains/cpa-core/cpa_core/domains/identity/ [新增唯一身份域]
├── api.py                                 [迁入原 Flask Blueprint 合约]
├── service.py                             [迁入账号/本人档案/通知数据操作]
├── runtime.py                             [迁入已有 Cookie、CSRF、角色与会话安装逻辑]
└── session.py                             [迁入现有 Redis 登出防复活适配]
backend/
├── _cpa_platform_path.py、Dockerfile       [加入身份源码与窄构建上下文]
├── app/api/auth.py、app/middleware/account_*.py [保留旧导入和应用接线]
├── app/services/account_session_schema.py [复用现有运维 CLI/只读就绪检查，无 DDL 改动]
└── app/api/profile.py                     [仅委托 legacy 账号行，不迁画像或学生资料]
```

- **复用边界**：继续使用锁定的 [Flask-Login 0.6.3](https://flask-login.readthedocs.io/en/0.6.3/)、[Flask-Session 0.8.0](https://flask-session.readthedocs.io/en/latest/security.html)、Flask-WTF 1.3.0、Flask-Limiter 4.1.1、argon2-cffi 25.1.0；保留现有 Redis SID 轮换、[CSRFProtect](https://flask-wtf.readthedocs.io/en/1.2.x/csrf/) 请求接入、MySQL `auth_epoch` 与 SQLAlchemy 原事务模式。锁定的 DeepSeek Harness `ce7073d512`（MIT，`packages/core/session/src/index.ts`）是 Agent 会话状态，不是平台人类身份；不替换或仿做任何 Harness 原生会话机制。
- **推进**：应用只组装 MySQL、全局 strict 与会话 schema 检查/运维函数；身份包不反向导入 `backend/app`。保留原 `auth.*` 端点名和相同故障关闭路径。Docker 追加 `--build-context cpa_core_src=./domains/cpa-core`，保持 `backend` 为主 context，不扩大资产边界。
- **验收**：路由冻结文本一致；M0/M1 使用的前端 `c4a420c` 个人中心只写本地缓存，改用独立前端归档 `2212a11` 的真实账户档案入口（不改前端源码）。隔离浏览器验证匿名 `/app/profile` 跳登录与账号档案 401、真实表单登录、本人档案读取和刷新；验证无 CSRF 的本人写被拒绝、页面保存合成签名成功、实际 MySQL owner/revision 与刷新读回一致；从真实入口恢复合成账号资料，仅回收本阶段专用环境。构建镜像与在线发布另有门槛。

> **兼容技巧**：老 `backend/tests/` 里有 191 个测试文件用 `monkeypatch`/`mock.patch` 写死了旧模块路径。每迁走一个模块，在原路径保留一个 3 行的薄 re-export（或在 `legacy_compat.py` 注册 `sys.modules` 别名），等 6 个域全部迁完并稳定后再统一清理旧路径，**保证每一步 284 个老测试零大面积报错**。

| Milestone | 目标业务域 | 主要迁入源码与归属资产 | 验收标准 |
|---|---|---|---|
| **M2** | **`identity`** | 登录鉴权、用户表/Profile API 与 Service | 257 条路由一致，独立真实登录、本人读写重读、CSRF 拒绝和登出见上文 |
| **M3** | **`document_intelligence`** | 文档解析、简历结构及证据、文档专属词典与冻结 schema | 真实上传、Celery、同一 owner 候选及刷新重读，不把解析完成冒充准确 |
| **M4** | **`knowledge_graph`** | Neo4j 公共/个人分区、岗位技能课程投影、混合检索 | 真实隔离图和数据库、页面与刷新重读；混合各来源分别记录 |
| **M5** | **`career_intelligence`** | 地域市场舆情分析、行业职业岗位分析、岗位探索 API/Service 与对应 Prompt 资产 | 真实职业探索入口、来源状态与结果刷新重读 |
| **M6** | **`career_navigation`** | 本人工作台、结构化报告、路径资料及本域 Prompt；面试/陪伴/实战按实际入口归属 | 对照真实职途导航和报告读回、来源/归属、冻结 257 路由 |
| **M7** | **`learning_growth`** | 技能自述题包与快照、学习资源及进度、个人成果和心仪岗位存档 | 真实页面保存、本人刷新重读、账号隔离、来源与冻结 257 路由 |

#### M3 · 文档智能域（已交付）

基线 `7790dd0a`。实际入口是职途导航 → `POST /api/profile/student/upload?async=1` → `pipeline_resume_dispatch` → `cpa.pipeline.resume`。`/api/pipeline/ext/parse/upload/resume` 是另一条入口，不能代替职途导航主旅程验收。保留 Flask 路由及 owner 检查、任务 outbox/lease/trace、确认和画像写入原位；只迁入文档算法、输入保存机制、候选结构和来源证据、专属加载器与资产。

**完成证据**（实现 `c4533990`）：离线真实 Flask 工厂生成的 257 条路由与原 TSV 完全一致。L0 与 DOCX 旧入口指向同一实现；被迁入的三份 YAML 和三份冻结 JSON 与原 Git blob 字节一致，跨域字典未迁移。宿主注入原提示词/规则、模型与链接函数，未更改已有解析算法、权限或任务契约。实际本地版本：PyMuPDF 1.24.14、Mammoth 1.12.0、python-docx 1.2.0、MinerU 3.0.7；这次只验收数字文本 PDF，不代替 OCR、扫描件或其他格式的验收。

- **真实浏览器 `passed`**：专用 browser-use CLI 匿名探索后串行 Playwright MCP，`cpa-xingtu@2212a11:5194 → c4533990:5109`。真实职途导航文件控件一次上传两页合成 PDF，`202` 返回 `task_18e8e881c35c`；页面可见合成学校、专业、项目与「已取得 2 / 2 页的文字证据」。刷新实际 GET 同一候选 `200`、无额外 POST，原文对照仍可读两页标记。
- **真实 worker 与持久结果 `passed`**：`cpa.pipeline.resume[cpa-resume-task_18e8e881c35c]` 实际执行一次，Celery 约 19 秒完成；隔离 MySQL `0023` 读到同一个 owner/task，16 条实际轨迹到 `candidate_saved`。PyMuPDF 取得 491 字符，实际 Qwen 完成结构和技能提及调用，三项提及有原文依据；候选结构验证通过，`needs_input`、`profile_ready=false`。页计数 2、observed `[1,2]`、missing `[]`、双标记；仍 `coverage=unverified`、`accuracy_verified=false`。隔离图谱未参与，链接 `unresolved/entity_linking_unavailable`，不把提及提取当作图谱实体匹配。没有确认简历或写入画像。
- **收尾**：专用浏览器、M3 worker、唯一合成账号、候选任务/dispatch、16 条轨迹、3 条事件及原始/上传副本均已回收。保留真实隔离 HTTP/MySQL/Redis 供 M4。未动现用库、未构建或发布镜像。

```mermaid
flowchart LR
  UI[职途导航真实文件选择与上传] --> Input[校验本人 / 保存合成文档]
  Input --> Intent[202 + 持久 task_id]
  Intent --> Parse[原 CPU/OCR 解析 → 正文/块/覆盖]
  Parse --> Shape[真实模型结构化 + 现有实体衔接]
  Shape --> Candidate[候选而非已确认画像]
  Candidate --> Refresh[刷新持久读取同一 owner/task/覆盖]
```

```mermaid
flowchart LR
  subgraph Keep[保留后端编排]
    Flask[原 profile Blueprint] --> Outbox[MySQL owner/outbox 与 trace]
    Outbox --> Queue[原 cpa.pipeline / Celery]
    Queue --> Worker[原 L0 任务体]
  end
  Worker --> Legacy[原解析与结构模块的薄兼容入口]
  Legacy --> Domain[document_intelligence 解析、结构、证据]
  Domain --> Parser[复用现行 MinerU/PyMuPDF/DOCX/TXT 适配]
  Domain --> Assets[域专属词典和冻结 schema]
  Legacy --> Ports[宿主传入原提示词/规则/模型及实体链接]
  Worker --> Result[原任务 MySQL 结果与 owner 读取]
```

```text
domains/cpa-core/cpa_core/domains/document_intelligence/
├── upload.py                  [迁入 owner 已授权后的白名单、原始文件持久化]
├── parsing/                   [迁入现行 L0 原文解析、PDF 能力/侧车、版面、DOCX/DOC]
├── extraction/                [迁入简历结构、技能/实体提及和证据组装]
├── {dictionary_loader,schema_loader}.py [迁入专属加载和缓存]
└── assets/{dictionaries,schemas}/       [迁入专属 YAML 与冻结 JSON，字节不改]
backend/
├── app/{pipeline/entity_extractor,utils}/ [旧解析、结构模块提供薄兼容]
├── config/{dictionary_loader,schema_loader}.py [保留旧调用和跨域共享词典]
└── app/{api/profile.py,services/pipeline_resume_jobs.py} [原授权与任务契约不变]
```

- **边界与复用**：沿用 `resume_agent_team` 的实际 Document → Structure → Entity → Evidence，不构建新的 Agent/Harness 通用设施。锁定 DeepSeek Harness `ce7073d512` 的原生文件工具处理的是 workspace 读取，本域负责星途候选简历加工和确认前证据；不接管该原生工具。遵照既有适配与版本锁，复用 [MinerU 输出契约](https://github.com/opendatalab/MinerU/blob/master/docs/en/reference/output_files.md)、[PyMuPDF 文本接口](https://pymupdf.readthedocs.io/en/latest/recipes-text.html) 和现有 Mammoth/python-docx，不升级、不替换解析逻辑。领域只纳入专属词典 `skill_extractor_lexicon`、`llm_skill_aux`、`entity_patterns` 和三份抽取 schema；图谱种子、岗位词典、跨域隐私词典及角色资产保持原位。
- **实施边界**：解析和专属资产先迁到无宿主反向依赖的包，再迁入结构化、实体提及和证据；实体链接服务及配置仍由宿主注入。只用真实隔离 QA 和合成资料，不擅自确认或生成后续画像。

#### M4 · 知识图谱域（已交付）

基线 `7926982f`。真实浏览器入口为课程体系图谱 `/app/student/course-system?role=…`，HTTP 模式只读 `/api/learning/course-system-graph`，不能用静态演示图。辅助检查使用同一真实登录会话的公共技能端点及 `/api/match/hybrid-candidates`；后者仍返回检索分，不改匹配分。旧 Flask 路由与账号/owner 解析不迁，角色课程实体继续由原 MySQL 源提供，岗位发布与对向量源的重新验证仍由原宿主注入。

**完成证据**（实现 `8fd39b5e`）：冻结 257 条 Flask 路由与基线完全一致，迁入的课程图种子与原 Git blob 字节一致。隔离 MySQL `0023` 核对 1 条合成职业、2 条技能、1 条课程；原投影入口以 `mysql_projection` 写入隔离 Neo4j Community 5.18.0。Neo4j 回读确认 `M4 Synthetic SQL -[:COVERS]-> M4 Synthetic Course: Data Validation`，关系为 `recommended`。

- **真实页面 `passed`**：用 browser-use CLI 0.1.13 在独立 Chrome 确认匿名跳登录，再用 Playwright MCP 独立会话验收 `cpa-xingtu@2212a11:5194 → 8fd39b5e:5109`。登录后，课程体系图谱显示合成岗位标题；点击「显示节点名称」看到两个合成技能，点击 SQL 节点后详情显示同名技能及推荐课程。刷新发出新的图谱 GET，重新点击复现同一课程。HTTP 结果与 MySQL/Neo4j 的技能、岗位和课程关系一致。
- **公开边界与混合召回 `passed`**：同一真实浏览器会话请求固定公开邻居端点，只得到一条带 `repo:public-skills:v1` 的 `PREREQUISITE`；实际在 Neo4j 中存在、带同一标记的 `PublicSkill:PersonalSkill` 混标对照未出现在结果中。带同源登录会话与 CSRF 的真实混合请求，返回 `candidate_kind=role`、`match_eligible=false`、`job_portrait_id=null`，未把职业推荐冒充发布岗位。MySQL 关键词和 Neo4j 图通道均为 `complete`，graph hop 回读同一课程；向量未配置，本次返回 `unavailable`，整体 `partial` 并提示重试，未声称向量召回通过。个人图投影与本人 Agent 工具的正向流程未回放。
- **收尾**：页面正常退出后返回登录页且本人身份请求 `401`。已回收本阶段专用浏览器、MySQL 合成账号及 4 条图谱输入、隔离 API 与 Neo4j 进程、数据库、配置和下载包；回读确认 M0 QA 基线账号仍在，保留 QA MySQL/Redis 和前端供后续阶段。未动日常数据、未构建或发布镜像。

```mermaid
flowchart LR
  Fixture[隔离 MySQL 角色/技能/课程] --> Projection[原岗位能力图构建]
  Projection --> Graph[隔离 Neo4j 角色与课程关系]
  User[真实课程体系图谱与刷新] --> Read[原学习 HTTP 入口]
  Read --> Graph
  User --> Hybrid[真实混合候选请求]
  Hybrid --> Catalog[MySQL 已验证候选/角色]
  Hybrid --> Graph
  Hybrid --> Coverage[分别报告关键词/图/向量的覆盖]
```

```mermaid
flowchart LR
  HTTP[原 Flask 及工具授权] --> Adapter[旧 services 兼容适配器]
  Adapter --> Domain[cpa_core.domains.knowledge_graph]
  Domain --> Public[固定 Cypher: 公共技能 provenance]
  Domain --> Personal[本人投影: owner/确认来源/revision]
  Domain --> Roles[课程、能力和角色投影]
  Domain --> Hybrid[来源核验、图 hop 和 RRF]
  Adapter --> Ports[宿主提供 Neo4j/MySQL、已发布目录、向量和嵌入]
  Public --> Neo[真 Neo4j]
  Personal --> Neo
  Roles --> Neo
```

```text
domains/cpa-core/cpa_core/domains/knowledge_graph/
├── ability_graph.py、public_skill_graph.py        [迁入原角色课程投影及公共模板]
├── personal_graph.py、graph_storage.py            [迁入本人投影及旧图存储实现]
├── hybrid_retrieve.py                             [迁入检索与来源核验；宿主注入数据]
└── assets/ability_course_graph.json               [迁入专用种子，内容不变]
backend/
├── app/services/{ability_graph_service,public_skill_graph,personal_graph,hybrid_retrieve}.py [旧入口与依赖组装]
├── app/pipeline/entity_extractor/graph_storage.py  [旧入口兼容]
└── app/api、脚本入口、容器打包                     [复用；不改授权、图数据库 schema 或业务 SQL]
```

- **复用**：延续 [ADR-0004](../adr/0004-graph-as-main-agent-capability.md)、公共分区及个人图的当前原生驱动 Cypher 参数、事务与来源边界，不开放任意查询或变更信任等级。对照 [Neo4j 5 参数文档](https://neo4j.com/docs/cypher-manual/5/syntax/parameters/) 与 [驱动事务](https://neo4j.com/docs/python-manual/current/transactions/)；Harness `ce7073d512`（MIT）文件/工具接线不变，本阶段只迁星途图谱业务实现。
- **验收**：不接入日常 Neo4j；在 D 盘 QA 目录下使用与默认部署同版的专用 Neo4j 5.18.0，仅 loopback 独立 Bolt 端口，隔离 MySQL/Redis 合成账号及图数据。真实页面须显示同一岗位、技能、课程和刷新后的结果；公共技能查询核对来源标记并排除私有/旧标签，混合候选检查真实 MySQL/Neo4j 结果和向量通道的诚实状态。无真实向量召回证据不记向量通过。冻结 257 条路由不变，关闭并回收阶段专用资产后再进入 M5。

#### M5 · 职业情报域（当前 Goal）

基线 `9004ba13`。在隔离真实 Flask 和 `cpa-xingtu@2212a11` 上用 browser-use CLI 确认：学生登录后默认进入 `/app/student/career-analysis`，由 `GET /api/career/landscape` 渲染职业舆图；点选合成方向后通过 `GET /api/career/insights/<role>` 看到「质量规则」，页面明确无可信薪资和地区排行；点击「把这个方向变成一次尝试」进入 `view=exploration`，请求本人 `GET /api/career/explorations`。旧运营市场字段仅有冷启动资料，无地区/时间/样本/审核四项权威证据；不能通过分域恢复薪资、需求、行业排行或伪造招聘。实际招聘入口继续用既有发布目录及撤回门禁。

**当前浏览器、状态和数据流**：

```mermaid
flowchart LR
  Vue[原职业舆图和地区选择] --> Read["原 landscape / insights / explore"]
  Read --> Catalog[MySQL 职业目录与 Redis 缓存]
  Read --> Market[结构可用；市场证据不足]
  Vue -->|本人明确点击| Explore[原探索工作区]
  Explore --> Scope[Flask Principal / CSRF]
  Scope --> Draft[MySQL 本人草稿、轮次与来源]
  Scope --> Outbox[原 Agent run + outbox]
  Outbox --> Worker[原 Celery worker 和配置的真实 provider]
  Worker --> Turn[原探索分析结果、证据及状态]
  Turn --> Explore
  Draft --> Explore
```

**目标处理链，不替换浏览器页面、工作器或 Harness**：

```mermaid
flowchart LR
  Flask[原 Flask endpoint 与授权] --> Wiring[宿主 services 适配]
  Wiring --> Core[cpa_core.domains.career_intelligence]
  Core --> Directory[职业和行业目录 / 区域市场门禁 / 兴趣关键词 / 方向推断]
  Core --> Exploration[本人探索事务、候选和来源投影、计划复盘领域规则]
  Core --> Analysis[分析证据协议、定位与专属提示词]
  Wiring --> Dependencies[注入原 MySQL / Redis / 图与向量 / 资源、计划和模型客户端]
  Runtime[原任务、outbox、worker 与运行时] --> Wiring
  Publication[原发布岗位渠道] --> Flask
```

**相对 M4 目录变更**：

```text
domains/cpa-core/cpa_core/domains/career_intelligence/    [新增可独立导入域]
├── catalogue.py                                        [从 career.py 迁入职业目录、查询与市场边界]
├── role_inference.py                                   [迁入方向推断，注入存储客户端]
├── exploration.py                                      [迁入本人探索业务和 SQL；外部能力由宿主注入]
├── positioning.py、analysis_policy.py                   [迁入探索定位、指令、结果校验和去重]
└── assets/prompts/                                      [迁入探索专属提示词，逐项核对运行文本]
backend/
├── app/api/{career,career_exploration,favorites}.py      [保留原入口；目录和市场卡改为转调]
├── app/services/{career_exploration,career_positioning,career_role_inference}.py
│                                                         [原入口兼容、连接真实依赖]
├── app/services/career_exploration_analysis.py           [保留 run/outbox/lease/真实读取与结果落库接线]
└── app/services/agent_runtime/student_task.py            [只改发布指纹所跟踪的探索实现文件]
cpa-xingtu/                                             [复用原版组件、样式、表单、路由；不改前端]
```

- **边界与顺序**：① 目录、地域市场门禁及方向推断先脱离 Flask；保持冷启动来源状态、当前缓存键、区分两类入口（兴趣短词与技能输入）和已发布岗位准入。② 迁探索读写与提示词；宿主继续负责本人认证、公共 JD 审核/发布、已确认简历读取、会话、计划、证据读取、模型与事务适配。③ 保留 Celery/outbox、原授权和任务版本门禁；发布指纹跟踪迁移后的真实文件及提示词，不能混跑新旧 API/worker 或让旧的在途任务绕过版本检查；未来上线须先处理在途任务并同步切换。Harness `ce7073d512`（MIT）不变，复用既有 [Celery 任务与重试](https://docs.celeryq.dev/en/stable/userguide/tasks.html) 和 [Pydantic 模型校验](https://docs.pydantic.dev/latest/concepts/models/) 能力，无新平台实现。
- **验收和未知**：在隔离 MySQL/Redis 和独立 Playwright MCP 从原舆图选方向，核对详情、明确的地区市场不可用、进入探索后比较两条目录方向并保存、刷新同一个 owner 草稿。真实 worker 与 provider 可用时从页面提交一条不带真实个人数据的分析，追踪同一个 run/turn、来源和结果，再刷新重读，不冒充经核验市场或学生能力结论。若依赖实际拒绝，核对同一权威任务及页面展示的状态，分别说明未完成的成功路径，不使用假模型或假结果。知识图谱、通用职业导航报告和学习中心不迁；预期无需 schema 迁移，冻结路由 257 不变。

**当前情况**（候选 `7a7622e7`）：Flask 实际路由 257 条逐行一致，7 段迁移后的提示词及组合分析指令与原 Python 文字一致。独立 CLI 与 Playwright MCP 已验收岗位舆图、市场字段未误用、两方向比较、同一草稿刷新（`exp_dc40fd621ff64523a11b59b7`，revision 1 → 3）；MySQL 回读确认同一 owner、无已发布岗位、无已确认简历、未创建尝试轮次。

首次真实浏览器分析 `turn_9e452c92165841768e5077c6` / `run_f5d532da4017487bb865b15a67556bad` 已持久绑定。同一 Celery 任务首次认领在 MySQL 检查点报 `1267`；依据[已有兼容记录](../guides/pipeline-event-journal.md)及[上游 #55](https://github.com/tjni/langgraph-checkpoint-mysql/issues/55)，只对隔离 QA 的 4 张新建检查点表调用现有 `align_checkpoint_collation`。未改运行时、日常库或业务表。原任务按真实 UTC 租约到期由原 outbox 恢复，真实读取三份资料并调用 Qwen，但校验拒绝，重读同一 turn 显示失败、保留消息且无计划。

第二条不同的合成自述（`run_fef03d419b83429bb43b6261b5005c6d` / `turn_3c92ae276cc9496481212edd`）的最小隔离诊断只记异常位置：真实首轮模型在 `comparisons` 项的对象字段门禁被拒，既有一次纠正又在顶层字段门禁被拒。页面刷新得到原失败而非假成功。参考[千问结构化输出说明](https://help.aliyun.com/en/model-studio/qwen-structured-output)（JSON Object 本身不约束字段），把两处精确对象契约写回业务提示词，纠正携带当前明确请求及对应字段要求；保留现有校验、来源边界、一次纠正和 provider。修正后须从正常页面重新验证成功与持久重读，目前未记通过。

**修正候选 `7297dabd` 仍未过分析成功门槛**：新的独立 Playwright 会话使用无探索历史的专用合成账号，从原入口新建 `exp_b98b11783efa4d5092e25bc1`，两次比较 PATCH 到 revision 3，唯一一次正常分析提交后持久绑定 `run_9f532fc3064a47069aaaf646b6b7679d` / `turn_ffda33c7783e4b2e8270061d`。无插桩 worker 一次认领，三项来源读取完成，两次真实 Qwen HTTP 200；MySQL 最终 `failed / terminal`（seq 13 step_failed、seq 14 run.failed，revision 4），没有报告结果或尝试轮次。页面仍有明确失败提示，原任务未重发。已证明不是 MySQL 准备、传输或 provider 连接问题；本次终态未定位到具体字段，不能把前次两处错误当作本次确定根因。下一步使用允许字段/类型与校验阶段的结构化诊断（不留模型原文或秘密），对照已锁定 provider 的真实结构化响应能力与现有 schema 构建器；不继续只改提示词、放松来源校验或加入第二套原生流程。M5 仍活动，不进入 M6。

刷新 GET 200 回读同一失败 turn、原消息、两方向及 `source=current`；没有额外分析 POST，退出 200 后会话为 401。已确认回收两位合成学生、两条目录、两份探索、3 个 run/turn/outbox、44 条运行事件、对应检查点/会话和 Redis 键、浏览器临时产物及专用 API/worker；保留隔离 QA 基线、已就绪检查点 schema 与前端，未动日常数据。下一次从新合成账号起步。

**结构诊断与修正**：`12beff22` 在同一有来源的浏览器场景中，首轮实际千问请求进入定位结构校验；结构化纠正因本地导入缺失报 `NameError`，未到 provider。修正导入的 `036905ef` 从另一空账号复验，两次千问 HTTP 均为 200；首轮由 Pydantic 拒绝定位字段，现有一次 JSON Schema 纠正仍漏顶层字段（`run_1af8b1bbf0a24925b394ac08affc2de2`，MySQL 终态和 UI 刷新均为 `failed`）。因此 `c54be6ed` 仅对真实结构化定位对象补空的展示槽，并从模型已提供的锚点构建缺省索引；不覆盖显式值、不补原文或模型结论，所有锚点仍用本人真实证据库验证。两轮失败后的数据和浏览器产物均已回收；最终浏览器成功链仍须验收。

**当前验收结论 `c54be6ed`**：新的独立 CLI + Playwright MCP 在实际 `2212a11:5194 → c54be6ed:5109` 再现职业舆图/不可核验市场状态、本人探索、比较两方向及刷新回读。唯一分析 `exp_92fd73fedf884769a2b144fd` / `run_e3ac8eaacc0d490da2a3b1a82fd1243e` / `turn_4e576f44be764051bb1670ec` 读完三项资料，两次真实千问 HTTP 200。首轮候选返回**未选择的方向**，纠正候选进入定位后仍**缺少原文锚点**；没有将这些非展示字段自动补齐。真实 MySQL 终态 `failed / terminal`、一次 publish/claim、14 条事件、`result=null`、无轮次；刷新 GET 200 原样读回，登出后 me 401。冻结 257 路由不变，M5 本轮三个合成账号/任务、检查点与 Redis、API/worker、浏览器和日志均清理；保留原隔离基线及检查点表结构。

**下一步**：停止继续补字段或调提示词；现用 `qwen-plus` 的请求 200 不保证角色枚举和原文锚点。核对同一模型、同一调用预算内能否复用[千问指定函数返回参数](https://www.alibabacloud.com/help/en/model-studio/qwen-function-calling)作为现有一次纠正的结构化输出，参数只作为候选数据、不注册可执行写工具，并用本人原始证据再次验证。若仍不满足，记录真实不支持或拒绝，不替模型补角色、锚点或结论；M5 保持活动，不提前启 M6。

#### M6 · 职途导航域（迁移已验收，保留上游限制）

代码基线 `e0646a12`；M5 的 Goal 已由用户清除，未验收，不回退或延续其模型修复。既有 Vue `2212a11` 的职途导航页面走本人工作台与已确认简历报告，职业报告页走已有报告及证据资料，路径页签使用公开且按版本绑定的路径来源。工作台不拥有简历抽取/确认、画像与自述的权威写入。AI 面试仅发现角色提示中的参考项，未发现独立 HTTP 实现；陪伴/实战由原探索、计划及学习资源接线承载，不重造任务系统，也不把属其他域的问卷改归本域。

现有用户和权威资料流：

```mermaid
flowchart LR
  Vue[现有职途导航与职业报告] --> HTTP[原 Flask / Principal]
  HTTP --> Workbench[本人工作台查询]
  HTTP --> Read[报告和路径的读入口]
  Workbench --> Verified[已确认简历 / 同版本个人结果]
  Verified --> Intent[原诊断任务与 worker]
  Intent --> Report[真实模型或明确缺失状态 / 报告原文与内容哈希]
  Read --> Report
  Read --> Path[公开路径、版本及引用资料]
```

目标仍是同一工作流和持久契约：

```mermaid
flowchart LR
  Hosts[原 Flask / 登记工具 / Celery] --> Adapters[原位置兼容适配]
  Adapters --> M6[cpa_core.career_navigation]
  M6 --> W[本人汇总与状态投影]
  M6 --> R[简历诊断、结构报告及同源回读]
  M6 --> P[公开路径事实与版本验证]
  Adapters --> A[原确认、岗位发布、模型、事务与存储]
  Registry[原 Prompt registry、tone 覆盖] --> Assets[迁入的专属文件]
```

```text
domains/cpa-core/cpa_core/domains/career_navigation/   [新增]
├── resume_diagnostic.py、resume_improvements.py      [迁入诊断、引用/建议、持久契约]
├── workbench.py、verified_report.py                  [迁入本人汇总与已验证证据报告]
├── pathway.py                                        [迁入公共路径资料契约，原图/索引投影复用]
└── assets/prompts/{report.resume_diagnostic.user,report.role_directions.user,report.summary.user}/
                                                       [仅迁注册资产；源文本与指纹必须一致]
backend/
├── app/services/                                    [原服务入口绑定报告和工作台依赖，L3 匹配不迁]
├── config/prompt_loader.py                           [只定位迁入文件，注册表与 workspace 路径不变]
└── app/api、job_runtime、Harness                      [复用，不改路由、权限、队列和原生实现]
packages/python/cpa_platform/config_runtime/prompt_loader.py
                                                       [仅提供 repo 路径解析接缝，保持默认行为]
```

- **实施顺序**：先锁定当前隔离运行与本人读路径，然后迁入报告/工作台，再迁入独立路径契约及本域资产。原 MySQL 表、任务认领与源 revision、模型版本/输出门禁、已发布岗位唯一真值均保留；不顺手升级数据或修改 L3 匹配、M5 探索及学习进度。
- **验收**：用隔离账号从真页面建立或读取真实来源，核对报告按原入口生成或按原规则明确未完成、报告 ID/来源/本人、刷新重读、另一个账号不能获得原账号报告，以及对应路径来源状态。原报告失败若在基线同样发生，只记录，不改提示词或报告准入追求过测。核对 prompt 内容/指纹与冻结路由，避免把静态检查当端到端；没有真实入口的能力不报告为已迁或通过。
- **已核对的迁移前行为**：在独立 loopback 前端和 `e0646a12` 后端，browser-use CLI 匿名进职途导航跳登录。合成账号真登录后实际请求 `GET /api/profile/student/workbench`，页面进入「简历导入」并提供「解析并核对简历」；同会话读取诊断报告返回 `409 / needs_input`，没有无来源报告。此证据只覆盖缺资料状态；提交迁移后还需独立验收报告来源与完整读链。
- **迁移提交与独立验收**：`ea1c2298` 保留 257 条方法/路由/endpoint 记录（SHA-256 `15e70447afdd379522defcc50147abaabfecd29af93819c7ab2181a1c21c0f1b`）、三个已注册 Prompt 的源文件和指纹。原 Vue `2212a11`、真实 Flask/MySQL/Redis/Celery 下，独立 browser-use CLI 与 Playwright MCP 串行验证匿名跳转、合成学生登录、空工作台及报告 `409 / needs_input`，与基线一致；真实退出后 `/api/auth/me` 为 401。
- **当前源码的新上传仍有上游阻塞**：实际页面只提交一次文本简历，`task_9258ddad3c56` 的文档读取和真实模型结构化完成；实体核验因 `public_skill_retrieval` 从旧 `public_skill_graph` 导入未由兼容入口导出的 `_public` 而失败。相关三个文件在 `e0646a12..ea1c2298` 无变动，基线已有同一不匹配。刷新仍读回同一 `failed`，未生成确认来源或报告。本阶段不修改 M4 图谱、模型或报告门禁。
- **确认与报告生成**：仅为建立可核对的 L0 输入，在隔离库用迁移前的 `7926982f` 原服务和真实模型解析一份独立合成简历，得到 `task_9f8f01610e8e` 的真实候选；未在旧端确认或生成报告。这不计为 M6 上传解析通过。随后用 `ea1c2298` 和原 Vue 登录、恢复该候选并按一次确认。真实 worker 创建 `R1 task_e2876bcd4c28a63767e5afba28111de6`，MySQL 只有一次认领和一份 `completed` 报告 `resume_0897516726cc9b7387b0d5f43214851f`（同 ID 重投递被 `already_claimed_or_terminal` 拒绝）。确认资料内容 SHA-256 `7980e782613fc7495495ff74aa89830650e66dfc868a3cd2d4ddc75f5dd9863d` 等于原上传文件，报告 SHA-256 `d4b1b50feff987e8691301f472662a45c038b37b975a94239c47d9aae3ab5f06` 与实际持久内容相符。九个章节、已确认来源和报告主体均已从权威记录核对；`quality_status=model_interpretation_unverified`，不代表模型结果准确或原文件已核真。
- **本人回访与他人隔离**：独立 Playwright MCP 在真实职途导航见到「你的经历与能力证据」及可回对合成简历的项目证据；首次报告 GET 200，刷新同任务后报告详情 GET 200、同一 report ID、确认任务、`analysisVersion=20` 和 `improvementsVersion=9`，未重新生成。另一合成学生独立登录后访问该报告只收到 404「当前简历报告不存在」，不泄露内容。普通职业报告列表为 200 空数组，未验证 L4 的正向产出；「后端开发路径」没有发布记录，真实页面和接口保持 `404 / pathway_not_found`，不把空库读路径当作公开数据验收。
- **收尾与重放**：使用隔离 MySQL/Redis、原前端 `2212a11` 和独立的真实 worker。用旧版 `7926982f` 只解析合成简历并退出；切回 M6 登录同一合成账号，从 `/app/student/career-navigation?task_id=<该账号的候选任务>` 恢复并确认一次，新报告自动出现；刷新并打开「简历诊断报告」，用另一合成账号仅验证已知测试报告的 404。此次旧源临时服务和候选服务已停，三个 M6 合成账号及其数据、两条同 ID 且 owner/参数相符的 QA 图谱待投递、专属浏览器和一次性源码/构建均已回收；不碰 M5 留存、不部署或推送。

#### M7 · 学习成长域（迁移已提交；用户已清除 Goal）

以 `03f369cd` 为基线。原 Vue `2212a11` 的「技能自评」走 `/app/exams` → `/api/career/assessment{,/questionnaire,/<student_id>}`，不是旧 `/api/pipeline/ext/exams`。原「技能提升」走 `/app/student/learning` → `/api/learning/courses{,/<id>}` 与 `/api/learning/learning/progress{,/<owner>}`；「心仪岗位」走 `/app/student/favorites` → `/api/saved-jobs`，由原岗位目录发布事实提供来源。已登录的隔离真页面回查到题包 200、本人未提交 404、课程/进度 200 空、心仪岗位和目标方向 200 空；隔离库当时无课程、章节或已审核岗位，不以空列表当正向验收。

```mermaid
flowchart LR
  Vue[原技能自评、学习中心、心仪岗位] --> Flask[原 Flask 与 RequestScope]
  Flask --> Old[career 路由、自述服务、learning 路由、收藏仓库]
  Old --> DB[MySQL 题包快照、课程、进度和收藏]
  Old --> Source[职业情报的发布版本与课程图谱]
  Plan[原行动计划与练习页面] --> Store[Agent 行动计划持久化与练习证据]
```

```mermaid
flowchart LR
  Vue[同一 Vue/页面] --> Flask[同一 endpoint、RequestScope 和响应]
  Flask --> Growth[learning_growth: 自述、课程进度、个人收藏]
  Plan[原计划交接和来源校验] --> Practice[learning_growth: 本人练习证据]
  Growth --> DB[同一 MySQL 权威行和事务]
  Practice --> DB
  Flask --> Graph[原课程体系图谱，不迁]
  Growth --> Source[原岗位发布快照校验，不迁]
```

```text
domains/cpa-core/cpa_core/domains/learning_growth/   [新增]
├── self_reflection.py、assets/self_reflection_questionnaire.json [迁入自述快照和原题包]
├── learning.py、course_catalog.py、assets/course_categories.json [迁入 MySQL 课程、章节、记录与显示标签]
├── archives.py                                      [迁入本人收藏/目标方向，继续核对原发布来源]
└── practice.py                                      [迁入本人提交证据，复用原计划和附件接线]
backend/
├── app/api/{career,learning,favorites}.py            [保留注册与鉴权，桥接原契约]
├── app/services/{self_reflection,course_catalog}.py  [薄兼容，不保留旧题包副本]
├── app/repositories/favorites_repo.py                [接原数据库与发布策略；市场数据读取留宿主]
└── app/services/agent_runtime/action_plan_store.py   [保留计划状态、来源、schema 和附件权威边界]
```

- **实施与边界**：先迁题包与快照，再迁目录、章节进度和学习报告的业务实现，最后迁 owner 归档规则及本人练习证据，不改原 UI、不改 MySQL schema/事务或 Neo4j 图谱投影。课程展示标签不是公共技能词典。已发布岗位的事实、审核、市场和版本策略仍由相应来源模块提供；收藏拥有的是本人保存记录。原通用计划/文件、画像、旧测评推荐仍由原入口接续，不新建 Agent 或另一个结果体系。
- **验收**：端到端只用原真实页面和隔离合成数据。保存一次自述、刷新同一 owner 的题包版本/答案摘要（含明确未知选项）；从可追溯合成课程完成章节标记、刷新/重新进入读回同一章节，检查权威进度，打开材料不代替保存。用另一合成学生验证不能读取前一位的私有结果；按原发布输入验岗位收藏的本人回读，练习证据依赖真实已有计划入口，缺前置如实记未覆盖，不直接造成果冒充流程。路由冻结 257，题包、标签资产字节不变，不运行单元或 mock 用例。只清理本轮脚手架和合成数据。
- **代码回查**：隔离 Flask 工厂生成的 257 条 method/path/endpoint 逐条与冻结表一致（SHA-256 `15e70447afdd379522defcc50147abaabfecd29af93819c7ab2181a1c21c0f1b`）。题包与分类资产的 Git blob 未变；真实注册读取到 `reflection-v1-88eac1a578317ed9`。这些不是页面写入验收。
- **真实页面写入和权威回访**：后端 `9d4bded8`、原 Vue `2212a11`、strict Flask、隔离 MySQL/Redis，无 mock/单元测试。Playwright MCP 的独立上下文在「技能自评」选择 Python 后端工程师，按真实 12 题仅提交一次（含 1 个「暂时无法判断」）；刷新仍见本人原回答，MySQL 唯一记录 `asm_65ab730277894f1b886ffc6f57123cb8`、版本 `reflection-v1-88eac1a578317ed9`、摘要 `fe05da586e463720776b9994d3bc7d0da7376c458c6b64908481c143a1f528b3` 与接口一致。「技能提升」用隔离课程 `m7_isolated_course_9d4bded8` 真实打开详情，只标记第 1 章一次，`0/2 → 1/2`；刷新仍为「本人已标记已学」，MySQL 校验课程/章节/本人关联、`progress=100` 和 `completed=1`，第 2 章未写入。
- **心仪岗位、练习及隔离**：原发布服务从 loopback 原文发布 `m7-fixture-v1` 的合成岗位；真实岗位目录收藏一次，心仪岗位刷新仍为记录 `1`/同版本/`current`，招聘状态保持 `unknown`，MySQL 发布摘要与固化内容相符。真实页面移除后再次刷新为空，无收藏记录。用原计划存储准备一份**来源有意不可用**的隔离历史计划作为页面输入，不写练习成果；浏览器从学习中心实际 `PUT` 一次并刷新同一 `art_3be564e7333144a1b699`，显示「学生自述（未核验）」及原摘要，MySQL 只有本人练习记录，步骤仍为 0/3。未验报告/模型生成计划或有附件的练习链。另一个合成账号的收藏与课程进度为空、自评没有记录；它读取原账号的自评/进度是 403、练习成果是 404，无内容泄露。
- **未完成的门槛**：本机 browser-use CLI `0.1.13` 已确认安装，但宿主拒绝启动本轮专用浏览器，未完成 CLI 探索步骤；上述结论只来自独立 Playwright MCP 和权威 MySQL。候选/旧版隔离服务已停，两个合成账号、业务输入和结果及 8 个精确归属的 Redis 会话已回收；宿主另外拒绝删除 `output/agent-cloud-m0-qa/m7-runtime`，仅留本轮日志和 Vite 缓存，未尝试绕过。M7 Goal 已由用户清除，不把本段记成全部验收。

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

### Milestone 8：Agent Cloud 宿主集成与旧运行时退役评估（当前 Goal，非业务域迁移）

基线 `c771859c`。原 Vue `2212a11` 的 `/app/student/ai-assistant` 仍走 Flask 的 `/api/agent/chat`、会话历史和 `/api/agent/runs` 等入口；持久任务用 Celery 与 MySQL 事件游标。原业务资源也被 Ask、附件准备、报告与行动计划直接消费。逐条核对消费者实际走到新运行时前，不删旧目录。

**边界**：本里程碑是宿主接线与运行时评估，不是业务域迁移。`domains/agent-cloud` 保持通用，不引入 CPA；CPA 的 Profile/工具注册、回环传输和 Flask 适配放到 `backend/agent_cloud_integration`。业务域只提供原有数据读取，不依赖 Agent Cloud、候选配置或工具注册。不得以 Agent Cloud 试点代替业务域改造。

```mermaid
flowchart LR
  Vue[原星途 Agent] --> Flask[Flask Session / RequestScope]
  Flask --> Legacy[旧聊天、工作器、历史、任务事件]
  Legacy --> Read[career:// 业务目录和资料读取]
  Read --> Data[原有 owner-bound MySQL 或业务来源]
```

```mermaid
flowchart LR
  Vue[原星途 Agent] --> Flask[原认证、路由及统一对外契约]
  Flask --> Edge[宿主集成：显式选定的回环接线]
  Edge --> Runtime[AgentCloudRuntime / 既有原生能力]
  Runtime --> Tool[宿主集成：已注册的只读工具]
  Flask --> Old[兼容期原入口和在途任务]
  Tool --> Read[业务域：本人资料读取]
  Old --> Read
  Read --> Data[原数据权威，不复制、不扩大权限]
```

**接线前提**：本机锁定 DeepSeek Harness `ce7073d51254c26cd63b22a60835b8f948deb447` 的 LICENSE 为 MIT，`packages/core/session/src/index.ts` 是原生会话出口；按 `domains/agent-cloud/UPSTREAM_PROVENANCE.md` 区分 TypeScript 原生与本仓 Python 适配。后者 `pyproject.toml` 要求 Python ≥3.11，现有 Flask 用 `mkg` 3.10；不直接跨运行时 import。其公开 `AgentCloudRuntime.create(profiles, plugins, ...)`、`AgentProfile` 和 `ToolContext.actor` 是可复用接线，SSE/事件历史保留原生，不仿造流。现有 FastAPI 直接信任 `X-Actor-*`，仅可由隔离可信上游注入，不能直接接给浏览器。现有 `MCPGateway` 的长连接只向资源端转发 URI 或工具参数；不能把共享连接、模型参数或资源别名当成学生身份。

```text
domains/cpa-core/cpa_core/career_resources/
├── resources.py [业务资料目录和只读分派；不依赖宿主与运行时]
└── learning_records.py [本人学习进度、章节来源、版本和分页]
backend/agent_cloud_integration/
├── __main__.py [独立 Python 3.11 启动、私有绑定、MySQL 只读事务]
├── flask_ask.py [原认证下选择显式 Ask 引用、投影工具卡与结果]
├── transport.py [受信回环调用端及原生 Ask/事件回读的私有入口]
├── text_attachment.py [原生只读工具；分页读当前回合的脱敏文本快照，不保存附件]
├── resume_report.py [原生只读工具；限本轮显式报告的状态、缺失章节与原限制]
├── task_worker.py [受 MySQL 认领约束的任务步骤委托及用量回执]
├── task_step_budget.py [宿主注入原生 ModelProvider；调用前检查、一次请求]
└── learning_sidecar.py [Python 3.11 组合原生 Profile、ToolRegistry 和 ToolContext.actor]
backend/app/
├── api/agent.py [原 JSON/SSE Ask 入口接线，复用旧会话租约、授权、幂等和持久化]
└── services/
    ├── agent_runtime/
    │   ├── resource_catalog.py [Flask 业务读取接线，保留旧导入和所有源读取器]
    │   └── personal_resources.py、tool_egress.py [委托同一学习记录读取器与脱敏规则]
    └── tools/career_data_read.py [原工具及策略，无候选接线]
packages/python/cpa_platform/redaction.py [原文本脱敏规则原样下移，供两套进程共用]
packages/python/cpa_platform/model_input_estimate.py [两套进程共用原保守文本估算]
domains/agent-cloud/ [通用运行时，保持零 CPA 依赖]
```

1. **切片 A**：迁出 Agent 的只读目录与 `career://` 分派；身份继续由原宿主和域服务约束。实际 Vue/Flask 原入口对照、冻结 257 路由，不改前端请求、不新增可访问端点。
2. **切片 B**：通过可信 actor 注入在隔离环境完成一次真实认证的职业资料问答：工具读实际本人资料、原生事件可回访、另一学生不能读。若采用原生 MCP，须先证明连接或请求与本人授权绑定；不能为了接入退化多租户边界，不能用旧结果或假模型。CLI 探索与 Playwright MCP 串行。
3. **切片 C**：逐一核对原会话与任务、事件、附件、确认/审批、幂等、在途任务和其他旧导入消费者。记录源版本与可回退安排；通过正常真实页面和重进核对后方可退役。未查到真实入口的能力不造演示；未验证的兼容/存储映射不声称完成。

**切片 A 实施状态**：`career_resources/resources.py` 承接目录归并与只读分派，Flask 接线仍注入原 5 个目录来源及原读取器；入口名、owner 参数、分页选择和原失败语义不变。真实隔离 Flask 工厂生成的全部 257 条 method/path/endpoint 与冻结表逐条相同（SHA-256 `15e70447afdd379522defcc50147abaabfecd29af93819c7ab2181a1c21c0f1b`），不是页面或新运行时验收。A 不接入候选运行时、MCP 端点或改默认路由。

**切片 B 已有证据**：原 Flask strict 会话通过 CSRF、真实账号登录及 `/api/auth/me` 确认两个独立合成学生；实际 `POST /api/learning/learning/progress` 只写本人。本机独立 Python 3.11 环境按仓内依赖范围安装 MCP 2.3.0，并复用 `AgentCloudRuntime.create`、原生 Profile 与工具注册；工具从 `ToolContext.actor` 取当前账号，拒绝在模型参数传 owner。候选只接本人学习进度，Flask 原消费者同用 `learning_records.py`，保留课程/章节来源、版本、分页与原脱敏。实际 Qwen `qwen-plus` 调用工具获得 `recorded`，回答了此次合成章节标记「北窗-27」。原生 `run_turn_stream` 产生 37 个事件（包含工具开始/完成、消息增量、回合完成）；重开 SQLite 读取同一 `thr_6413d106bd7c4b31` / `trn_4035b5c8a0d14c6f`，核对 ID/顺序、完成状态和回复，另一个真实认证账号读不到 thread 或 turn。MySQL 确认本人进度记录 `2`、课程 `m8_learning_fixture_mx3katb3` 的章节 `3`、进度 100、完成标记 1；旧读取也返回 `course_and_chapter_found`。候选结果不是之前业务记录或假模型。257 条冻结路由及摘要再次一致。

**切片 B：可信 Flask 接线和真实 UI**。仅在本机隔离部署按服务端选定已认证学生启用：在导入 Flask 配置前设置 `CPA_AGENT_CLOUD_LEARNING_STUDENT`、`CPA_AGENT_CLOUD_LEARNING_ORIGIN`（`http://127.0.0.1:<port>`）、`CPA_AGENT_CLOUD_LEARNING_TOKEN`（32 字节随机值编码，不复用模型凭证）、`CPA_SESSION_TURN_LOCK_MODE=redis_required`。Python 3.11 从宿主集成包装配 `learning_sidecar.create_learning_progress_runtime` 与 `transport.create_private_cloud_edge`，注入原业务读取，不导入 Flask；服务仅绑定 `127.0.0.1`，不信反向代理转发头。原 Ask 明确引用一个本人学习进度，才在原 Flask owner/会话租约/资料核验后呼叫候选；其他账号、Ask 未引用该资料、任务模式或附件仍走原入口，未设置名单时关闭候选。B 先验收 JSON，C 再覆盖相同范围的 SSE。运行时从服务端身份派生 actor，模型与浏览器均不能指定 owner；不得拿公共反向代理直接接候选 edge。跨进程失败不双发、不偷偷退到旧引擎。旧会话严格保存候选 thread 绑定，不公开、不入提示词。工具卡取真实完成事件及安全的来源/覆盖；遗漏数据页或版本不一致为 partial，而非把流畅回复算作核验完成。

**候选进程启动（本机隔离）**：在独立 Python 3.11 环境提供现有 `domains/agent-cloud`、SQLAlchemy 2.x 和 PyMySQL 1.x，从 `backend/` 运行 `python -B -m agent_cloud_integration`。除与 Flask 共用回环 origin 和内部 token 外，候选进程需显式设置 `CPA_AGENT_CLOUD_LEARNING_DATA_DIR`（专属绝对路径）、`CPA_AGENT_CLOUD_LEARNING_DB_URL`（`mysql+pymysql`，不复用 Flask 整套环境）以及 `AGENT_LLM_API_KEY`、`AGENT_LLM_BASE_URL`、`AGENT_LLM_MODEL`。候选数据库账号只授予 `learning_progress`、`course`、`chapter` 的 SELECT；适配器额外以 MySQL 只读事务调用既有读取器。启动命令不读取项目 `.env` 或回退到日常库，不加载外部 MCP。单独关闭候选进程前先撤销 Flask 试点名单/重载 Flask；不迁移存储，不改默认 Agent。

- **可重放 UI**：原 Vue `2212a11` + 本机隔离 Flask + Python 3.11 Agent Cloud。登录专属合成学生，从 `/app/student/learning?course_id=<测试课程>` 的原 UI 标记「松柏-42」一次，进度接口 200，MySQL 对应章 `4` 唯一记录进度 100。用现有深链接 `/app/student/ai-assistant?interaction_mode=ask&resource_uri=career%3A%2F%2Fme%2Flearning-progress` 打开原页面并引用后提交。真实 Qwen 返回该章，原 UI 看到回复及 `career_learning_progress` 工具卡；刷新原会话历史仍为同一回合。重启 Flask 后按同一 session 重开页面、重新引用再问一次，得到同一个候选线程里的新回合，刷新仍能读回两个回合。
- **权威与权限**：MySQL 的 `session_ac41c2031031` 对应两个助手回复 `trn_d85884fd2f6e4dea`、`trn_be3e5c1a1cb848f9`；SQLite 同一 `thr_4366a408740b4e4b` 持有两个 completed 回合。第一次通过受信的原生事件读取重放 30 条原生记录，两个工具完成，明细覆盖 1/1 且来源版本匹配，未将原会话 JSON 工具卡伪装成 SSE。另一真实浏览器账号既看不到会话，直读原会话/进度亦为 403，自身进度空；私有原生端无服务凭证 401、可信上游代表另一个主体读取同一 thread/events 为 404。257 条冻结路由逐条一致。
- **切片 C：旧 SSE 接线与跨传输幂等**。受信候选在 Flask 请求上下文内按原规则选定，延迟 SSE 生成器只拿服务端绑定的客户端，绝不从浏览器取得 owner。原 `POST /api/agent/chat/stream` 保留 `: connected`、原事件名/编号、结算后回放与 `[DONE]`；没有假冒实时 token。只对与 JSON 相同的已选学生、明确引用本人学习进度的 Ask 启用，其他 SSE 请求仍旧运行。候选使用老 Flask 已准入且由 owner/session 定域的 key 摘要；不透传客户端原始键，不绕开 MySQL 准入、租约、不双发。连接后的候选错误以原 SSE 错误帧返回，无自动切换旧模型。
- **SSE 实证**：独立 Playwright MCP 真登录，从原学习 UI 标记新的合成章节「云杉-53」。从同一个已认证浏览器调用既有 SSE API（原 Vue `2212a11` 发送按钮仍只用 JSON，未改前端）。新 Qwen 回合 `trn_a868b5f6fb544797` 返回章节和工具完成，SSE 顺序是 `turn_start → tool_done → 2×reply_delta → turn_done`。同键跨 JSON 以及 SSE 重读都返回 `Idempotency-Replayed: true`、同回合、结构一致的事件 1–5；只有 JSON 字段序列化顺序可以不同。同键修改输入返回 409 `IDEMPOTENCY_KEY_CONFLICT`。刷新原 AI 助手会话仍显示该结果；另一真实账号读取/提交该 owner 会话均 403，无内容。MySQL `session_58aa592f7bc0` 只有一对消息和一笔 completed ledger，SQLite `thr_0c0b13ab825b4ebf` 只有一轮且绑定同一 key 摘要，私有端重放 30 条原生事件含一次工具完成。257 条冻结路由及摘要不变。

- **接线归位后复验**：原 Vue 从本人学习页标记新合成章节 7「银杏-86」，以原 AI 助手发送按钮提交一次显式引用 Ask。真实 Qwen 返回该章、候选引擎和工具完成，刷新后页面保留答复；本人历史 200，另一合成学生历史 403 且无正文。MySQL `session_63849783c85c` 共有两条消息和唯一本人学习记录；Redis 会话绑定候选 `thr_42cff856eb5f49ef`；SQLite 回合 `trn_fe51a17dfd9147b3` 已完成，重开数据库核对 29 条连续原生事件（含工具开始/完成和回合完成）。Flask 257 条冻结路由逐条相同。本轮复验 JSON UI；SSE 同键重放的证据是上面的历史验证。
- **独立启动命令复验**：使用上述模块命令启动候选（`127.0.0.1:5116`），而非临时数据库适配脚本。原 Vue 标记章节 8「白桦-97」，真实 Qwen Ask 返回本人章节和工具完成，刷新同会话读回；MySQL 有本人进度及两条消息，Redis 绑定 `thr_7310f7e287464ea9`，SQLite 回合 `trn_135057f12ecd41c0` 保存 35 条原生事件。实际进程启动验证非回环、无内部凭证、继承外部 MCP 三种配置均退出且不监听。隔离 QA 使用既有测试数据库账号，由适配器以只读事务读取，未验证新建生产最小权限账号。257 路由不变；本轮隔离数据已从 MySQL、Redis、SQLite 回收，未部署。

**切片 C：持久任务评估**。`6cd7365b` 的试接线没有实证到达工具，而且位置跨进业务工具。当前撤回该试接线和对应的私有 HTTP 路径，`career_data_read` 恢复原读取；MySQL/Celery 继续负责派发、认领、状态、事件、预算和恢复。若继续评估原生能力，接线留在宿主，不让业务工具识别候选运行时。

- **已观察的持久任务轨迹**：隔离原 Vue `2212a11` + Flask `:5115` + Agent Cloud `:5116` + 真实 MySQL/Redis、Celery `cpa.agent.m8.task.qa`（无 Beat）和 Qwen `qwen-plus`。合成学生在原学习页标记章节 6「雪松-64」进度 100；从同一已认证浏览器用既有 `/api/agent/session/create`、`POST /api/agent/runs` 提交一次 `interaction_mode=agent`（不是 Vue 任务发送按钮）。返回 201、`queued`，真实 worker 认领 `run_ed9ce619dc2a4633ab3c5ef3c6cf72c7` 并完成一次规划模型调用，共 1,654 实际 token；执行步骤预检估算输入 16,243、预留输出 2,048，超过单步上限 16,000，先于工具返回 `turn_token_cap_exceeded`，最终 `partial` / `task_budget_exhausted`。实际工具调用 0 次，候选私有入口未收到调用；没有调高预算，也没有以旁路结果替代。
- **此学习资料 run 的重读**：原账号读同一 run 和 `events?after_seq=0&limit=30` 均 200，连续 8 条持久事件从 `run.submitted` 到 `run.partial`，派发为 `terminal`；另一合成账号对同两条原接口均 404，无资料。257 条 Flask 路由冻结表逐条一致。这一路径未回注原生工具结果；下方的任务控制评估使用另一条原产品路径，不凑用量、不替代此处未通过的验收。未经确认，不改业务模式、提示词上下文或预算。

**切片 C：原任务控制与保存实证（对照版本 `e1cb2cf3`）**。这不是上一个学习资料任务的重试：从原 Vue `2212a11` 开启已有 `VITE_TASK_COMPANION=true`，登录新合成学生，在 AI 助手「自动处理」发送明确不读取资料/附件/历史、不联网的通用自习任务。隔离 Flask/MySQL/Redis 和真实 Celery 队列 `cpa.agent.m8.control.qa`，没有启用 Agent Cloud 候选。

- **同一任务暂停和恢复**：原发送按钮提交 `student-task`，返回 201 / `queued`；从任务面板点「暂停任务」，MySQL 状态 `paused`。刷新同一会话并展开同一卡片可恢复控制。worker 此时收到已发布的消息并拒绝执行（`duplicate_or_not_eligible`）。向恢复接口提供不是当前第 1 版的修订号返回 409；面板以第 1 版点击「恢复任务」，回到同一 run 的 `queued`。即时派发这次停在 `pending`，未启 Beat；待到期后只对该 run 调用既有派发器，worker 第二次取得消息时才认领执行。真实 Qwen `qwen-plus` 返回「靛蓝休息」，该次模型调用记录 2,095 token；刷新仍显示结果。尚未验收运行中安全点、worker 崩溃接管或 Beat 自动恢复。
- **保存审批的权威结果**：模型完成时 MySQL 确认回执和成果均为 0。实时事件卡先显示已完成但没给出保存按钮；点击现有「重新读取」取回带摘要的计划快照后才显示「确认保存计划第 1 版」。用户点击后，`POST /save` 以 `contract_revision=1`、`plan_version=1` 返回已核验回执，刷新后选「读取此版本」显示核验正文。MySQL 仅一条同 owner 的确认、一份 `agent_run_plan` 成果，计划/回执摘要一致（`3858e315651a77e8c9446e9ee678b9bc8fa19bfb1f2a17e507a17ec80f45b284`）；`run_663cd5ae656c4b379583b5b7b52186b0` 持久事件序号 1–13，含 `run.paused`、`run.resumed`、`run.completed`、`run.artifact_save_confirmed` 和 `run.artifact_saved`。第二账号访问 run、事件和计划版本均 404，无正文。原 257 条路由逐条一致；隔离 run、检查点、成果、账号、Redis 会话/任务结果和队列已回收。
- **消除保存前的额外重读**：原事件页能报告 `completed`，但没有既有保存控件依赖的 `current_plan`。现在在同一 owner-bound 读事务内，只有返回新事件且已追到 `completed` 的最新一页才附带现有计划快照；较早分页、空页和在途任务不加载该快照。未改保存授权或业务域。用原 Vue、隔离队列 `cpa.agent.m8.controlfix.qa` 和真实 Qwen 新建 `run_be33126eceb44242ad46976ca11c4059`，页面显示「琥珀回顾」及「确认保存计划第 1 版」，没点「重新读取」；事件与 run 详情的计划摘要一致。点击前确认/成果为 0，点击后唯一确认和成果与摘要一致，刷新读回同一版本；事件序号 1–11 连续。另一合成账号直读 run、带新计划快照的事件页和计划接口均 404。257 条路由逐条一致，测试数据和队列已清；本轮不修改或复验暂停后即时派发与 Beat。
- **原生接口不是同一授权**：Agent Cloud 的 `/v1/turns/{turn_id}/approval` 恢复的是 actor 下的工具调用审批，SQLite 记录 approval、thread、turn、call、工具参数与恢复状态；`/input` 处理该会话的用户补充，`/v1/schedules/{job_id}/resume` 恢复定时触发。它们都不等同于现网的 MySQL run 认领、任务契约修订或对确切计划摘要的 `artifact.save`。当前宿主回环入口也未开放这些原生路径。任何候选接线只能让 Agent Cloud 执行经宿主授权且可对账的步骤，恢复和写入授权仍由宿主原契约决定；没有该契约的同等替换，不能用原生审批模拟“计划已保存”或安全退役旧执行器。
- **运行中暂停的真实断点（基线 `39a6879c`）**：原 Vue「自动处理」提交新合成任务 `run_7ae209a9cfb14b8ebeab407b7949d4b3`。在实际 Celery 已认领且为 `planning` 时，从同一已认证浏览器发原暂停请求；服务端先返回 `pause_requested`，再保存计划第 1 版并进入 `paused`。刷新同会话手动点「恢复任务」，请求通过且直接派发，第二次认领后却停在 `planned/claimed`；MySQL 只存到事件 8，worker 明确报 `LangGraph checkpoint ended before MySQL run terminal state`。这次不是延迟派发或模型慢，而是同契约复用了已走到 END 的驱动检查点。
- **检查点修复**：继续复用 LangGraph 1.2.9 的 `StateGraph.compile(checkpointer=...)`、`get_state`/`invoke` 与 MySQL saver 3.0.0 的原生 `thread_id`。只在宿主 worker 的当前认领内读同 owner 的最新 `run.resumed` 事件序号，给该次合法恢复一个确定的检查点命名空间。同一恢复重派仍取同一键，无恢复事件仍沿用原键；旧检查点、契约修订、MySQL 已完成计划/步骤、授权及预算护栏都保留。没有改通用 Agent Cloud 或业务域。
- **修复后重放**：用新合成账号、同一真实队列 `cpa.agent.m8.inflight.qa` 和真实 Qwen，从原 Vue 提交 `run_0a841e6154364d96b60fe57706ddfe22`。在 `planning` 与 `running` 两次通过原控制 API 请求暂停，在原页面刷新后两次点击「恢复任务」；两次均由 HTTP 恢复直接派发，未启 Beat 或手工补派。持久事件 1–15 连续，只有一次 `run.plan_created`、一次 `run.step_started`；第二次暂停时已完成的步骤摘要在恢复到 `steps_completed` 后没有变化。MySQL 的契约和计划始终第 1 版，仅一个真实模型调用（1,974 token）、零工具调用、零写授权/成果，原生 LangGraph 三个 namespace 分别有 4/3/4 条检查点。原用户刷新可见「银纹清单」和待确认保存按钮；另一个账号读 run/事件或尝试恢复均 404。冻结 257 路由逐条一致；Playwright MCP 已验收，browser-use CLI 的 daemon 不可用。未用这次成功证明崩溃接管、取消或跟进改目标等效。
- **预算是任务委托门槛**：原 `TaskBudget` 是每次模型调用与整任务的权威用量边界。锁定的 Agent Cloud Python `TurnBudget` 提供 `max_steps`、工具/深度上限与上下文/输出预留，不等同于它；`kernel/harness.py` 在原生 step 调用模型，`services/model/retry.py` 还允许首个 chunk 前重试。不能只对完成后总量做比较，或放宽原预算换取通过。上面的暂停/恢复验收所用三个合成账号、三个 run/会话、专属检查点、Redis 会话和队列已清理，隔离进程已停。

**切片 F：持久任务的无资料答复步骤可以委托一次原生模型调用**。

- **边界与复用**：沿用原 Vue「自动处理」和 `student-task`，只有试点账号、服务端已保存的单一 QA 步骤、明确禁止读取资料且无读取/写入授权才委托。不迁会话、outbox、计划、确认或状态。用锁定 Harness 的 Python 适配 `AgentCloudRuntime.create(model=…)`、`AgentProfile`、`ModelProvider.stream_chat`、原生 ItemEvent/用量；使用本机 OpenAI SDK 现成的 `max_retries=0` 禁用其内部重试，与关闭 Harness 重试分别生效。通用运行时仅开放可选的 SDK 重试参数及同步回合已有的 `include_memory` 开关，默认行为不变、没有 CPA 依赖；估算器从旧预算文件原样共享，不另造估算法，业务域无变更。
- **预算与权威**：worker 读 MySQL 中现有契约与已核验用量，取单次和整任务剩余的输入、输出、调用数及当前步骤总量上限；回环调用前及接收后核验现有 claim 与账号世代。专用原生进程只接这一阶段的授权封包，在最终模型入参上先估算、后 dispatch，最多一次模型请求，没有工具、后台反思、LLM 压缩或外部 MCP。要求同一授权摘要的回执、原生最终用量和结束状态一致，逐次用量落回原账本；缺少真实 usage、上下文/输出截断或连接结果未知不发布成功、也不自动切回旧模型补跑。原控制、计划保存授权和最终结果仍由原 MySQL 权威处理。
- **配置**：隔离 Python 3.11 候选与 worker 都显式设置 `CPA_AGENT_CLOUD_TASK_ONLY=true` 和原受信回环 origin/token；worker 另外限定 `CPA_AGENT_CLOUD_TASK_STUDENT`，并使用原明确 LLM provider/model 配置。专用进程没有数据库凭据，不能混配学习、附件或报告候选。已选择候选的计划指纹包含宿主适配版本；停开关前应先处理在途计划，不以切换运行时重跑不确定步骤。
- **真实验收**：原 Vue `2212a11` + 无 Beat 的真实 Celery `cpa.agent.m8.taskcandidate.qa`、隔离 MySQL/Redis、真实 Qwen。原页面实际发送 `run_ab9fa686c0d14d0bb6373e3dbbb753aa`，「青瓷自习」在重开同一会话后显示，原生回合 `trn_c5fcad6a84e24fc6` 与 MySQL 一次已核验调用的 871 token 一致。发现原生同步入口默认仍会冻结记忆后，任务专用入口改用新线程和原生 `include_memory=False`，没有复用默认读取。最终对照从同一已认证浏览器走原 runs 入口，两个新原生线程均没有记忆快照；短输入 `run_ca5935ed52dc4bd1b3177b1b9a7087b4` 预检 1,781、预留 2,048，MySQL 与回合 `trn_131fce688a3c4431` 均为一次真实请求、826 token。只加文字的长输入 `run_b015e0deb70f40ec902d9924bfcdb025` 预检 13,297，超过单次输入 12,000（与预留之和仍低于 16,000 总额），在发模型请求前拒绝；原生回合 `trn_891720adab8442b1` 失败，无模型消息；MySQL 明确 0 次模型请求、0 token，最终 `partial / task_budget_exhausted`。两个任务都无工具、无写入成果。Playwright MCP 验收上述链路；browser-use CLI daemon 仍不可用。
- **回撤**：候选进程保持监听，只关闭宿主 worker 试点；账户新建的无资料任务 `run_613ca17e6c664efca96434f10750a84d` 经旧 `llm_client.chat` 完成，不新增原生回合，也未重跑已选候选的步骤。冻结的 257 条 Flask 路由逐条一致；本轮隔离进程、合成账号、七个 run 和会话、Redis/检查点及该候选专属 SQLite 已清理。仍未验收带资料或多轮工具任务、未知用量接管及其他旧消费者；此切片不足以支持退役。

**切片 G：同一认领下，候选终态响应丢失可只读找回**。

- **隔离基线 `f9822aef`**：用原 Vue 提交新的无资料任务 `run_b00d891607b64e8d861458becb1cc145`；在测试回环边缘等真实模型完成后，故障注入只把当次 POST 响应换为 503，不改模型、原生事件或 SQLite。真实 Qwen 原生回合 `trn_8aadc5e751184f97` 已完成、733 token，原 MySQL 却只记录 `failed` 和未核验用量，无法从宿主找到该回合。
- **方案**：MySQL 仍持有认领和当前契约。发 POST 前，在该运行中步骤写入其 owner 下专属线程、阶段摘要和预算授权摘要；不允许重复绑定。候选完成后用原生 `ThreadStore.append_event(ItemEvent)` 持久化一个**宿主用量回执**，不把它当模型、业务或工具事件。POST 响应不可核验时，仅用同一私有 token/actor 对同一线程和阶段做一次 GET；复用 `get_turn_by_idempotency_key`、`list_events` 与原生 `fold_events_to_public_turn` 重读实际终态，原用量核对、claim 与账号世代检查仍在。GET 不再调用模型，不扫全库，不重发 POST，不转旧模型。
- **真实对照**：原 runs 入口在本人新会话创建 `run_31bdc501d3954f6c91a1a2c2635422a3`。保持同样 POST 503，允许 GET：MySQL 从同一原生回合 `trn_9a980b825db344dd` 验证一次真实 Qwen 用量 740 token，完成同一任务。私有 GET 本人+正确阶段为 200，别的 actor 或错误阶段为 404，无 token 为 401。另一新任务 `run_137a5849571e4c92abc256bdf61ebe29` 同样丢 POST 但 GET 也不可用：原生确有一次 788 token 的回合；MySQL 任务、步骤、派发同时进入 `needs_reconciliation`，只保存待核对的绑定、无最终答复、不把未知用量当零。原页面刷新显示「需要核对执行结果」，原恢复入口 409；同一隔离任务再投递一次真实 Celery 被认领门拒绝，不发模型请求。
- **原页面回读**：用未有历史的新合成学生从原「自动处理」提交 `run_c5476f5e6bba4d42a12a81a265f993dd`。在原生仍为 `running` 时已从 MySQL 看到专属线程和阶段绑定；POST 仍丢失，仅 GET 找回 `trn_b5c1f4c0b1b740c9`，MySQL 只有一次认领和一次记账（893 token）。重新打开同一页面可见「青瓦回读」，未保存业务成果。所有案例最终共四个原生回合，回读和重复投递均没增加回合。此轮页面用 Playwright MCP，browser-use CLI daemon 仍不可用。
- **限制与清理**：上述恢复发生在原 worker 仍持有合法认领时。进程崩溃前的绑定可保留，但跨 worker 认领、迟到回执的人工/自动结算机制、实际供应商不返 usage 仍未验收，不把这些路径算作已接管。无证据时保持原任务待核对。257 条冻结 Flask 路由逐条一致；隔离进程、两个合成账号、四个 run/会话、检查点、Redis 与专属 SQLite 已清理。

**切片 H：原 worker 退出、租约自然过期后的只读接管**。

- **权威边界**：投递前，由 MySQL 在同一 owner/run/契约版本/计划/步骤和有效 claim 下把原预算授权与摘要持久化。租约到期时，派发器只对仍为 `running`、单个已绑定 QA 步骤、授权快照可校验且未请求取消的任务开放重新认领，其他不确定的进行中步骤继续走原 `needs_reconciliation`。替换 worker 在进入 LangGraph 驱动前只用原绑定 GET 并核验回执；它不能建原生线程、重发 POST 或切回旧模型。用现有结算方法完成原步骤，才允许正常收尾。旧版只有引用摘要而没有原授权正文的绑定不是接管依据；契约、运行发布或账号授权变化也不自动完成。
- **主链路**：从原 Vue「自动处理」新建 `run_bef4e992bf8f46e197ebb948ef42c31b`。隔离测试只缩短 Celery 初始认领及续租到 45 秒，并在专用候选的真实终态后暂扣原 POST 响应，不改数据库、模型或输出；真实 Qwen 及宿主回执已写在原生 `trn_43ea0e2ca6334eca`。核对 MySQL 仍是原 claim 的运行中步骤后终止该进程。新 worker 等 MySQL 租约自然过期，由原派发器针对同一 run 恢复，回读旧回合完成任务。原页面重开同一会话可见「云杉接管回执」。只计划一次、步骤尝试一次，认领两次；MySQL 真实用量 951 token，SQLite 同一线程只有这一次模型回合。没有写入业务成果。
- **直接重投对照**：另一新任务 `run_1c06465965674234a740440d906e8891` 同样真实完成原生回合后终止原进程。自然过期后把同一 run 原样交给真实 Celery（不走预派发），首次认领报 `run event sequence changed concurrently`；事务回滚，仍是原认领与事件 5。修复为同一事务记录重排事件后刷新锁定行的游标，再做新认领。再次重投原 run 后事件 1–10 连续，原步骤尝试仍一次、只记同一回合 `trn_e8d34531b53e41ea` 的 870 token。这里验证的是一次明确的 broker 重投，未运行整库 Beat，也不把 Redis 默认可见超时算作已验收。
- **旧绑定对照**：在 `32f632a9` 启动原任务 `run_afa316aebf78477bb1d38feba8cffb8f`，原生已完成且有 967 token 但原 worker 在结算前终止，保留原默认续租 900 秒自然过期。现派发器保护仅有摘要的旧绑定，不重新执行、不记零，仍停在 `needs_reconciliation`。不外推其他中止阶段、取消/改目标并发、实际供应商未返用量或回执永久缺失的自动恢复。
- **收尾**：冻结的 257 条 Flask 路由逐条一致；Playwright MCP 验收原页面，browser-use CLI 未通过 daemon 检查。已停止本轮隔离进程，清理两个合成账号、三个 run/会话、检查点、专属 SQLite、Redis 及由三次真实退出留下的同运行号未确认投递。不部署、不推送。

**切片 I：原「自动处理」只委托一份短 TXT 的答复，不迁移简历业务。**

- **接线归宿主**：改动限于 `backend/agent_cloud_integration` 和宿主调度/无工具模型调用接缝；`student_task.py`、CPA 业务域、原文件与授权策略不改。只有列入原任务试点的账号、另启 worker 的 `CPA_AGENT_CLOUD_TASK_DOCUMENTS=true`、新计划绑定同 owner/session 的当前任务焦点内单份就绪短 TXT（最多 4,000 字节），且原 Lead 确实选择附件讨论时，才委托其答复。原任务读取、证据标记、校验、MySQL 结算与 UI 回访仍走既有链路；没有新增接口或业务写入。
- **复用机制**：沿用本节锁定的原生 Agent Cloud 接口，接线使用 `contracts/hooks.py` 的 `on_before_model` 与 `kernel/harness.py` 的现有调用时机；不改原生 Harness，不造新任务机。候选不连 CPA 数据库，不挂载原文件、不调用工具。宿主把原角色顺序的消息脱敏后原样送进该模型调用；消息整体绑定 SHA-256，最多 32 KiB，不裁剪超限消息，超出转接范围时仍走原模型。消息只通过受认证的回环请求交给本轮 actor/thread，不另存附件；正常回话答复仍可能引用材料。原 Lead 已耗用的 token 和调用次数从 MySQL 任务预算中扣除后，再授予候选一次调用及至多 1,024 输出 token。提交后不切回旧模型或自动再调一次；带资料步骤 worker 退出后不套用无资料只读接管，保留待核对。
- **真实回放**：原 Vue `2212a11`「自动处理」使用输入框上传新合成 TXT，然后只按一次发送，要求读出复盘代号并区分材料写明和未写明的内容。基线 `c2430aa7` 的 `run_1df44122d78747fe9d1f3f321fcbb83f` 得到 `SEA-JADE-84`；试点 `run_a1a80017d3f34df18cf3b388eb50dc13` 得到只在另一合成文件中出现的 `AMBER-QUAY-92`，重新打开原会话仍显示该答复。真实 Qwen 的宿主 Lead 与候选 `trn_6b53151d41884f1a` 分别用 998 与 1,379 token，MySQL 共结算 2,377；同一原生线程只有一次模型回合。MySQL 仍记录同 owner 文件和挂载、原读取开始/完成、一次步骤尝试、`student_submitted_unverified` 和完整读到文末，无保存成果；候选源文代号只见于 SQLite 回合的答复字段，未写进原生用户提问或候选文件库。冻结的 257 条路由逐条一致。实际长文、其他格式、材料续读/修复、跨 worker 带资料恢复未验收；browser-use CLI 未通过 daemon 检查，页面证据由 Playwright MCP 得到。默认 Agent 不切换。
- **回收与发布**：已停止隔离进程，回收两套合成账号/会话/任务、文件及挂载索引、检查点、Redis 记录及专属候选 SQLite。宿主与候选须使用同版私有协议；若将来更换运行进程，先完成旧发布下的在途计划，不能声称已持久化的旧计划会自动切换。不部署、不推送。

**切片 J：原「直接回答」的短会话接续，只替换最终无工具模型调用。**

- **原路径实证**：从 `2769b96d`、原 Vue `2212a11` 登录合成学生，切换「直接回答」并约定只在会话出现的代号，重开同一会话后提问，原问答能复述。实际 `session_267bf5a90e56` 在隔离 MySQL 留四条消息；无本人可选资料的对照运行走 `ask_supplemental_read / selection_unavailable`，模型阶段为 `langgraph`。不能因本次工具调用数是 0，就撤掉原工具能力或把这条分支算作迁出。
- **宿主接线**：Flask 同时配置 `CPA_AGENT_CLOUD_ASK_CONTINUITY=true` 与 `CPA_AGENT_CLOUD_ASK_STUDENT`；专用候选仍以 `CPA_AGENT_CLOUD_TASK_ONLY=true` 启动，两端同版、共用私有回环 origin/token，不给候选 CPA 数据库凭据。仍由原 Flask 账号世代、Redis 租约和 MySQL 会话负责。原证据选择和工具/技能路由先跑，只有无工具、无资料/记忆投影、未截断的 Ask 才把原组装的系统/用户/助手消息脱敏后交给候选。复用锁定版原生 `on_before_model`/真实模型用量及宿主回执，不导入旧会话、不让候选保存长期记忆。投影最多 32 KiB，不额外裁剪；超界留旧链。先扣本轮已核验的模型实际用量和次数，再授权一次模型调用和至多 1,800 输出 token。候选提交后不换旧模型重发。用户可见的 `supervisor`、原摘要/状态、消息、SSE 和幂等合同不改，以用量阶段及原生事件识别委托。没有修改任一 CPA 业务域。
- **实际候选回放**：同一试点学生先在原「技能提升」页面标记一章合成课程，作为真实目录前提，不在问答里引用它。然后从原「直接回答」约定文字游戏的名字，重开会话并只问「蓝色圆形的名字是什么」，第二条不带答案；候选返回 `CLOUD-NOVEL-73`，再次进入原会话仍可见。旧证据选择在两轮分别消耗 608、599 token，候选 `trn_04650a4209384000`、`trn_a496c5b54d764a3d` 分别实耗 1,573、1,609，均由 Qwen 实报并进入原用量表述。同一会话再用已登录浏览器向原 SSE 接口发同类问题，原事件 `turn_start → progress → reply_delta → turn_done` 后同键切 JSON，返回 `Idempotency-Replayed: true`、同一事件序列及答复。候选只新增一个 `trn_b3fe81896e6b43bd`（1,648 token），MySQL 只新增一对消息和一条 completed 准入账目；另一学生读原历史返回 403，无正文。
- **保留与回收**：SQLite 三个线程各一轮，没有原生工具调用或记忆；最终答复继续存在原 MySQL/Redis，未形成业务成果。冻结 257 条 Flask 路由及摘要逐条一致。长历史检索和摘要压力、真实工具、附件、证据消费、重新执行/输出修复及异常授权变化均未在此切片验收，不能替换默认 Ask 或退役旧运行时。Playwright MCP 验收通过；独立 browser-use CLI 仍没有可用 daemon，未接管个人浏览器。已停本轮 Flask/Vite/候选，清理两账号、两会话十四条消息、一条准入账目、一份合成课程及进度、Redis 会话与候选专属 SQLite。

**切片 K：长会话 Ask 的原生搜索与原文回读。**

- **先复现原链缺口**：原 Vue `2212a11`、Flask `11b87314`、隔离 MySQL/Redis、真实 Qwen。两账号分别在原学习页标记一章合成课程，以便原证据选择器有真实目录可判定本题无关。旧链在 `session_636bcada30e5` 中先登记一条 507 字符的校稿记录（代号只在首条用户消息第 290 字符之后），再走八轮普通直接回答；重开会话后要求先查「秋桦登记」再读原文。旧 `conversation_history_lookup` 发出 search，未调 read 就错误地把片段里的「字符」作为代号，仍报告 completed。
- **保留权威与工具契约**：只改宿主。Flask 与专用候选显式设 `CPA_AGENT_CLOUD_ASK_LOOKUP=true`；原试点账号由 `CPA_AGENT_CLOUD_ASK_STUDENT` 指定，候选仍是 `CPA_AGENT_CLOUD_TASK_ONLY=true` 的隔离回环进程。原账号世代/Redis 租约及 MySQL 会话不变。保持原 owner/session 读取口和 search 排名、read 分页，纯投影规则提到 `cpa_platform.conversation_history`，不在业务域复制工具。候选以锁定版原生 `ToolRegistry/ToolSpec` 和 `on_before_model` 执行同名只读工具，仅在当前会话完整的 17–100 条普通消息且脱敏快照不超过 100,000 UTF-8 字节时授权；消息快照和上下文分别绑定 SHA-256，只在该 actor/thread 的回合内有效。长历史混用附件、业务证据、其他工具或超界时不转接、不裁剪；无原文件、数据库凭据或长期记忆交给候选。
- **效果与实际结算**：另一新会话 `session_597a86e08cca` 按同样页面步骤，原生 `trn_5ec50567c5514c5b` 实际 search，随后 read 命中原 MySQL 首条 `msg_7d21ab3a5603`，从 0 读完 508 字符，无截断或溢出附件，答回只存在于首条原文的 `SILVER-END-73`，原页面刷新可见。两个会话各有 20 条权威消息，当前请求与最近 16 条均没有原代号。候选三次真实模型用量分别 2,426、2,865、3,279 token（合 8,570），按原总预算和可用调用次数结算；原证据选择和摘要继续单独记录原用量。原生候选仅当读回证据连续到文末才将发生过工具检索的答复作为完整答复；仅查到摘要或读不全时不发布猜测，允许重新提供关键词/片段。无须读历史的第 8 条填充问题在同一试点只做一次原生调用，没有工具。
- **核对与界限**：另一真实合成账号读宿主历史 403、不返回正文；同一候选原生线程本人事件 200，另一账号 404。原生工具事件只保留查询参数及读取范围，不落库工具读取的原文；没有候选附件或长期记忆。最终答复在原 MySQL/Redis，未形成业务成果。冻结 257 条 Flask 路由逐条一致。多页续读、超过上述范围、其他工具和长会话摘要压力未跑完整验收，不替换默认、未退役。Playwright MCP 通过；独立 browser-use CLI 仍无 daemon。已停止本轮隔离进程，清理两账号、两会话四十条消息、合成课程/章和两笔进度、Redis 会话及专属候选 SQLite。

**切片 C：带附件 Ask 的共存实证（`446dd3e4`）**。在旧路径和候选同启的隔离环境中，给配置中的学生用原 Vue `2212a11` 学习页记录新合成章节，从原 AI 助手显式引用 `career://me/learning-progress`，再用原文件输入上传一份合成 TXT。实际 `POST /api/agent/files` 返回 owner/session 下的 `ready`；文件事件重读连续返回 `queued → ingesting → ready`。同一次 Ask 请求同时带原学习引用、`attachment_ids` 和 document part；原 `supervisor` 用真实 Qwen 给出只存在于文件中的第二行「雪松档案-LK42-e22f53183」，刷新仍显示同一答复。此处是完整短 TXT 的内联，不是工具分页或异步 OCR 验收。

- **原有权威**：MySQL 中 `file_33f9ff6c7c884071a20077fce0ea9ba9` 的原字节 SHA-256 为 `57549b6f43e4b1b4566ef6721a77342030786a6841849f2bdd2b9ec4960703ad`；文件、chunk/excerpt/full_text、`session_resource` 挂载及 `session_6adf270eb3ba` 的两条消息均与同一账号对应。另一合成账号读文件、事件、会话均 403。候选正常监听，但没有原生 thread/turn/事件写入，也没有 Redis 原生回合绑定，证明这个同时带学习引用的请求未被候选接走。257 条路由逐条相同；合成账号、文件字节/侧车文件/挂载文件、测试记录和 Redis 会话已回收。
- **附件替换门槛**：通用 Agent Cloud 原生拥有 `/v1/files/upload`、按 actor 的 `DocumentService` 和 turn `file_ids`；这不是现有 CPA `file_id`、MySQL `agent_file` 解析事件、`session_resource` 会话挂载或旧回访合同。当前私有边缘未开放文件上传。先评估在宿主复用旧的授权和分页读取、让候选通过受限制的只读工具消费同一挂载；不能直接迁原文件、复用另一个会话的 ID、双写权威或拿短 TXT 的成功推断 PDF/DOCX、OCR、上传重试、语音或超预算续读等效。

**切片 C：单份短 TXT 的宿主接线（初版）**。仅对既有试点名单学生，在 Flask 和候选同时设置 `CPA_AGENT_CLOUD_TEXT_ATTACHMENTS=true`。选择原 UI 普通 Ask 中唯一显式附件、不带其他资料引用或语音；原上传与会话挂载先通过，宿主再核对账号、会话、`.txt`、`ready`、原文件不超过 3,072 字节且原解析的全文不超过 768 个字符（当前容量见下文分页切片）。复用 `assert_document_access`、`read_window` 和平台脱敏。超限、读取不完整、混合引用、文件类型不符在候选请求前仍走旧路径，不把部分当全文；候选接收后的错误不自动重发给旧模型。

- **没有新增文件权威**：脱敏文本只在受认证的回环调用中交给专用只读 Profile；使用本仓原生 `ToolRegistry/ToolContext`（来源见上节），绑定 actor 和该原生 thread，工具无参数，不能选择别的文件或账号。Flask 为本轮开不复用的候选 thread，发送已核验文本，不迁移字节、不开放原生文件上传，不把文本载荷当作 UI 回执或系统指令。原生工具完成事件只带覆盖状态和脱敏文本摘要；模型答复仍正常保存，可能按用户要求引用脱敏内容。原资料、解析事件及挂载仍由宿主负责。
- **真实 JSON UI 回放**：从原 Vue `2212a11` 的发送区上传新合成 TXT `file_a96454909beb4c68b761ea2599bb135b`，原文件事件连续为 `queued → ingesting → ready`。真实 Qwen 在 `trn_478e6b61805d4eac` 通过原生 `career_mounted_text` 抄出「云档文献-N7-ce84de45a」，旧会话刷新可读同一答复。SQLite 只生成一轮、11 个原生事件，回执摘要与原系统同一挂载的脱敏结果一致；合成邮箱仅在原字节中，未出现在解析投影及候选事件，候选文件目录没有该文件。另一个学生对文件/事件/会话均 403，对原生线程事件 404；同一已认证内部调用不带文本绑定时返回 400，未创建回合。257 条路由逐条相同；隔离 MySQL/Redis/SQLite 状态和四个文件已回收。
- **短 TXT 的 SSE、跨传输重读与回退（源码 `8e27c2ac`）**：用原页面上传新合成 TXT `file_713a53d2c21845a1852224e690eaaa79` 并确认就绪；同一已认证浏览器调用既有 `POST /api/agent/chat/stream`（Vue 发送按钮仍用 JSON）。实际候选 Qwen 轮 `trn_f95f093ff1594f72` 返回文件中独有的「茶青资料-R9-41568452c」。SSE 保留 `: connected`、序号 1–4 的 `turn_start → tool_done → reply_delta → turn_done` 和 `[DONE]`，同键跨 JSON 返回 `Idempotency-Replayed: true` 及结构相同的事件；同键改正文返回 409。只移除 Flask 的 `CPA_AGENT_CLOUD_TEXT_ATTACHMENTS` 并重启该隔离进程，候选仍监听；原账号、文件和会话 `session_8b81cf9eaf00` 仍可读，同键从 SSE/JSON 取回原生旧轮，用新键同内容得到原 `supervisor` 的新轮 `turn_d3717bff52bc464a`。页面正常回访。另一合成学生拿同一键和会话调用两个入口均 403，无内容。MySQL 正好两笔 completed 结算及四条消息（一轮候选、一轮回退），原生 SQLite 只保存一个 turn、11 个事件，没有复制文件或因重读/回退新增轮次；隔离数据和四个文件已清理。原 257 条路由逐条相同。长文授权续读、PDF/OCR、语音仍未验收，不外推。

**切片 C：运行中撤销的发布门禁**。宿主在认证请求中冻结 `auth_epoch`，给候选发送前再次核验账号、角色、状态和版本；模型返回后，使用已有改密流程锁定的同一 `user_account` 行校验并串行化公开会话发布和幂等结算，锁不跨文件读取或远端模型。过期授权不发布答复、不写助手消息或可重放结果、不切换旧引擎；JSON 映射到 401，SSE 已连通则返回无正文的 `AGENT_CLOUD_AUTHORIZATION_CHANGED`。这是宿主发布围栏，不撤回已经交给候选的资料或取消原生回合；在撤销前已合法结算的旧答复不受影响。默认非候选流程未更改。

- **真实撤销差分**：在隔离原 Vue 上传两份独立合成 TXT，使用相同原 SSE 调用和真实 Qwen，观察 SQLite 出现 `running` 后从同账号另一个已认证会话调用原 `/api/auth/change-password`。两次都改密 200、MySQL `auth_epoch + 1`，且改密返回时原生轮仍为 `running`。基线 `590b1f8b` 的 `trn_e922ca3df9e54447` 把完整答复交给旧连接并写入助手消息和 completed key。修复后的 `trn_931972486cdd4cf6` 内部依然能完成；旧连接只收到授权变更错误和 `[DONE]`，不含答复或成功事件，后续 `/me` 401。用新密码登录后本人历史 200、没有这轮助手答复，原幂等键 409 `IDEMPOTENCY_OUTCOME_UNKNOWN` 且无结果；同一文件和会话用新键发 JSON，真实候选 `trn_e9330b8dde9e4d22` 正常答复、可见并可重读。MySQL 分别保存该提交的 unknown/no response 和新授权回合的 completed，只后者写入助手消息。257 条路由逐条相同，三轮原生测试、两份文件/挂载、合成账号、Redis/MySQL 状态已清理。只实证短 TXT 的 SSE 改密重放与正常 JSON 发布；未以运行结果代替管理员停用、JSON 在途撤销或故障竞态综合验收。

**切片 C：单份 TXT 的有界分页**。试点开关及 owner/session/完整解析条件不变。宿主用既有 `read_window` 和脱敏生成只读快照，当前上限 2,304 字符、原文件 9,216 字节。回环传输将有界快照放入私有 JSON；在交给原生 HTTP 处理前移除该字段，绑定当前 actor/thread，不放入请求头、模型指令、公共回执或候选文件库。启用进程需一起使用此私有协议版本。原生 `career_mounted_text` 从偏移 0 读，每页 768 字符，以 `next_offset` 续读，复用现有 Profile/ToolRegistry 与每轮 4 步/4 工具预算。宿主只接受同一摘要、正确长度和覆盖范围的工具回执，三页缺一则不对外发布所谓全文答复，明确提示已核验字符数及拆分/重附；未运行真实模型省略中间页的分支。超出上限回原链路，不假称已核验任意长文。

- **三页实证**：原 Vue 真实上传 TXT `file_823b141b4a4d40c8b8b7c4d1ca2f06b3`（1,713 字符、5,035 字节），Qwen 在 `trn_bd5bd8a4cd534f44` 返回了分布在三页的三个不同代号，原按钮发送和页面回访可见。SQLite 保存 22 条原生事件：同一摘要的三个工具回执偏移 0、768、1,536，返回 768、768、177 字符，最后无下一页。MySQL 保留原文件/挂载和真实会话答复；另一学生读文件与历史均 403。没有复制原始文件，257 路由逐条相同。
- **超限观察**：同会话随后显式上传 2,651 字符的新 TXT，原 `supervisor` 接单，无额外原生回合；旧运行时实际答出了前一份文件的代号，未答出这次新文件中的代号。已核对新文件确实携带目标代号、请求确实携带新文件 ID。只证明路由和原存储保留，尚不能证明超限回到旧运行时后的答案正确，也未确定该现象只发生在混合会话；先保留旧入口，不改全局附件策略。本轮两份文件、挂载及 MySQL/Redis/SQLite 合成数据已清理。
- **超限回退的文档来源修复**：在隔离两次真实 Vue/Qwen 链路中，仅记录每个已发送模型消息的角色及两个合成标记是否存在，不改写模型输入或结果。基线 `a18f89e4` 实证旧标记来自历史助手消息，最新显式附件中的目标标记已在最后一条当前用户资料里，这不是本轮文件 ID 选错；基线重试也能正确回答，故不把旧答错描述成必现。现在仅在有显式附件且进入旧运行时的文档内联回答时，沿用原 Prompt、当前附件/证据卡和当前文档，不注入历史消息、会话摘要或记忆；需对照旧文件时可以明确同时附上。普通对话、旧附件续读、工具分页、候选及业务域均未改。修复后，原页面同会话先通过候选读取 1,716 字符三页 TXT，再上传 2,652 字符 TXT，后者经 `supervisor` 返回新代号「BRONZE-长-cdeeed56db」而不是上一份的代号。实际模型只收到 system 和当前 user 两条，旧标记均未出现，当前 user 含正确标记；两轮可在页面刷新后读回，MySQL 的回退助手消息正好保存新代号。257 条路由逐条一致；测试账号、两会话、四个文件、两轮 SQLite 及 Redis/MySQL 已清理。此复验不外推为所有长文/OCR 或报告的效果通过。

**切片 E：简历诊断报告的真实来源与交接（显式状态/限制 Ask）**。

- 在 `b378d3e2`、原 Vue、隔离 MySQL/Redis、Celery 队列 `cpa.pipeline.m8.resume.qa` 和真实 Qwen `qwen-plus` 下，从「职途导航」上传合成 TXT。HTTP 202 后任务 `task_b13ebaa8e912` 在 MySQL 到达 `failed / 50%`；文档读取和真实模型结构化已完成，错误是旧 `app.services.public_skill_graph` 没有导出既有检索所需的 `_public`。只在旧宿主兼容入口补回指向图谱域原实现的导出，不复制过滤规则，也不改业务域、Agent Cloud 或报告门禁。
- 同一账号从页面「重新上传」提交相同内容，新任务 `task_58217785a185` 到达「待本人核对」；本次没接 Neo4j，四条技能提及明确显示名称尚未核验。点击一次「资料无误，确认并开始后台分析」后，MySQL 记录该 L0 为 `completed / confirmed=true`。R1 生成 `resume_719181ec4d5b102b02813731b45442eb`，权威状态为 `partial / not_assessed`，缺少 `evidence_grounded_semantic_analysis`。刷新后原页面仍显示「部分章节待补充」；本人 GET 单份报告返回 200、同一报告 ID 和确认任务；点「带这份报告去 AI 助手讨论」进入带同一 `career://me/resume-reports/<id>` 的原 Agent 页面。页面等待未捕获最终回复，但同一账号的 MySQL 会话确实持久化了带该 URI 的问题；`career_data_read` 状态为 `partial`，助手只保存通用的未交付说明，没有回答报告具体缺哪一章。不把跳转、部分报告或这一回复算作候选读取通过。
- 上述基线冻结快照 257 条逐条一致；隔离进程、合成账号、四个管线任务、一份报告、一个会话、两份 TXT 和本轮 Redis 队列消息/任务结果已清理。
- **宿主接线**：两端显式设置 `CPA_AGENT_CLOUD_RESUME_REPORTS=true` 才启用试点。在报告专用进程，两端同时设置 `CPA_AGENT_CLOUD_REPORT_ONLY=true`；该进程不接受学习数据库或附件配置，Flask 不选中学习/附件候选。仅既有试点账号选择「直接回答」、引用单份已有 R1 且问题明确只问状态、限制或未完成章节才进入候选；混合请求、其他章节和「自动处理」仍走旧运行时。回撤时先撤销 Flask 报告试点再退出候选，不改变默认路由。
- **来源与发布**：原报告读取器核验当前学生、确认任务和原报告内容指纹。宿主只投影有界的 URI、确认任务版本、部分/完成状态、缺失章节及脱敏后的原限制；不传原简历、完整报告正文或数据库凭据，超限不传裁剪版。候选使用原生只读 Profile、ToolRegistry 和绑定本轮 actor/thread 的上下文；发出真实工具读取完成后，宿主核对非截断回执的投影摘要，再重读该投影核对变化，并沿用原账号世代围栏。用户看到的是原报告的确定性读回，不是模型改写；工具读取成功不代表报告完整。
- **新合成资料验收**：原 Vue 从「解析并核对简历」上传新 TXT，经隔离真实 MySQL/Redis/Celery 与 Qwen 创建并确认 `task_2315490631d0`；新权威报告 `resume_74161c3d842e93764eabc83c555ee1b5` 仍为 `partial`，缺少 `evidence_grounded_semantic_analysis`。点击原「带这份报告去 AI 助手讨论」，切换「直接回答」后询问限制；原 JSON 路由返回 `agent_cloud_resume_report`，页面回答「未完成的章节：基于证据的语义分析」，保留原岗位方向限制，重新进入同一会话仍显示同一回复。真实候选 Qwen 第一回合消耗 1,084 token，原生 SQLite 为该 actor 记录 readonly thread、完成回合及 `career_resume_report_limits` 成功审计。另一合成账号的报告详情和原 Ask 均 404，后者无持久消息、无原生回合。冻结快照 257 条仍逐条一致。Playwright MCP 验收了页面；browser-use CLI 仍无可用 daemon。
- **SSE/JSON 同键**：在已登录浏览器另开本人会话，使用现有 CSRF 与幂等请求头。原 SSE 返回 `turn_start → tool_done → reply_delta → turn_done` 和终止标记，同一请求换 JSON 返回 `Idempotency-Replayed: true` 及同一原生回合 `trn_bee4d494ece04b91`。隔离 MySQL 只写一对消息及一笔完成账目，候选只有一次成功工具审计；原报告状态、任务版本和权威内容哈希未变。
- **回撤与清理**：只关闭 Flask 报告开关，候选进程仍在；同一个报告引用的新请求回到 `supervisor`，返回 `partial`（旧链仍未读出可用解读），候选回合数维持 3。原运行时未退役。已停止隔离 Flask、Vite、Celery、候选，清理两账号、四会话、三管线任务、原报告、上传 TXT、两条属于该确认来源的图谱排队消息、关联 Redis 与本轮专属 SQLite 目录。未触碰其他阶段。

**切片 L：从「职途导航」回读报告章节目录和指定章节。**

- **新建权威输入与旧链对照**：原 Vue `2212a11` 通过「解析并核对简历」上传合成 TXT，HTTP 202；真实 Celery/Qwen 完成 `task_bb19a0d89635`，在页面点击本人确认，R1 落库 `resume_e0a0d534888bf296dd0968f36968a251`，权威状态 `completed`，9 个章节；「技能与资质」原有 6 条。点击原「带这份报告去 AI 助手讨论」，切「直接回答」询问章节目录。基线 `e0907822` 走原 `supervisor`，实际回了项目分析和未读提示（`partial`），没有交付目录。
- **只改宿主**：沿用既有报告试点与报告专用候选配置。单份明确引用的报告支持 `列出这份报告的章节目录` 或 `列出这份报告中「技能与资质」章节的条目`（章节名用原报告标题）。宿主只用原 owner-bound、版本已核对的报告章节读取器，按真实每页 3 条整理有界脱敏投影（总计最多 9 条 / 10,000 UTF-8 字节）；歧义、超限和混合请求不传裁剪结果，保持旧路径。候选不访问数据库或原简历。沿用锁定版本的原生 `ToolRegistry/ToolSpec` 与 `on_turn_stopping`：工具只能读这次绑定的章节及下一页，最多三次工具、七步；宿主发布前核对顺序、版本、覆盖、完整摘要及真实供应商用量，并重读原投影验证未变化。回读原条目由宿主渲染，不采用模型生成的目录或外部能力判断。
- **真实故障和复验**：候选首次读目录、指定章节均在第 0 页后提前终止，宿主分别显示 `3/9`、`3/6` 未完成，未把初稿当全文发布。接入原生收尾检查后，目录回合 `trn_bef141f229294d96` 实际按偏移 `0 → 3 → 6` 回读全部 9 项，原生六步、4,616 token，记录两次继续读取；技能章回合 `trn_910942dd709d4f5c` 实际按 `0 → 3` 回读全部 6 项，原生四步、2,443 token，包含 Python、SQL、Git、Pandas、Docker 和普通话证书。原会话 `session_7a7953c624d4` 重新进入后显示两份完整答案；旧状态/限制问法仍用原工具返回「已生成」和原限制。报告权威内容指纹始终为 `0218da5a0d246bb096d68ca8a12a85aee9e7d52827a9e94a91b502f008a6a8f3`，没有写入新的业务成果。
- **边界与清理**：另一学生读原报告 404、读宿主历史 403，无本章数据；257 条冻结 Flask 路由逐条一致。仅验证目录/显式单章和原同一报告的状态，不代表混合引用、跨轮翻页、其他文件或整个报告分析等效。Playwright MCP 已验；browser-use CLI 无可用 daemon。已停止本轮隔离进程、清理两账号、一会话十四条消息、三项管线任务及生成报告、合成 TXT、对应 Redis 队列和结果、专属候选 SQLite。不替换默认 Agent、不部署、不推送。

**切片 M：原「自动处理」的自然语言跟进修订。**

- **真实基线**：原 Vue `2212a11`、Flask `f6b1b5fa`、隔离 MySQL/Redis/Celery 和真实 Qwen。新建无资料读取、不得保存的三步自习任务，原页面发送一句自然语言跟进，请保留三步、最后加一道自测题、先看草稿。基线 `run_e6250282ca574fc9a06206f3864b620b` 调一次普通模型（994 token），原请求端等到的是澄清，契约及计划仍第 1 版。未修补的候选也复现：`trn_e31d8908c8d44e5d` 的 JSON 中意图为 `supplement`，但把同一个旧目标写入 `patch.goal`；原契约门正确阻断修改。只在分类器原 Prompt 明确「补充不填目标、未改字段留空、修改的完整列表保留原条目」，不放宽校验或给模型新增权限。
- **边界与复用**：Flask、任务专用候选进程同启 `CPA_AGENT_CLOUD_FOLLOWUP=true`，宿主另用 `CPA_AGENT_CLOUD_TASK_STUDENT` 选择账号。仅在原 MySQL 已给同 owner/run/revision/key 的非确定性跟进预留唯一分类调用后，才发送现有 Prompt 与 JSON Schema；确定性控制仍不发模型。绑定消息与格式的摘要，使用原模型、温度、每次/整任务预算及已结算用量，Native 在供应商调用前计入 Schema 字节估算；上限 700 输出 token、一次调用、零工具、无模型重试。通用 Agent Cloud 的 OpenAI 适配新增可选结构化完整响应，接回原生模型块和真实用量，不放入任何 CPA 条件；供应商的格式支持契约另见 [Alibaba Cloud Structured output](https://www.alibabacloud.com/help/en/model-studio/qwen-structured-output)，本次以实际 `qwen-plus` 请求为准。旧解析器、账户世代发布围栏、CAS 修订、Celery 重执行和显式保存审批仍由宿主负责；不改 CPA 业务域。
- **实际修订和重放**：在同一候选任务 `run_84c6f2695be54b57a12788111fcb29fe` 用同一句跟进再提交一次新操作，`trn_73c00650c4d746d0` 只调用一次真实模型（966 token；原估算 5,041，包含 Schema），返回 `supplement` 且 `patch.goal` 为空。MySQL 只新增一版契约和一版计划，原目标、约束、授权及预算未变，原 worker 执行第 2 版完成；原页面刷新可见「青竹验收」自测题。重放成功操作的同一键返回原结果，不新增分类、版本或原生回合。两次候选分类共 `1,046 + 966` token，和 MySQL 跟进账目一一对齐；仅有两次各一步的原生回合，没有工具、写确认或成果。另一学生读 run 与跟进均 404；257 条 Flask 路由不变。
- **界限与清理**：Playwright MCP 真页面已通过，独立 browser-use CLI 仍无 daemon。未覆盖所有跟进意图、带资料任务、分类进程崩溃后的处置及账号撤权并发；以往验证的 worker 回执接管不能外推到这条 Flask 跟进。已停止隔离进程，回收两账号、两会话/任务、三条跟进及对应检查点、Redis 状态和专属候选 SQLite。默认运行时不替换，不部署、不推送。

**切片 N：原持久任务在原预算内执行两页本人学习进度读取。**

- **重做原路径**：在 `7236e759`、原 Vue `2212a11`、隔离 Flask/MySQL/Redis/Celery/Qwen，用「技能提升」真实标记四章已学，在同一已登录浏览器通过既有 `/api/agent/session/create` 和 `/api/agent/runs` 发 `interaction_mode=agent` 的原通用任务。只明确读取 `career://me/learning-progress`，列出原课程、章节、完成状态和百分比，不联网、不保存。基线 `run_52ca7154ff1e4d99a9b460ab0a222213` 生成单 QA 步骤，实际预检输入 16,392、预留输出 2,048，超过原 16,000 总上限；本步骤零模型、零工具，任务最终 `partial`。未调高预算。
- **宿主接线**：worker 和任务专用候选都配置 `CPA_AGENT_CLOUD_TASK_ONLY=true`、`CPA_AGENT_CLOUD_TASK_LEARNING=true`，沿用原 `CPA_AGENT_CLOUD_TASK_STUDENT` 名单。只选当前明确独占此 URI 的原通用读取请求、原第一版只读契约、无附件/Skill 的单 QA 步骤。MySQL 仍决定计划、认领、账号围栏、预算和最终状态。宿主从既有 owner-bound 读取器投影完整的最多 6 条记录，并绑定版本/摘要；在试点范围外先留原执行器，不截断传输。候选没有数据库或对其他资源的权限，只在当前绑定回合启用原生 `ToolRegistry` 下的 `career_data_read`；最多四次模型调用，原每步总量、单次和累计输入/输出、工具剩余量在模型前逐次核对。每次最多预留 900 输出 token。复用原生收尾检查和实际用量回执；同一认领下仍可只读回执，不把已发请求切回旧模型。此切片没有验证带资料跨 worker 接管。
- **实际读取与最终结果**：首轮候选 `run_447224da54724f939c3e87bebc0353bb` 已读两页，但旧通用收尾又生成一个不存在的资源子路径。经同一已登录浏览器新建复验任务 `run_665e57b58a37420da54b869b87123434`，候选 `trn_d178be889b5e4877` 在原 16,000 上限内执行 `offset=0 → 3`，实际覆盖 3+1 条；三次真实模型调用合 1,488 token，整个任务（含原规划）3,170。无第二个改写模型；宿主重新核对版本、内容、原顺序和完整性后，按原记录交付四章均已完成 `100.0%`，明确是本人标记不是能力核验，也不再生成子路径。两对原生工具开始/结算事件在收到回执后投影入原事件游标（不是实时进度，也不复制工具原文）；持久任务 API 最终 `completed / terminal`，没有新增任何写授权、成果或学习记录。
- **验收边界与清理**：Playwright MCP 通过原学习页及浏览器内原任务 HTTP/事件接口；本人能重读结果，另一账号对 run 与事件均 404，无正文。冻结 257 条 Flask 路由不变。原聊天页未展示这条从通用 API 新建的 run，不能当成「自动处理」发送按钮的完整页面验收。超界资料、多资源/多步骤工具、此资料回执丢失和带资料进程接管仍未等效；独立 browser-use CLI 无可用 daemon。已停止隔离进程，回收两账号、三个 run/会话及其检查点、八条学习进度与合成课程/章、Redis 队列/结果及专属候选 SQLite。默认运行时不切换，不部署、不推送，CPA 业务域无改动。

**切片 O：同一只读能力接到星途「自动处理」并从原会话回读。**

- **基线与改动位置**：以 `fb806deb`、原 Vue `2212a11`、已有 `VITE_TASK_COMPANION=true` 复测。独立 browser-use CLI 以专属 headless Chrome/CDP 登录，在原「技能提升」将独立课程四章标记已学；从真实「自动处理」发送明确只读本人学习进度的指令。旧 `student-task` run `run_c1831cb43501466aa76d1ce72a62a04c` 用真实 Qwen 调用一次（1,080 token），虽标为完成，却仅反问能否提供记录。此次只在既有宿主执行器、任务会话存储和 `backend/agent_cloud_integration/task_learning.py` 接线；不改 Vue、CPA 业务域、公开 API 或通用 Agent Cloud 实现。
- **实现与权威**：原按钮仍发 `experts/task-coordinator/student-task`。候选必须是 worker 明确指定的试点账号、原第一版无读写授权及无附件的单 QA 步骤，还需满足严格的单来源意图（明确只读本人学习记录、列出原字段、不联网、不保存），不是一般学习建议路由。执行前核对原会话 owner、当前 run 和绑定 revision；仍复用切片 N 的锁定版原生 `ToolRegistry`、逐页回执、用量与同一受限快照，不给候选数据库或新权限。完成时重读业务源并核对摘要后，原 MySQL 事务同时发布 run 和原任务会话最终答复；在事务里再次锁定并核对会话版本和 run。不选候选的任务仍走原分支；已选但没有可核验来源的试点不转作其他业务读。
- **原页面与实际结果**：停止专属 CLI daemon/Chrome 后，Playwright MCP 从真实注册、登录开始；在「技能提升」实际标记 4/4 章，随后在「自动处理」只发一次「只查我已记录的学习进度，按原记录列出课程、章节、完成状态和百分比；只用这份记录，不联网，也不保存。」原 `POST /api/agent/runs` 201；`run_5fddc4c2a93046fab5010d282ffd65a7` / `session_4bb6725a1628` 最终 `completed / terminal`。独立 Python 3.11 候选 `trn_399eaf9465304989` 以真实 `qwen-plus` 发三次调用，共 1,498 token，与 MySQL 记账一致；原单步上限仍为 16,000。原生两页 `offset=0 → 3`、覆盖 3+1 条并有两条成功审计；原任务事件 7–10 对应两对工具开始/结算（回执后投影，不是实时）。初次和重开原会话均显示四章原记录皆为 `100.0%`，注明不代表时长或能力核验；run 与任务会话答复相同、`active_run_id=null`。另一已登录账号读 run/事件为 404、读会话为 403，均不含正文。候选无写入成果或记忆；隔离源记录未被任务改写。冻结 257 条路由逐条一致。
- **界限与清理**：未开任务陪伴时产生的普通聊天请求不纳入持久任务对照。非标准手工账号 ID 被原候选身份校验拒绝、没有创建原生回合；正向使用正式注册生成的 ID，没有放松校验。本轮验收单来源四条记录，试点最多六条；多资源、超界和带资料回执接管仍未等效。已停止隔离 Flask、Celery、Vue、候选和 CLI 浏览器，回收三个合成账号、三个任务和会话、12 条进度、课程及四个章节、归属明确的 Redis 条目；候选 SQLite 回合、事件、审计和线程已清空。文件移除受限，项目 QA 目录内的专属浏览器配置、CLI 缓存和已清空的 SQLite 目录仍在。默认 Agent 不切换，不部署、不推送。

**切片 P：学习进度步骤在原 worker 退出后的只读接管。**

计划改动树（不改业务域、Vue、公开 API、候选通用运行时或数据库结构）：

```text
backend/
├── agent_cloud_integration/task_learning.py                [复用原阶段回执，统一结算来源与事件]
└── app/services/agent_runtime/
    ├── agent_run_store.py                                  [识别已绑定、可只读核验的学习步骤]
    └── agent_run_executor.py                               [复用原认领、事件和会话结算]
```

```mermaid
flowchart LR
  UI[原自动处理] --> Host[原任务 API]
  Host --> DB[(MySQL 认领与原会话)]
  DB --> Old[原 worker]
  Old --> Native[候选原生回合与回执]
  DB --> New[接管 worker]
  Native -->|原阶段 GET| New
  Source[(本人学习记录)] -->|核验版本与摘要| New
  New --> DB
  DB -->|重开原会话| UI
```

```mermaid
flowchart LR
  A[已有单个运行中 QA 步骤] --> B[有效阶段绑定和原认领超时]
  B --> C[新认领校验 owner 和发布]
  C --> D[只读原生回执与核验实际预算]
  D -->|来源不变| E[按原调用 ID 去重事件并结算]
  D -->|来源已改| F[保留核验用量 不发布旧结果]
  D -->|回执无法核验| G[需核对 不重投模型]
```

实施顺序：先由原按钮复现崩溃，再扩展已有阶段回执的接管判定和结算，最后分别验证资料不变、已变化的结果。复用锁定版原生 `get_turn_by_idempotency_key`、`list_events`、`fold_events_to_public_turn` 和已有 host 回执 GET；不开新队列协议、不把原生 SQLite 变成宿主任务权威。

- **基线与注入点**：`05794544`、原 Vue `2212a11` 的「技能提升 → 自动处理」，使用独立 browser-use CLI。隔离真实 Flask/MySQL/Redis/Celery、真实 `qwen-plus`。只在 QA worker 将认领租约设为 50 秒、每 10 秒续租，并在原 `append_tool_call_event` 提交第一个 `career_data_read` 开始事件后退出进程；实际原生回合、事件和响应未改写。基线 `run_6a841271553b4f50a2f6385fb083f750` 在 `trn_2da589fae746412a` 完成两页、实耗 1,453 token 后仍不能接管；MySQL 租约自然过期、派发后为 `needs_reconciliation / worker_claim_expired`，页面显示「需要核对执行结果」。
- **只读接管与去重**：保持相同故障点，停止 CLI 后独立用 Playwright MCP 新建 `run_d6c19dcdb6854e4bab97eba6e64d6aa5`。新 worker 用同一阶段的 GET 回读 `trn_ab0a331007b44582`，核对原账号、任务及发布、输入摘要、预算授权和来源摘要。未建线程或重发 POST。两次认领、一次步骤尝试；原生三次模型调用共 1,453 token、两页（0、3）与 MySQL 一次结算一致。首个工具事件保留为 7，另补齐 11–13，事件序号连续且无重复；显式重复投递原 run 被现认领门拒绝，原生回合数不增。重新打开 `session_4a328315865c` 可见四条原记录，原 run 与会话答复一致，`completed / terminal`，没有写入成果；另一合成账号读 run、事件、会话分别为 404、404、403，无正文。
- **来源变化对照**：`run_80271b7e406c49a796123306c6f43454` 的候选 `trn_e63fdb3dfa6b426a` 同样先读两页并完成，原 worker 退出后从真实学习页取消第 3 章的已学标记（200，权威记录为 0%、未完成）。接管仍只发 GET，结算实际 1,453 token/两次工具；因摘要已变，步骤为 `resource_read_result_unverified`，任务 `failed / terminal`，原页面显示未发布结论，原任务会话无最终资料、没有写入成果。保留崩溃前已写入的那条开始事件，不用过时回执补成有效读结果。
- **边界与清理**：无可核验回执保留待核对，不自动补发；跨发布不得用不匹配的旧绑定，停用试点前先处理在途步骤。短 TXT、其他来源、取消/撤权并发、缺失回执及确定性收尾进程中断不计为本切片验收。冻结 257 条路由逐条一致。停止隔离服务，清理两账号、三任务/会话、检查点、四条进度、合成课程/章、十项归属明确的 Redis 条目及三原生回合/搜索索引。复用的 QA 浏览器配置和空 SQLite 基线留在原项目 QA 目录。无 CPA 业务域或通用 Agent Cloud 源码改动，默认不切换，不推送、不部署。

**切片 Q：原「自动处理」短 TXT 在 worker 退出后可只读结算。**

```text
backend/
├── agent_cloud_integration/task_worker.py                [候选接线：只读回执、记录与重新核验]
└── app/services/agent_runtime/
    ├── student_task.py                                   [复用原证据投影，提供中性的已读取回调]
    ├── agent_run_store.py                                [把宿主凭据与原阶段绑定一起持久化]
    └── agent_run_executor.py                             [沿用认领、用量、验答和会话结算]
```

```mermaid
flowchart LR
  UI[原自动处理] --> API[原任务与附件入口]
  API --> Worker[宿主 Lead 与原附件读取]
  Worker --> SQL[(MySQL 阶段与已读凭据)]
  Worker --> Candidate[原生模型回合]
  SQL --> Recover[替换 worker]
  Candidate -->|原阶段 GET| Recover
  API -->|本人当前文件与会话| Recover
  Recover --> SQL
  SQL --> UI
```

```mermaid
flowchart LR
  A[单个已就绪完整短 TXT] --> B[记录原 Lead 用量与已读版本]
  B --> C[原生答复持久化]
  C --> D[旧 worker 退出 租约过期]
  D --> E[新认领只读原回执]
  E --> F[核对当前文件与原答复]
  F -->|一致| G[结算并从原会话回读]
  F -->|不一致| H[保留核验用量 不发布旧答复]
```

实施顺序：先复现旧宿主在实际短 TXT 模型完成后的进程退出，再扩展同一已验证阶段绑定，最后验证原材料不变及权威解析正文改变。沿用已锁定原生阶段回执、原事件折叠和 GET，不加候选端接口、附件处理、业务域、Vue 或公开路由。

- **基线**：`e8b6e9b7`、原 Vue `2212a11`「自动处理」、隔离真实 Flask/MySQL/Redis/Celery 与 `qwen-plus`；独立 browser-use CLI 上传新合成短 TXT，真实发任务 `run_5dae54cdb81d4244a9a8d23b1ad38f8e`。保持业务代码不变，QA 只将认领租约设为 50 秒、每 10 秒续租，并在原生 POST 成功返回后、宿主结算前终止进程。真实原生回合 `trn_159eac9d64cb4d45` 已完成（1,466 token）；租约自然到期后仍为 `needs_reconciliation / worker_claim_expired`，原页面显示「需要核对执行结果」。
- **接线**：原 Lead 选中上传材料后仍用原附件读取、完整性判断和事件。中性已读取回调把单份、已完整读取且不超过试点 4,000 字节的短 TXT 的文件引用、解析正文版本、讨论摘要和已观测的单次 Lead 用量与原候选阶段一同写入 MySQL；不保存原文或提示词，内部检查点不出现在任务读接口。新 worker 只 GET 原回合，恢复原步骤预算内的 Lead 和候选用量，不重跑 Lead、重挂载、重复记读取事件或重复发送模型。按当前 owner/session/focus、挂载和原解析读取范围/摘要重新核验，并使用现有答复脱敏和学生提交材料校验，再发布原会话。无宿主凭据的旧绑定、超范围或者不可核验回执不放宽接管边界。
- **原页面实证**：关停 CLI 后，串行 Playwright MCP 上传另一个新 TXT，从原按钮发 `run_60ce6f111d774543b825fef494d4188c`；相同故障后回读原生 `trn_3b505e0b00924af9`。两次认领、一次步骤、只有一对真实读取事件，重开 `session_941f8489169f` 显示正文独有的 `SLATE-HARBOR-71`，附件仍是本人已挂载、标记「本次全文 / 学生提交未核验」。原会话与任务答复一致，`completed / terminal`，宿主 Lead 997 + 原生 1,454，共 2,451 token（原单步上限 16,000），无业务成果。显式再次投递该 run 被认领门拒绝、无额外原生回合。另一登录账号查任务、事件、会话、附件分别为 404、404、403、403，无正文。
- **来源对照**：只改 MySQL 里的附件正文镜像不会改变运行时读取；独立复验中同 ID 仍读取磁盘解析目录里的原文，`run_c0d975afc85c4baca17e8abae4ea88d1` 正常回接，不能把这次当作变更被拒。另起 `run_95a21d305185489c95fc26e9cd410c49`，候选 `trn_29280501193840cd` 完成后、接管前，用现有附件持久化入口在隔离夹具同长度改一处权威解析正文，并用原 `read_window` 确认读到新内容。新 worker 仍只发 GET，保留 Lead 997 + 原生 1,468 共 2,465 token；步骤 `resource_read_result_unverified`，原任务 `failed / terminal`，会话无最终附件答复、无成果，不发布旧资料。
- **边界与清理**：本轮仅覆盖首次完整短 TXT 阶段的回执接管；多文件、窗口续读、长文、OCR、语音、无回执及其他掉线边界未等效。257 条冻结路由逐条一致。停止隔离服务、回收两个账号、四个任务和会话、对应检查点与四份合成文件和解析/挂载副本（16 个文件）、专属 Redis 和四原生回合及搜索索引；沿用已清空的 QA 运行基线。默认 Agent 不切换，不部署、不推送。

**切片 R：原按钮从权威位置续读长 TXT，候选只接收当前窗口。**

```text
backend/
├── agent_cloud_integration/task_worker.py                  [扩大有界 TXT 接线到当前窗口]
├── app/api/agent_runs.py                                  [复用原跟进和提交，无新路由]
└── app/services/agent_runtime/
    ├── agent_task_followup.py                             [匹配已有续读按钮和可用回执]
    └── student_task.py                                   [保持原窗口游标与材料权威]
```

```mermaid
flowchart LR
    UI[从上次位置继续读取] --> Follow[原跟进入口]
    State[(本人会话 当前焦点 上次游标)] --> Follow
    Follow --> Run[原提交入口 同一会话新运行]
    Run --> Read[宿主原窗口读取]
    Read --> Cloud[候选仅本轮片段]
    Cloud --> State
    State --> UI
```

```mermaid
flowchart LR
    A[旧任务已完成且仍有下一段] --> B[已知续读命令 免分类模型]
    B --> C[同会话原能力核对文件和源版本]
    C --> D[读取原 next_offset 起的窗口]
    D -->|合预算| E[唯一原生答复]
    D -->|不在试点范围| F[原路径]
    E --> G[按原窗口证据标记片段 记录后续位置或文末]
```

实施顺序：先用现有按钮记录失败与权威状态，再做跟进接线与有界交付；沿用锁定版原生模型调用、原消息摘要与用量回执，不改文件解析、业务域、原生通用运行时或前端接口。

- **基线**：`a7ad531a`、原 Vue `2212a11` 和真实 Flask/MySQL/Redis/Celery/`qwen-plus`。独立 browser-use CLI 从原「自动处理」上传新合成 4,919 字节 TXT。首轮 `run_1aac2530e6dc4de1ae6bf718b426fed2` 原宿主已读 0–4,000，文件标记为部分读取，候选没有回合。点击原「从上次位置继续读取」时，原通用跟进分类没有取得可核验 usage，原操作持久化为 `needs_reconciliation`，未创建下一运行；页面显示旧跟进待核对。
- **接线**：只对已注册的 `student-task`、精确的原续读按钮文本、完成的父任务及同一已就绪单文件上可核验的未完游标，复用原免模型分类与已有 `create_new_task` 结果。该响应仍由旧页面提交下一运行（界面沿用“独立新任务”提示），实际上使用原 session/owner，旧结果不覆盖；worker 再以当前会话、原版本校验和原 offset 读取，不重新分类成别的动作。无法证实位置且非多文件原路径时，不从头读；保留多文件的原分流。TXT 试点文件上界为 64 KiB，但仍只使用每轮原最多 4,000 字符窗口，投影总量和模型预算门控不变；文件正文不跨窗口传给候选。部分答复加宿主范围提示，文末片段也不标成全文。
- **实际续读**：停止 CLI 后串行 Playwright MCP 从原页面上传另一份新 TXT。首轮 `run_dbabf30c1b3749e5ad22325b97c88ad5` 原生 `trn_4ee1063fe2d549b1` 只收到首段标记，在页面仅答 `SLATE-COVE-OPEN-41`，宿主事件和原 MySQL 持久化 `next_offset=4000`。刷新 `session_3bb3c5f2c435` 再点原按钮：原跟进 200、原续读提交 201，同一会话创建 `run_c62109f2f3114f889916fa639d4c45e5`；实际从 4,000 读到解析正文文末 4,804，原生 `trn_a383331b06ca42d4` 收到尾段标记而无首段标记，原会话重开只在该次答复显示 `SLATE-COVE-TAIL-72` 并明确非全文。两轮原生回合分别实际 2,218 和 1,695 token，与宿主总计 3,213 和 1,695 一致；第二轮无需 Lead 或跟进分类模型，仍为真实候选调用，两个原单步上限都为 16,000。
- **文末、边界与清理**：文末按钮隐藏；再从原输入框发同句得到无续读位置提示，原生仍仅有两次回合，没有第三次任务或成果。另一已登录账号查 run/事件/会话/附件分别 404/404/403/403，无正文。冻结 257 条路由逐条一致。已停止隔离服务，清理两账号、三会话/三运行、阶段检查点、两份合成附件及镜像和挂载（8 个文件）、专属 Redis 与两原生回合/搜索索引。多文件、大于试点上界的文档、OCR/语音和窗口接管未等效，不调整默认 Agent，不部署、不推送。

**切片 S：多份 TXT 按各自位置续读，并在 worker 退出后接回已完成的窗口。**

```text
backend/
├── agent_cloud_integration/task_worker.py                [多文件试点范围、阶段凭据和当前窗口复核]
└── app/services/agent_runtime/
    ├── agent_task_followup.py                           [复用原续读入口，不重分类]
    ├── student_task.py                                   [按文件选择未结束游标，保留完成位置]
    └── agent_run_executor.py                             [复用原只读接管和用量结算]
```

```mermaid
flowchart LR
  UI[原自动处理和续读按钮] --> Host[原任务与文件读取]
  State[(会话内各文件位置)] --> Host
  Host --> Native[候选只收本轮窗口]
  Host --> Bound[(MySQL 原阶段与范围凭据)]
  Native -->|原回执 GET| Next[替换 worker]
  Bound --> Next
  Next --> State
  State --> UI
```

```mermaid
flowchart LR
  A[完整首轮附件集] --> B[分别保存完成和未完成游标]
  B --> C[续读跳过已完成文件]
  C --> D[候选完成 原 worker 中断]
  D --> E[新认领只取原回执]
  E --> F[核验当前窗口和原会话游标]
  F --> G[结算原用量 复用原事件和会话]
```

实施顺序：先以新合成多文件复现原按钮，再扩展同一套任务凭据，最后让替换 worker 接管原生已完成的多文件续读。仍复用锁定版 Agent Cloud 的 owner/thread/phase 回执与原生事件折叠，不改默认运行时、通用 Agent Cloud、业务域、上传解析或公开路由。

- **基线**：`e850b626`、原 Vue `2212a11`；独立 browser-use CLI 从原「自动处理」实际上传两份新合成 TXT。真实旧 QA 链在 `run_cb7095044fc5495c8d1b3be5b9cb10ed` 读完短文件、长文件读到 2,000，候选没有回合。点原续读按钮，跟进分类用量不可核验，MySQL `needs_reconciliation`，未派发下一窗口。
- **接线与数据范围**：保留同一会话原跟进/提交。只对纯文件焦点且所有游标可逐一核验的原按钮使用确定性续读；只读未完成的文件，继续按整组文件数分配原总窗口，不因跳过文件扩大页长。已读完文件不进当前证据或模型正文，但保持其游标与原「提交并核对」按钮。候选只允许本人原会话中已就绪的 TXT、最多原有八份且总计不超过 64 KiB，给候选的仍是本轮窗口与原有讨论投影。混合引用不放宽。把当前发送的文件列表、各自范围、讨论摘要和宿主确知的用量（包括明确免模型的续读）与原阶段绑定写入现有 MySQL 步骤，不存正文或提示词。不匹配的新旧凭据不自动接管。
- **实测接回原答复**：关停独立 CLI 后，串行 Playwright MCP 用新合成两份 TXT。首轮 `run_aed4a583cb6641fba571f86523b4f474` / `trn_39657d776a3e4c95` 的真实候选入参包含短文件和长文件首段，无尾段；原 MySQL 提供短文件 0–53 已完、长文件 0–2,000 待续。刷新原 `session_8e8c7f57377b` 并点原按钮，同会话续读 `run_2d192f18fbe445249bfcbb542137c88a`；候选入参只出现尾段标记，未出现短文件或首段。QA 仅把认领缩为 50 秒、每 10 秒续租，并在真实原生回合 `trn_480d0a6551004f5a` 完成后退出。租约自然过期，替换 worker 只 GET 原回执并重核权威窗口和上一次游标，最终 `completed / terminal`。两次认领、一趟步骤、尾段仅一对读取事件；重复 Celery 投递未获认领，没有第三个原生回合。宿主首轮 2,960 token（Lead 1,001 / 候选 1,959）；尾段真实 1,629 token 仅结算一次，无 Lead 或跟进分类调用。
- **原界面、边界与清理**：重开原会话，尾段答复对应长文件 2,000–2,519，明确不是全文，短文件记录不变、两份「提交并核对」都保留；到文末继续输入原按钮文案不会重启或保存成果。另一个已登录账号读任务/事件/会话/两附件为 404/404/403/403/403，无正文。隔离验收只证明两文件这一旅程，不外推超界、不同来源类型、其他终止时机或源变化并发。257 条冻结路由逐条一致。停止隔离服务，清理两账号、三运行/会话及检查点、四份合成附件及解析/挂载文件（14 个）、专属 Redis 与两原生回合/搜索索引。默认 Agent 不切换，不部署、不推送。

**切片 T：扫描 PDF 使用原 OCR 解析，仅把可核验的窗口交给候选。**

```text
backend/
├── agent_cloud_integration/task_worker.py                [准入原 OCR 源和限定文字投影]
└── app/services/agent_runtime/media/file_store.py         [修复原失败 PDF 重试空跑]
```

```mermaid
flowchart LR
  UI[原上传和自动处理] --> Media[原文件与 Celery]
  Media --> OCR[本地真实 MinerU]
  OCR --> Catalog[(原文件解析目录和状态)]
  Catalog --> Scope[宿主 owner 会话和解析结果校验]
  Scope --> Cloud[候选只看窗口文字]
  Cloud --> Result[(原任务和会话)]
  Result --> UI
```

```mermaid
flowchart LR
  A[真实上传无文本层 PDF] --> B[原后台解析]
  B -->|未就绪或不能核验| C[保留宿主错误或原路径]
  B -->|权威解析可核验| D[按旧窗口与预算读取]
  D --> E[候选原生答复]
  E --> F[原证据卡与会话回读]
```

- **旧路径与恢复**：以 `dc10f663`、原 Vue `2212a11`、原「自动处理」上传入口作基线。独立 browser-use CLI 上传两页无文本层的合成 PDF。冷 OCR 健康检查超时，当次退回轻提取并落盘为 `failed / extract_failed`。OCR 已就绪后，原附件按钮对应的重试 API 虽返回 queued，但 worker 因没有「已截断正文」或「部分版面」直接结束，权威文件仍为 `failed / upgrade unavailable`。修复只让 `failed` PDF 走原就绪判断及重解析；再次调用同一所有者的原重试接口，真实本地 MinerU 3.0.7 经原 sidecar 落盘 316 字符，页标签为 0/1，两页特有代号均可读，文件和升级均为 ready。不是只把健康接口响应当作解析成功。
- **宿主接线与范围**：只在既有任务文档试点中准入同 owner/session 的就绪 PDF。需有原 OCR 引擎的解析产物、可核对的原上传以及每个实际页都有非空版面文字；权威正文不得是预览、截断、版面不全或等待修复。沿用最多八份、合计 64 KiB，本轮只把原有窗口投影交给候选，不发送扫描图片、PDF 字节或存储路径。沿用任务步骤、证据和用量，业务域、通用 Agent Cloud、公开路由及默认 Agent 不改。
- **真实任务与回访**：关停 CLI 后串行使用独立 Playwright MCP。新上传另一份两页无文本层的 PDF 和一份 TXT。含糊请求触发原 Lead 追问，没有候选回合；新会话明确点名两份资料后，原 `POST /api/agent/runs` 返回 201，`run_7e64117b78cb4ed9860eb1982d0cf475` 结算为 completed。真实 OCR 正文 317 字符、TXT 39 字符；原任务记录两个完整窗口、两对读取事件。原生回合 `trn_bfaba3d34cbe4aaa` 返回扫描页两个及 TXT 一个独立代号，从未把这些代号写进用户消息；真实 Qwen 用量为原 Lead 1,040、候选 1,684，共 2,724 token。权威任务与会话回读一致，刷新同一会话后答复、两份来源和各自「提交并核对」可见。未触发提交或保存，无业务成果写入。异主账号读取任务、事件、会话和两附件为 404/404/403/403/403，未返回材料内容。
- **限度与清理**：257 条冻结路由逐条一致。只证明短两页扫描 PDF 与短 TXT 的同一任务，以及原失败附件恢复；不外推 OCR 识别率、超界或版面不全的扫描件、混合业务资源、任务回执的 PDF 跨 worker 接管或语音。停隔离进程，清除本轮两账号、四会话、两任务、五上传件及其生成物、专属 Redis 记录和一个原生回合；保留原有 QA 环境。未切换默认入口、未部署、未推送。

**切片 U：语音采集记录留在宿主，先解除语音 API 对旧 Agent 执行器包的依赖。**

```text
backend/app/
├── services/voice_turns.py                [原语音记录、状态、磁盘/MySQL 与独立 schema 入口]
├── api/agent_media.py                     [三个既有语音 API 直连宿主服务]
├── __init__.py                            [宿主初始化原语音表，不经过旧媒体 schema]
└── services/agent_runtime/media/          [原归一化读宿主服务；保留旧导入兼容，不复制状态]
```

```mermaid
flowchart LR
  B[原浏览器录音与转写] --> A[原语音 API 与账号/会话]
  A --> V[(宿主语音记录 MySQL 和原文件)]
  V -->|已就绪 按原 owner/session 核验| P[原 Ask 消息准备和结算]
  V -->|失败或未就绪| F[拒绝发送 不落聊天]
  P --> R[原会话回读]
```

先用原页面和合成音频区分浏览器转写、宿主记录和旧 Ask；再移动已经存在的存储实现与建表责任，不接管浏览器识别，不新增供应商、格式、接口或数据库。原语音捕获与归属不得依赖 Agent Cloud 或其可用性；本轮不打开候选语音，也不改变任何 CPA 业务域。

- **原页面真实采集**：以 `859102fc` 和原 Vue `2212a11` 为基线，独立 browser-use CLI 登录 QA 后按原「语音输入」，Chrome 158 使用专属配置，把合成中文 WAV 作为麦克风输入。原浏览器可取得有效音频（峰值约 0.77）；原 Web Speech 结束无文字，原 API 已从 `capturing` 写成 `failed / empty transcript`，编辑器仍空。以同一账号对原 Ask 引用该失败记录，HTTP 400「语音转写尚未就绪」，会话消息 0 → 0。Chrome 报 `zh-CN` 本机语言包可下载；本机包请求在关闭前未完成。不把有麦克风信号、有浏览器 API 或发起下载当作已获得转写。
- **保留原语音协议，拆开存储归属**：三个既有语音 API 与 Flask 建表直接使用 `app.services.voice_turns`，原聊天从该服务读已经就绪的转写，原导入路径仅作兼容，共用一个实例。原 DDL、磁盘路径、MySQL 和路由契约不变。新服务单独加载不导入 `agent_runtime`，独立 Flask 启动实际发出一次原建表语句，257 条冻结路由逐条一致。
- **转写交付边界及真实回访**：关闭 CLI 后，串行用独立 Playwright MCP 重开原会话，仍可读原失败和原就绪记录。为单独验证宿主协议，在全新会话把另一份合成 WAV 经真实 Windows 中文离线识别器（仅 QA 输入，不是星途浏览器路径）得到的文本交给原语音 API。实测 `capturing → transcribing → ready`，本人但错误会话使用时 404；正确会话原 Ask 接收后只写一条含转写正文的用户消息，语音关联保留在原会话状态且不重复正文。异主已登录账号读取、更新转写及读取原会话均 403，不含正文。刷新星途会话可见转写及原答复状态：前后两次合法语音 Ask 均因模型用量不可核对而保留未完成说明，HTTP 200 不是完整答复。没有候选回合、浏览器转写成功或语音任务自动处理等效的结论。
- **收尾与门槛**：停止隔离服务、CLI daemon 和浏览器；两 QA 账号、两会话四消息、三语音记录及磁盘回执、相应 Redis 条目已清理。专属 `voice-qa-chrome` / `voice-qa-harness` 和两份合成 WAV 仍在项目 QA 目录，删除命令被工具拦截，未触及现用浏览器和原环境。默认运行时不变。若要更换转写提供方或将本机识别设为产品默认，需先确认支持范围及回退方式；在现有实际语音链、模型结算和任务交付未通过前，保留旧语音调用链。

**切片 V：隔离 QA 启动使用正确的真实模型地址，恢复语音转写进 Ask 后的结算。**

- **原路径复现**：在 `366f54a3`、原 Vue `2212a11`，从 `backend/` 用原 `Flask.run()` 启动 QA。独立 browser-use CLI 在「直接回答」提交「请告诉我怎样安排一次技能复盘」。模型标记为 `qwen-plus`，实际请求却去了 DeepSeek，返回 401；原预算门正确留下「用量不可核对」。再用同样输入、在发送前拦住非 QA 模型地址：Flask 创建 app 后又自动读取 `backend/.env`，填入隔离配置未设置的地址和 failover。未再次向错误地址发送，日志不含凭据值。
- **最小修复**：仅 `backend/app/config.py` 的 `CPA_ENV_FILE` 分支禁用 [Flask 后续自动 dotenv 加载](https://flask.palletsprojects.com/en/stable/cli/#disable-dotenv)，继续显式加载指定 QA 文件及原白名单。未修改任何日常配置、预算门、提供方适配器、CPA 业务域或 Agent Cloud。若用外层 `flask run` CLI，它可在加载 app 前读取 dotenv；隔离执行仍应在调用 CLI 前显式设置 `FLASK_SKIP_DOTENV=1`。
- **真实结算与回读**：关停 CLI 后串行 Playwright MCP，在原页面同题重放，Qwen `qwen-plus` 确实到达 DashScope 并返回 `2,615 + 464 = 3,079` token。原会话保存三步复盘答复，刷新后显示，同账号旧基线仍为未完成说明。另在新会话使用切片 U 合成音频经真实 Windows 离线识别重新获得转写，走原「语音记录 → Ask」协议；实际 `qwen-plus` 结算 `2,615 + 487 = 3,102` token，原会话保留语音关联且只记录一次转写，刷新后的答复与原 Ask 一致。未登录均 401，未返回正文。第二账号注册被原限流拒绝，不计作异主验收。没有保存业务成果或候选回合。
- **限度和清理**：257 条冻结路由逐条一致。此切片只恢复宿主转写就绪后的 Ask；原浏览器 Web Speech、语音任务和候选语音未验收。停止隔离 Flask/Vite/CLI 浏览器，清除一账号、四会话八消息、一条语音及其磁盘回执、八条 Redis 会话记录；只复用已有合成音频和浏览器配置，未触碰日常数据。默认运行时未切换。

**切片 W：静态专家角色页面不再加载旧执行器，删除无剩余调用方的角色适配器。**

```text
backend/
├── config/role_loader.py                           [原 YAML 的问候语与知识文本格式]
├── app/api/roles.py                                [既有角色 GET 直接读配置；POST 保持原授权和未接入语义]
└── app/services/agent_runtime/role_runtime.py       [已删除；原读取方均迁出，未接入的对话不再保留假入口]
```

- **基线**：`9fda2788`、原 Vue `2212a11`，独立 browser-use CLI 登录新合成学生，从 `/app/student/roles` 看到三张角色卡，进入「王芳」查看原问候语。真实 Flask 启动时已导入 `ModeRuntime`；访问问候语、已有知识主题，甚至查询不存在的知识主题，都会构造该执行器。有效角色无会话提交仍为 `501 / ROLE_CHAT_NOT_WIRED`，旧页面发送带未建立的会话 ID，返回 404；二者未产出会话或运行。
- **等效替换**：把问候语与知识项目的原格式移回现有静态角色读取器，HTTP 路由、返回字段、空值和 404 均不变。业务域、Agent Cloud、角色配置内容和前端不改；没有把静态角色当成已接入的专家会话，也不改变「自动处理」或原 Agent 协作组。
- **真实验证**：关停 CLI 后，用独立 Playwright MCP 登录并重放原目录、角色切换、问候语及刷新。Flask QA 禁止导入旧 `ModeRuntime`、已退役角色适配器及候选进程入口，也禁了模型网络调用；原页面仍显示和基线一致的三张卡及问候语。目录、详情、问候语、知识条目、缺失知识、缺失角色六个 HTTP 状态及 JSON 摘要与基线逐条一致（200/200/200/200/404/404）。页面 404 和 API 501 仍原样；MySQL 无会话、运行或成果，257 条冻结路由逐条一致。停隔离服务并清除本轮账号；复用已有 QA 浏览器目录，未写日常数据。

**退役前未覆盖的实际消费者**：

| 路径 | 当前权威与退役门槛 |
| --- | --- |
| 默认 JSON/SSE Ask 与历史 | Flask `SessionManager` 的 Redis 状态、MySQL 会话和幂等；试点已接通短会话无工具最终调用及其同键重放，并验证限定长度的长会话原生检索和原文回读。超界历史、长上下文压力、其他证据/工具组合及回退仍依赖旧运行时。 |
| 任务模式 `/api/agent/runs`、followup/control/resume 及事件 | 原 MySQL run、plan/contract revision、outbox、Celery 的 `cpa.agent.run` 认领、过期/取消和事件游标。已实证暂停/恢复、显式保存、无资料步骤接管、单份短 TXT 答复、自然语言补充修订，以及原通用任务 API 和「自动处理」分别在原单步预算内读取本人学习进度；「自动处理」另已验学习步骤和单份完整短 TXT 的跨 worker 回执接管与来源变化拒绝发布。其他带资料任务、多资源/多步骤工具、其他接管及跟进意图和故障均未等效。不换队列、不导入 SQLite。 |
| 媒体、语音、报告/规划/职业探索 | 原媒体仍负责上传、解析、挂载和回访；隔离候选已验有界 TXT 单文件两窗、双文件仅续未完成窗口和尾段回执接管，以及已就绪两页扫描 PDF 与 TXT 的同一任务。单份明确引用报告的状态/限制、目录及短章节可回读。三个语音 API 已脱离旧执行器包，使用隔离离线转写对照已验就绪后原 Ask 结算；原页面转写、语音任务和候选语音仍未等效。扫描 PDF 仍依赖原 OCR；超界或版面不全材料、PDF 回执接管、其他混合业务资源及窗口恢复边界，以及完整报告分析、规划及职业探索未等效，不能删除原模块。 |

**收尾和限度**：旧切片中标记 browser-use CLI 缺 daemon 的验证不追溯为通过。切片 O 使用项目目录下的独立 Chrome 配置及 loopback CDP 恢复 CLI，再关停该会话，串行使用独立 Playwright MCP。旧切片遗留的 `native-learning-slice`、`native-learning-browser`、`native-learning-sse`、`native-learning-durable`、`durable-worker.log` 和临时构建仍单独管理；Python 3.11 环境供后续阶段复用。默认旧运行时未切换，不部署、不推送。

---

## 本机拉取与日常开发建议

M0–M1 为基线与公共底座，M2–M7 按业务域顺序推进；M8 单列为宿主集成 Goal，不占用或替代业务域迁移 Goal。每次只推进一个活动 Goal，从已核对的实际入口、目录变动和验收场景开始，真实验收、本地提交后才结束。由用户清除的 Goal 保留已知证据及未验收结论，不当成验收完成。
