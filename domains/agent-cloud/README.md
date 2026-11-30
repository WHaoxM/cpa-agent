# `domains/agent-cloud/` — Standalone Agent OS

一个**零业务耦合、插件化、可直接运行**的生产级 Agent 底座。

核心算法与子系统直接提炼自 **`openai/codex`**、**`deepseek-ai/deepseek-harness`**、**`NousResearch/hermes-agent`** 与 **Claude Code Harness**（详见 [`UPSTREAM_PROVENANCE.md`](UPSTREAM_PROVENANCE.md)）：
- **微内核生命周期钩子与可插拔扩展（`contracts/hooks.py` + `kernel/hooks.py` + `runtime/extensions/`）**：Waterfall 链式中间件（`pre_step` / `before_model` / `pre_tool_use` / `post_tool_use`）+ 串行目标校验钩子（`turn_stopping`）；内核零感知具体插件，内置可选扩展（`RepeatToolGuardPlugin`、`TodoPlugin`、`WorkspacePlugin`）与外部业务插件统一通过 `contracts.Plugin` SPI 在 `runtime/` 装配挂载。
- **并发读 / 独占写工具调度（`kernel/tool_executor.py`）**：同一步连续 `READ_ONLY` 工具并发执行并保序返回，`MUTATING`/`EXTERNAL` 工具串行独占执行 + 单工具超时熔断。
- **Head+Tail 双预算截断 + 自动 Spill 落盘（`services/files/spill.py`）**：超大工具输出自动写入 owner-scoped `DocumentService`，只回传头尾预览 + `file_id` 指针，绝不静默丢内容。
- **三段式分级压缩（`kernel/compaction.py`）**：Stage 1 旧工具结果剪枝 → Stage 2 Tool-Call/Result 成对平衡校验 → Stage 3 LLM 语义摘要（防空摘要覆写 + 确定性回退）+ 手动 `/compact`。
- **Hermes 风格双写记忆与跨会话 FTS5 召回（`services/memory/` + `services/storage/`）**：SQLite `memory_entries` + `memory_revisions` 与 `USER.md`/`MEMORY.md` 双写镜像、安全注入扫描、线程级 Frozen Snapshot 保 KV Cache、SQLite FTS5 + 中文回退 `session_search`、`ExternalMemoryProvider` 外部记忆插槽。
- **生产级 MCP 网关（`services/tools/mcp_gateway.py`）**：标准 `mcp__<server>__<tool>` 命名、支持 `stdio` & `streamable-http`、`on-demand` 按需加载工具、MCP Resources 发现与读取、`mcp.yaml` 声明式配置 + HTTP 动态热挂载/热卸载。
- **Deny-first 治理与会话临时授权（`services/governance/policy.py`）**：`readonly / default / auto`、显式拒绝优先于一切钩子与授权、人工审批中断与重启恢复、`scope="session"` 授权仅驻内存不跨重启持久化。

---

## 目录结构（严格 5 层单向无环 DAG）

```text
domains/agent-cloud/
├── contracts/    # [L0] 纯契约与 SPI：ActorScope · Thread/Turn · ItemEvent · ToolSpec · HookRegistrar/Plugin SPI
├── services/     # [L1] 能力服务：model(+retry) · storage(SQLite WAL+FTS5) · memory · files(+spill) · skills · governance · tools(+MCP)
├── kernel/       # [L2] 微内核引擎：AgentHarness · PluginHost(hooks) · ParallelToolExecutor · ContextBuilder · 3-Stage Compaction · Subagent
├── runtime/      # [L3] 组合根与默认装配：AgentCloudRuntime · AgentProfile · extensions/[guards,todo,workspace] · sample_skills
├── edge/         # [L4] 协议入口：FastAPI (HTTP + 真增量 SSE + /memory + /mcp/servers + /compact + /todos + 审批/取消/游标回放) + 交互式 CLI
└── tests/        # 全链路自动化验收（含 AST 架构守卫 & 真实 stdio MCP Server 联调）
```

> 架构红线由 [`tests/test_architecture_boundaries.py`](tests/test_architecture_boundaries.py) 自动守护：禁止引用老 `backend/` 或 `app.*`，禁止出现顶层 `apps/` 与 `plugins/` 目录，严禁 `kernel/` 反向依赖 `runtime/` 或具体扩展。
> 真正的垂直业务 App（如未来的职业规划 Personal Agent、高校顾问等）与业务插件均住在 `domains/agent-cloud/` **之外**，通过 `AgentProfile`、`Plugin` SPI 与 MCP 接入底座。

---

## 快速启动

### 1. 安装依赖（Python 3.11+）

