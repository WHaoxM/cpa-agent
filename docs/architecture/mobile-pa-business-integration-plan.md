# 移动端职业规划 Personal Agent 业务能力接入规划

> **定位**：打通已落地的三大平级域——[`domains/agent-cloud/`](../../domains/agent-cloud/)（通用微内核 + PA 运行时扩展）、[`domains/intel-pipeline/`](../../domains/intel-pipeline/)（公共职业情报 5 工具 MCP）、[`domains/cpa-core/`](../../domains/cpa-core/)（6 个私有职业业务域）——形成**端云共脑、边界零污染、可分阶段验收**的移动端业务接入蓝图。
>
> **前置规格**：[`docs/specs/school-context-skill.md`](../specs/school-context-skill.md)、[`docs/architecture/intel-pipeline-architecture.md`](./intel-pipeline-architecture.md)、[`docs/architecture/evals-architecture.md`](./evals-architecture.md)。

---

## 1. 三域协同全景（零源码互导，按运行时 Profile 装配）

```mermaid
flowchart TB
    subgraph Mobile["移动端 4 大轻入口（折叠 Web 端近 20 页）"]
        M1["Today 简报流<br/>GET /v1/inbox/ranked · POST /feedback"]
        M2["随手扔 & 对话<br/>POST /v1/turns (SSE) · /files/upload · /inbox/clip"]
        M3["活的职业资产台账<br/>/v1/wiki · /v1/memory · 多版本简历/漏斗"]
        M4["主动推进与提醒<br/>/v1/schedules (窗口期 / 周复盘)"]
    end

    subgraph Runtime["domains/agent-cloud/ (通用微内核 + L3 运行时增量)"]
        R1["L3 运行时扩展（已落地）<br/>InboxRanker · AsyncClip · EvidenceCardGuard"]
        R2["L3 业务 Profile 外部装配<br/>mobile_career_pa: system_prompt + implicit_context + skill_dirs"]
        R3["L0–L2 微内核（零业务代码）<br/>AgentHarness · Memory/Wiki · Scheduler · MCPGateway"]
        R1 & R2 --> R3
    end

    subgraph PublicMCP["domains/intel-pipeline/ (公共只读 MCP · 已落地)"]
        P1["intel_market_brief (30d/90d Gold)"]
        P2["intel_search_jobs (支持 stage=intern|campus_grad|experienced)"]
        P3["intel_skill_graph (公共子图 ①②③)"]
        P4["intel_project_radar (反模板 + 缺口覆盖排序)"]
        P5["intel_live_search (有Key真查并回流 / 无Key诚实拒答)"]
    end

    subgraph PrivateMCP["domains/cpa-core/ (私有业务 MCP · 待薄封装，强 owner 隔离)"]
        C1["cpa_get_workbench_profile ← career_navigation/workbench.py"]
        C2["cpa_interpret_school_context ← 只读院校知识快照 (零D1写回)"]
        C3["cpa_diagnose_resume ← career_navigation/resume_diagnostic + improvements"]
        C4["cpa_query_personal_graph ← knowledge_graph/personal_graph.py (子图④)"]
        C5["cpa_log_and_diagnose_funnel ← 投递漏斗归因决策树"]
        C6["cpa_record_learning_and_mock ← learning_growth/{learning,practice,archives}"]
    end

    M1 & M2 & M3 & M4 --> Runtime
    R3 -->|只读公共情报| PublicMCP
    R3 -->|服务端绑定 ActorScope| PrivateMCP
```

### 硬架构红线
1. **零源码互导**：`domains/agent-cloud/` 绝不 `import cpa_core` 或 `intel_pipeline`；所有垂直业务能力通过 **MCP 工具 + 声明式 Skill 目录 + 外部 Profile 配置** 在运行时挂载。
2. **服务端权威身份（Owner 强隔离）**：`cpa-core` 私有 MCP 工具绝不接受模型传入任意 `student_id`，必须由网关/运行时从 `ActorScope` 注入当前 `owner_key`（对齐 `docs/guides/p0-identity-and-result-truth.md`）。
3. **院校解读与正式计分硬隔离**：`cpa_interpret_school_context` 严格执行 [`school-context-skill.md`](../specs/school-context-skill.md) 规范，固定输出 `scoring_effect: "none"`，绝不写回 `semantic_facts.school_tier`、`school_tier_review` 或 D1 正式分。

