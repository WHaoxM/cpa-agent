# CPA-Agent Agent Guide

## Current Project Truth

CPA-Agent is currently a competition/research-oriented open-source project with:

- a Flask backend core that is being hardened for real local deployment;
- a Vue frontend demo that still uses local mock data unless a task explicitly asks for backend integration;
- configuration loaders for rules, prompts, dictionaries, integrations, schemas, workspace seeds, and branding;
- a narrowed workspace runtime boundary: only rules overrides and prompt tone overrides are treated as live capabilities.

Do not assume every document in `docs/` is current. Prefer this file, `CONTEXT.md`, `docs/README.md`, and accepted ADRs as navigation entry points.

## Canonical Context Files

Read these first when planning non-trivial work:

1. `CONTEXT.md` — domain glossary, accepted language, project decisions, current phase notes.
2. `docs/README.md` — documentation map and freshness policy.
3. `docs/adr/` — durable architecture decisions.
4. `README.md` — public-facing project overview; verify claims against code before relying on it.

## Runtime Environment (Read Before Running Anything)

Before executing any backend command or test, read the **运行环境（Agent / 开发者必读）** section in `README.md`. Key facts:

- The authoritative backend runtime is the conda env **`mkg`** (Python 3.10). The default `python` on PATH (system Python 3.11) has **no project dependencies** — running tests with it fails immediately with `ModuleNotFoundError: No module named 'flask'`. The `cpa-agent` conda env (Python 3.11) is incomplete (no langgraph) and must not be used.
- Run tests from the repo root with the `mkg` env: `python -B -m pytest backend/tests`. Windows fallback without `conda` on PATH: `D:\Miniconda\miniconda3\envs\mkg\python.exe -B -m pytest backend/tests`.
- DB-backed integration tests require the docker containers (MySQL `localhost:13306` / Neo4j `localhost:17687` / Redis `localhost:16379`). When they are down, expect connection-refused failures in `test_hybrid_retrieve_explain.py` and `test_demo_endpoints.py`.
- Repo-root `.env` currently sets `CPA_DEMO_MODE=false` (strict mode): user-resource APIs require an auth Principal or they return 401.

## Working Rules

- Use `rg` / `rg --files` for discovery.
- Use `apply_patch` for file edits. Do not use shell commands to modify files.
- **Agent 基础能力开源优先（硬规则）**：修改 Agent 数据流、工具协议、文件/多模态解析、任务状态、上下文管理、token 预算、压缩、权限或错误处理前，先检查项目现有实现与可获取的成熟开源 Agent 实现（本机参考快照有 `opencode/`、工作区外 `_agent_reference/codex/`，均不随本仓分发），记录所参考的仓库、commit 或发布版本、具体模块及适配边界。优先直接复用经过验证的库、协议和状态机，以薄适配层接入本项目；不得在已有成熟方案可用时另造平行的通用轮子，或仅凭直觉重写其核心数据流。确需自实现时，先写明现成方案不适用的具体约束与验证证据。不得把“照抄”理解为忽略许可证、项目业务边界或运行时验证。
- **复用验收门槛**：每次 Agent 基础能力改造都要以实际请求链路证明输入、状态转移、预算/截断、工具输出和最终结果；超预算或部分解析必须显式标记并提供继续读取/重试路径，不能静默丢内容、假称全文或只用源码推断运行效果。
- **Encoding (Windows / PowerShell 5.1) — read this first, see `docs/guides/windows-powershell-encoding.md`:**
  - Repo text files are all UTF-8 and are NOT corrupted. Mojibake you see in the terminal is a PowerShell 5.1 decoding artifact, not a file problem.
  - Read file content with the Read/Edit tools, or `Get-Content -Encoding UTF8 <file>`. Do **not** use bare `Get-Content` / `type` / `cat` to read Chinese text — PS 5.1 decodes as ANSI/GBK and shows garbage.
  - When running Python/native commands, set the UTF-8 preamble first:
    `[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; $OutputEncoding = [System.Text.Encoding]::UTF8; $env:PYTHONUTF8='1'`
  - Never "fix" a garbled file by re-encoding its bytes; first verify with a UTF-8 decode check (see guide).
- Treat the worktree as dirty. Do not revert unrelated changes.
- Do not expand workspace features unless the task explicitly asks for it. Current live workspace boundary is:
  - `workspace/<id>/overrides/rules.yaml`
  - `workspace/<id>/overrides/prompts/<prompt_id>/tone.md`
- `workspace/seeds` and `workspace/branding` are deferred loader/sample capabilities, not live product promises.

## AI-Era Software & Code Design Rules