```bash
cd domains/agent-cloud
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

### 2. 运行全量自动化验收

```bash
.venv/bin/pytest -v
```

### 3. 连接真实模型（DeepSeek / Qwen / OpenAI / Ollama）

```bash
export AGENT_LLM_API_KEY="your-api-key"
export AGENT_LLM_BASE_URL="https://api.deepseek.com/v1"
export AGENT_LLM_MODEL="deepseek-chat"   # 或 deepseek-reasoner / qwen-plus
```

**交互式 CLI（自带公开 MCP 试用包 `mcp.public.yaml`、运行态数据默认落 `~/.agent-cloud/` 不污染源码）**：
```bash
.venv/bin/python -m edge.cli --workspace ~/.agent-cloud/workspace --mcp-config ./mcp.public.yaml
```

**独立 HTTP + SSE 服务**：
```bash
export AGENT_CLOUD_ALLOW_DEV_ACTOR=true
export AGENT_CLOUD_WORKSPACE_ROOT=~/.agent-cloud/workspace   # 可选：启用沙箱工作区插件
export AGENT_CLOUD_MCP_CONFIG=./mcp.public.yaml              # 预置 5 个零 Key 公开 MCP（deepwiki/context7/gitmcp/time/fetch）
.venv/bin/uvicorn edge.http_api:create_app_from_env --factory --host 127.0.0.1 --port 8010
```

### 4. 一等公民 Memory（两层 + LLM Wiki）、多模态附件与 MCP 入口

- **两层记忆 + LLM Wiki 落库位置**：
  - 所有线程、回合、事件、FTS5 索引、`memory_entries`/`memory_revisions`、`wiki_pages`/`wiki_revisions`/`wiki_fts`、`thread_todos`、`audit_events` 全部落库在 `<data_dir>/agent_cloud.db`（SQLite WAL）。
  - 同时镜像可读 Markdown 到 `<data_dir>/memory/<tenant>/<user>/{USER.md, MEMORY.md, wiki/INDEX.md, wiki/LOG.md, wiki/<domain>/<slug>.md}`。
  - 每轮结束后后台异步自动提炼（按用户串行队列，可通过 `AGENT_REFLECT_MODEL` 指定低成本小模型，或设 `AGENT_CLOUD_AUTO_REFLECT=false` 关闭）。
- **Memory & LLM Wiki HTTP 接口**：
  - `GET /v1/memory` · `POST /v1/memory/{user|memory}/entries` · `POST /v1/memory/{user|memory}/rollback`
  - `GET /v1/wiki` · `GET /v1/wiki/search?q=...` · `GET/POST /v1/wiki/pages/{domain}/{slug}` · `POST /v1/wiki/pages/{domain}/{slug}/rollback`
  - `GET /v1/memory/reflections` · `POST /v1/memory/reflect`（手动触发反思提炼）
  - `GET /v1/sessions/search?q=...`（SQLite FTS5 + 中文回退跨会话搜索）
- **多模态与文档上传接口**：
  - `POST /v1/files/upload`（multipart 上传 PDF / DOCX / XLSX / HTML / TXT / MD / CSV 或 PNG / JPG / WEBP / GIF；图片按 `sha256` 内容寻址落盘，支持原生多模态透传或 `AGENT_VISION_MODEL` 辅助视觉转写）
  - `GET /v1/images/{attachment_id}`（查看图片元数据与缓存的视觉摘要 `vision_summary_file_id`）
- **结构化交互与富卡片接口（Codex `request_user_input` 风格）**：
  - 内置 `ask_user`（支持多选/自定义输入/隐私字段脱敏，SQLite 持久化跨重启恢复）与 `emit_card`（计划卡/清单卡/对比卡原生 SSE 事件 `ui_card`）
  - `POST /v1/turns/{turn_id}/input` · `POST /v1/turns/{turn_id}/input/stream`
- **主动触发、定时任务、心跳与收件箱（Hermes `cron/` 风格）**：
  - 内置 `schedule_task`（Agent 可在对话中自主创建 `interval` / `cron` / `once` / `heartbeat` 任务，IANA 时区钉死、发前推进账本至多一次、无头只读、`HEARTBEAT_OK` 静默降噪）
  - `GET/POST /v1/schedules` · `POST /v1/schedules/{id}/{pause|resume|run}` · `DELETE /v1/schedules/{id}`
  - `GET /v1/inbox` · `POST /v1/inbox/{id}/read`
- **MCP 动态管理接口**：
  - 公开零 Key 试用包：[`mcp.public.yaml`](mcp.public.yaml)（预配 `deepwiki`、`context7`、`gitmcp`、`time`、`fetch`）
  - 最小模板配置：[`mcp.example.yaml`](mcp.example.yaml)（本地 Demo Server + 自定义模板）
  - `GET /v1/mcp/servers` · `POST /v1/mcp/servers`（运行时热挂载） · `DELETE /v1/mcp/servers/{name}`（热卸载）
