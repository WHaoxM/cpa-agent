# 老 `backend/` 按业务域渐进式重构执行计划（本机分步版）

> **核心原则**：拒绝“一口气大爆炸”，**按业务域逐个剥离、每拆一个域提交一个可回滚的绿灯 Commit**。
> 通用 Agent OS 底座 [`domains/agent-cloud/`](../../domains/agent-cloud/) 已经独立成型并验收通过，本计划专门指导你在本地电脑（`mkg` conda 环境 + Docker MySQL/Neo4j/Redis）一步一步把老 `backend/` 拆成干净的 **`domains/cpa-core/`** + 公共基础设施层 **`packages/python/cpa_platform/`**，最终再与 `domains/agent-cloud/` 完成桥接。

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

统一测试命令（使用权威 `mkg` conda 环境）：
```powershell
conda activate mkg
python -B -m pytest backend/tests
```

---

## 分步执行清单（每次只做一个 Milestone，绿灯就 Commit）

### Milestone 0：基线锁定 + 清理 27 个零引用死文件（~1 小时）
**目标**：先减重，零逻辑改动，锁定所有现有路由不丢失。

1. **导出 Flask 路由快照**（作为后续每一步回归对比基准）：
   ```powershell
   python -c "from backend.app import create_app; app = create_app(); print('\n'.join(sorted(f'{sorted(r.methods)} {r.rule}' for r in app.url_map.iter_rules())))" > docs/archive/route_snapshot_before_refactor.txt
   ```
2. **删除已审计确认的 27 个零引用死文件**（删除前可 `rg` 二次复核无引用）：
   - `backend/app/utils/`（9 个）：`agent_loop_v2.py`、`event_sourcing.py`、`file_utils.py`、`mcp_adapter.py`、`plugin_system.py`、`session_queue.py`、`skill_normalizer.py`、`skill_system.py`、`state_management.py`
   - `backend/app/services/agent_runtime/agent_loop_integration.py`（1 个）
   - `backend/app/models/` 中 10 个零引用旧模型（先用 `rg` 确认在 `backend/app/` 与 `backend/tests/` 均无导入）
   - `backend/app/schemas/` 中 7 个零引用旧 Schema（同上二次复核）
3. **验收**：`python -B -m pytest backend/tests` 全绿 + 路由快照一致 → `git commit -m "chore(backend): remove 27 dead files and capture route baseline"`。

---

### Milestone 1：斩断两个隐藏循环依赖（抽出 L0 `cpa_platform` 最小骨架）（~2 小时）
**目标**：解决老 `backend/` 里导致所有模块缠死在一起的两大元凶，**先不动任何业务代码逻辑**。

1. 新建 `packages/python/cpa_platform/`：
   - **`auth_context/`**：从 `backend/app/api/_helpers.py` 抽离 `Principal` 与 `RequestScope`（斩断 9 处 `tools/middleware -> api` 反向依赖），原 `_helpers.py` 保留 re-export 兼容；
   - **`jobs/`**：从 `backend/app/services/agent_runtime/media/jobs.py` 抽离共享 `celery_app`（斩断 7 个业务任务文件被迫依赖 `agent_runtime` 的循环），原文件保留 re-export；
   - **`config_runtime/`**：迁入 3 个纯通用引擎（`loader`、`prompt_loader`、`integration_loader`），不含任何业务 Prompt/词典/规则资产。
2. **验收**：`pytest backend/tests` 全绿 + 确认 `backend/app/services/` 下非 Agent 文件不再 `import agent_runtime` → Commit。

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
**目标**：用我们已经做好的 `domains/agent-cloud/` 替换掉老的 32k LOC `backend/app/services/agent_runtime/`。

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

1. 拉取云端最新分支后，先在本地把 `domains/agent-cloud/` 跑绿：
   ```powershell
   cd domains/agent-cloud
   python -m venv .venv
   .venv\Scripts\pip install -e ".[dev]"
   .venv\Scripts\pytest -v
   ```
2. 按 **M0 → M1 → M2 → … → M8** 顺序推进，**绝不同时动两个业务域**；每个 Milestone 结束立刻跑 `pytest` 并 commit，出问题随时 `git revert` 单个 Milestone。