---

## 2. 移动端 5 类人群卡点 → 三域能力映射表

| 人群阶段 | 核心卡点 | `agent-cloud` 运行时增量 | `intel-pipeline` 公共 MCP | `cpa-core` 私有 MCP（复用现有模块） | 业务 Skill（Markdown 协议） |
|---|---|---|---|---|---|
| **大一** | 信息真空，不知毕业分流与规则 | Onboarding + Today Top-3 卡片 | `intel_market_brief(stage="campus_grad")` | `cpa_get_workbench_profile`<br>`cpa_interpret_school_context` | `onboarding-career-stage`<br>`school-context-interpreter` |
| **大二** | 分不清含金量项目，不知如何做最小成品 | `EvidenceCardGuard` 三层披露 | `intel_project_radar(max_hours=20)` | `cpa_query_personal_graph`<br>`cpa_record_learning_and_mock` | `weekend-project-coach` |
| **大三** | 恐慌爆发，怕做 CRUD 套壳项目被刷 | `ProactiveScheduler` 进度打卡 | `intel_search_jobs(stage="intern")`<br>`intel_project_radar(missing_skills=...)` | `cpa_diagnose_resume`<br>`cpa_record_learning_and_mock` | `targeted-mock-interviewer`<br>`mentor-handoff-brief` |
| **大四** | 海投无反馈，分不清硬门槛 vs 可救回问题 | Today 止损建议卡 + `evidence_status` | `intel_skill_graph` (`TRANSFER` 转岗边) | `cpa_log_and_diagnose_funnel`<br>`cpa_diagnose_resume` | `funnel-triage-and-pivot`<br>`resume-jd-tailor` |
| **社会求职者** | 时间碎片、收藏消化不了、老经历难迁移 | `AsyncClipExtension`（随手扔进 Wiki + Inbox） | `intel_market_brief(stage="experienced")`<br>`intel_search_jobs` | `cpa_diagnose_resume`（多版本快照隔离）<br>`cpa_record_learning_and_mock` | `resume-jd-tailor`<br>`targeted-mock-interviewer` |

---

## 3. `domains/cpa-core/` 私有业务 MCP 薄封装清单（6 工具）

> 所有工具直接复用 [`domains/cpa-core/cpa_core/domains/`](../../domains/cpa-core/cpa_core/domains/) 已有实现，仅做薄协议适配与 `ActorScope` 校验，不另造业务引擎。

| 工具名 | 复用的 `cpa-core` 现有模块 | 核心输入（服务端注 `owner`） | 结构化输出契约 |
|---|---|---|---|
| `cpa_get_workbench_profile` | `career_navigation/workbench.py`<br>`career_navigation/verified_report.py` | `include_resume_summary: bool` | `profile_version`, 已确认学历/学校/专业/技能, 当前目标方向, `evidence_status` |
| `cpa_interpret_school_context` | `school-context-skill.md` 版本化学校快照 | `target_direction?`, `job_requirement_ref?` | `school_identity`, `institution_facts[]`, `common_context`, `job_condition`, `unresolved[]`, `scoring_effect="none"` |
| `cpa_diagnose_resume` | `document_intelligence/extraction/`<br>`career_navigation/resume_diagnostic.py`<br>`career_navigation/resume_improvements.py` | `resume_version_id?`, `target_jd_text?` | 与目标 JD 的事实边界 Diff（仅重排已有经历、禁编造）、可执行改写建议列表 |
| `cpa_query_personal_graph` | `knowledge_graph/personal_graph.py`<br>`knowledge_graph/hybrid_retrieve.py` | `target_role_id?` | 私有子图④实体、与公共 `(:Skill {skill_id})` 对齐后的缺失技能集合 $G$ |
| `cpa_log_and_diagnose_funnel` | 新增薄模块 `career_navigation/funnel_diagnostics.py` | `action (log\|diagnose)`, 投递阶段/结果 | 确定性归因：`adverse`（硬门槛受限+转岗建议）/ `recoverable_2w`（简历/面试可救回）/ `insufficient`（样本 $<5$） |
| `cpa_record_learning_and_mock` | `learning_growth/{learning,practice,archives}.py` | `record_type (project\|mock_interview\|reflection)`, 结论与薄弱点 | 持久化成长记录 ID + 同步摘要供 `agent-cloud` 写入 `wiki/interviews/weaknesses.md` |