Distilled from open-source standards: [`humanlayer/12-factor-agents`](https://github.com/humanlayer/12-factor-agents) (Apache-2.0), Anthropic *Building Effective Agents*, OpenAI / Martin Fowler *Harness Engineering*, and Karpathy *Software 3.0*:

- **Less Is More（Skill + MCP 优先，反过度设计）**：凡是能用「1 个干净的 MCP 工具（清晰结构化 I/O）+ 1 段 Skill 指令 + 真实数据上下文」解决的业务能力，绝不写零碎的控制流状态机或硬编码业务护栏。
- **故障溯源与反安全表演（Anti-Bloat & No Security Theater）**：代码级硬拦截只保留真正威胁系统的底线（身份/租户隔离、资金与交易幂等、架构隔离防密钥接触、未授权不强爬私网）；**绝不写土正则或凭空臆想的预防性规则**——每新增一条硬规则都必须可追溯到一次真实故障。公网内容审核直接接正规第三方安全 API，密钥保护靠架构隔离与出口脱敏（`packages/python/cpa_platform/redaction.py`）。
- **机械验证优于文字说教（Harness Engineering：`Agent = Model + Harness`）**：用强类型检查（`tsc --noEmit`）、AST 架构边界守卫、JSON Schema 契约（`packages/contracts/`）和快速单测（`./scripts/check_all.sh`）强制保障边界，保持规则文档精炼高信噪比。
- **人机协同与显式控制（12-Factor Factors 3, 4, 7, 12）**：自己掌控上下文窗口与 Prompt；工具保持纯结构化输出；遇到需用户确认的柔性判断（如简历新增亮点）通过工具/UI 标为待确认交由人决定，而非硬拦截；核心编排与状态转移尽量保持无状态纯函数 `(state, event) -> next_state`，便于单测与回放。
- **零跨域源码互导**：跨 `domains/*` 禁止直接源码导入；无业务通用原语单向下沉至 `packages/`，跨语言域仅通过 `packages/contracts/*.schema.json` + MCP / HTTP JWT / 事件流协作。

## Documentation Maintenance Rules

When changing code behavior, update docs in this order:

1. `CONTEXT.md` only if a domain term, accepted boundary, or phase decision changed.
2. ADR only if the decision is hard to reverse, surprising without context, and involved a real trade-off.
3. `docs/README.md` if document ownership, freshness, or navigation changes.
4. A focused guide under `docs/guides/`, `docs/runbooks/`, `docs/specs/`, or `docs/architecture/` when maintainers need procedures or structure.
5. `README.md` only for public-facing setup/status claims.

Archive old material instead of silently deleting it. Use `docs/archive/YYYY-MM/` for stale generated docs, old diagrams, and one-off notes that are no longer source of truth.

## Project Priorities

Current hardening priority:

1. Make the default backend path runnable: app creation, blueprint registration, LangGraph default chat, and basic health checks.
2. Align README / deployment docs / code reality.
3. Add smoke tests for startup, routes, prompt registry, and core pipeline entry points.
4. Clean repository hygiene: ignore env files, caches, model artifacts, generated docs, and temporary Word revisions.
5. Only then consider deeper refactors or frontend-backend integration.

## Backend Experience-Driven Acceptance

- Do not call a backend change "done" from source inspection, a green unit test, HTTP 200, or an Agent reply alone. State exactly which user-visible path and authoritative result were verified, and distinguish real services from substitutes.
- For each iteration, inventory registered backend entrypoints before choosing a narrow defect. Deeply verify currently used paths; for legacy/deferred paths, prioritize authorization, incorrect data or mutations, and false success. Do not expand deferred features merely to make an endpoint return 200.
- Reproduce a concrete failure before changing code. Keep one-variable probes and a regression test, make the smallest correction, then replay through the actual HTTP route. For writes or task results, verify the owner-bound database/file/task state or prove that a rejected request never reached persistence.
- Report the exact old/new behavior, test command and result, runtime dependencies/substitutes, and remaining unverified scope. If MySQL, Redis, Neo4j, OCR, or a real model was unavailable, mark the affected acceptance as partial rather than silently replacing it with a mock.
- Fix clearly reproduced, bounded defects without waiting for per-defect triage. Escalate a product-contract choice or a broad redesign instead of guessing. Keep an explicit queue of findings; one fixed path never implies all secondary routes have been audited.

## Frontend Boundary

`cpa-xingtu/` is currently a mock-data frontend demo. Its own `cpa-xingtu/AGENTS.md` is authoritative for frontend-only work.

Do not introduce real API calls into the frontend unless the user explicitly asks for integration work and backend endpoint contracts are verified.