---

## 4. 移动端业务 Skills 目录规划（声明式 Markdown，由 `agent-cloud/runtime/` 加载）

建议作为独立只读 Skill 包（例如 `domains/cpa-core/skills/`，通过 `AgentProfile.skill_dirs` 挂载，不混入 `agent-cloud` 源码）：

1. **`onboarding-career-stage/SKILL.md`**：3~5 轮低焦虑结构化提问（调 `ask_user`），识别阶段（大一~社招）并初始化 `USER.md`，不要求用户自己会提问。
2. **`school-context-interpreter/SKILL.md`**：绑定 `cpa_interpret_school_context`，严格区分“学生资料事实 / 院校标签事实 / 社会一般语境 / 指定岗位条件”，禁止编造名单或输出 D1 分数。
3. **`resume-jd-tailor/SKILL.md`**：先调 `cpa_diagnose_resume` + `intel_market_brief`，只做已有经历的 STAR 量化与关键词对齐，输出新版本存入 `wiki/resumes/<role_slug>.md`，绝不覆盖主档案。
4. **`targeted-mock-interviewer/SKILL.md`**：3 层递进拷打状态机（`L1 项目背景 → L2 架构权衡/边界 → L3 故障排查/底层原理`），结束调 `cpa_record_learning_and_mock` 沉淀薄弱点。
5. **`mentor-handoff-brief/SKILL.md`**：把用户背景、当前项目、模拟面薄弱点与 3 个最值钱的卡点压缩成 1 页结构化交接单，供真人学长/导师直接接手。

---

## 5. 分阶段接入里程碑与验收门禁（P0 → P3）

| 阶段 | 交付范围 | 必须通过的真实链路验收（对齐 `evals/`） |
|---|---|---|
| **P0：只读档案与院校解读闭环** | 1. 实现 `cpa-core` 私有 MCP 只读 3 工具（`workbench_profile` / `school_context` / `personal_graph`）<br>2. 编写 `onboarding-career-stage` + `school-context-interpreter` Skills<br>3. 提供移动端运行时装配 Profile（挂 `intel-pipeline` + `cpa-core` MCP） | • 跨租户隔离：非 owner 读不到私有档案<br>• 院校红线：同名歧义/名单未覆盖标 `unknown`，`scoring_effect=="none"` 且不改动 D1 表<br>• `evals/` 新增 Suite B 院校边界回归用例全绿 |
| **P1：简历定向改写与靶向模拟面** | 1. 接入 `cpa_diagnose_resume` 与 `cpa_record_learning_and_mock`<br>2. 编写 `resume-jd-tailor` + `targeted-mock-interviewer` + `mentor-handoff-brief` Skills | • 简历改写事实边界门禁（编造未做过的技术栈在 HealthBench Rubric 触发 `-10` 重罚）<br>• 模拟面薄弱点正确落盘 `learning_growth` 与 `wiki/interviews/` |
| **P2：大四漏斗止损与收藏回流闭环** | 1. 实现 `career_navigation/funnel_diagnostics.py` + `cpa_log_and_diagnose_funnel`<br>2. `AsyncClipExtension` 对已脱敏公开岗位可选异步推 `intel-pipeline` `/v1/ingest/backfill` | • 样本 $<5$ 强制返回 `insufficient`<br>• 硬门槛受限自动联动 `intel_skill_graph` 给转岗路径<br>• 随手扔收藏经 HTTP `/v1/inbox/clip` 真实落 Wiki 并出现在 `/v1/inbox/ranked` |
| **P3：真库 + 真模型端到端验收** | 1. 本地 Docker 联调（MySQL `13306` / Neo4j `17687` / Redis `16379`）<br>2. `evals/` 接入真实 `EVAL_TARGET_MODEL` + 异构 `EVAL_JUDGE_MODEL` 跑 `k=3` | • `evals/` Suite A 回归集 `pass^3 == 1.0`<br>• Suite B 职业规划集输出完整 `pass@3`、`pass^3`、HealthBench $s_i$ 与 `inspect view` 轨迹报告 |
