# 职业规划 Personal Agent：架构、数据、产品体验与评测蓝图

> **定位**：本蓝图承接已完成的通用底座 [`domains/agent-cloud/`](../../domains/agent-cloud/) 与本机业务域拆分计划 [`backend-domain-refactor-plan.md`](./backend-domain-refactor-plan.md)，系统定义**数据采集与分析、Personal Agent 产品内容架构、AI↔真人/社区/B 端演进、以及 4 层 Eval 评测优化体系**。
>
> **架构铁律**：通用 Agent OS 能力永远留在 `domains/agent-cloud/`；所有职业规划人设、领域 Skills、业务 MCP、数据管道与评测题集均位于 `agent-cloud` **之外**，通过 `AgentProfile`、`Plugin` SPI、MCP 与 `ImplicitContextProvider` 装配接入。

---

## 1. 全局全景图（飞轮与系统边界）

```mermaid
flowchart TB
    subgraph Client["前端触达层（C端学生 / 未来移动端 / 微信轻触达 / 未来B端高校）"]
        UI_Today["今日行动流 (Today Feed) + Career Brief"]
        UI_Modules["探索 / 成长 / 成果 三大业务表面 (透传 ImplicitContextRef)"]
        UI_Chat["随手扔 + 结构化交互 (ask_user / emit_card)"]
    end

    subgraph AgentCloud["domains/agent-cloud/（通用 Personal Agent OS 底座，零业务耦合）"]
        L4["edge: HTTP/SSE + CLI + Upload + Wiki/Schedule/Inbox API"]
        L3["runtime: AgentCloudRuntime + AgentProfile + extensions"]
        L2["kernel: AgentHarness + PluginHost + ParallelTools + 3-Stage Compaction"]
        L1["services: Model(+Aux Vision/Reflect) · SQLite WAL+FTS5 · Two-Tier Memory(USER/MEMORY + LLM Wiki) · Multimodal · MCPGateway · ProactiveScheduler"]
    end

    subgraph CareerDomain["domains/cpa-core/（职业规划垂直业务域 + agent_bridge）"]
        Bridge["agent_bridge: Career Profile · Vertical Skills · ImplicitContextProvider · Business MCP Server"]
        Biz["6 业务域: identity · document_intelligence · knowledge_graph · career_intelligence · career_navigation · learning_growth"]
        Human["真人导师交接简报 · 开源实战项目剧本 · 社区脱敏反哺"]
    end

    subgraph DataLayer["双轨数据采集与分析管道"]
        Bronze["Bronze 原始情报 (Bocha/Tavily + RSS + Fetch + GitHub MCP)"]
        Silver["Silver 事实层 (MySQL: job_postings / market_signals / learning_projects)"]
        Gold["Gold 分析与图谱 (SQL 聚合指标 + Neo4j 技能-岗位-项目图谱)"]
    end

    subgraph EvalLayer["evals/（4 层评测与持续优化飞轮）"]
        Eval["L1 轨迹/护栏 → L2 记忆/Wiki → L3 职业 Rubric 裁判 → L4 线上 Bad Case 回归"]
    end

    Client --> L4
    Bridge -.->|运行时注入 Profile/Skills/MCP| L3
    L1 <-->|MCP 只读/写工具| Bridge
    Bridge --> Biz
    Biz --> Gold
    Bronze --> Silver --> Gold
    Human -->|脱敏经验回流| Bronze
    AgentCloud -->|ItemEvent / Audit / Wiki Revisions| Eval
```

---

## 2. 数据采集与分析架构（双轨制 + 三层管道）

### 2.1 为什么采用“后台 Agent 采集 + 前台实时补漏”双轨制
- **轨道 A（后台定时“情报采集 Agent”）**：复用 `ProactiveScheduler` + MCP（`Bocha/Tavily` 联网搜索 + 技术/求职 RSS + `fetch` + `GitHub`），按天/按周定时抓取并按 Pydantic Schema 抽取结构化事实。解决传统爬虫 DOM 易碎问题，同时避免前台慢、随机性高、重复烧 Token。
- **轨道 B（前台对话“实时长尾补漏”）**：对话中优先毫秒级查轨道 A 的聚合快照与图谱；仅在遇到极新/长尾问题（如某公司本周刚发布的面经或岗位）时调 `live_intel_search` 实时抓取，并将结果异步回流至 Bronze 层。

### 2.2 冷启动情报源组合（高信噪比、低合规风险）
1. **现有清洗 JD 底库**（`cleaning_data/`）：作为初始岗位与技能基座；
2. **联网搜索 MCP**（Bocha / Tavily）：补充实时行业动态、校招时间线与长尾面经；
3. **技术与求职 RSS / 官方博客**（牛客/掘金/V2EX/头部技术博客与官方校招公告）；
4. **GitHub 生态**（Trending、优质开源实战项目、文档经 DeepWiki/Context7 读取）。

### 2.3 Medallion 精简三层数据模型

| 层级 | 存储介质 | 核心表 / 数据结构 | 铁律 |
|---|---|---|---|
| **Bronze（原始情报）** | 对象存储 / MySQL 原始表 | `url`, `source_type`, `raw_text`, `fetched_at`, `content_sha256` | 绝不直接把原始大网页塞进前台对话 Prompt |
| **Silver（结构化事实）** | MySQL | `job_postings`（岗位族/城市/薪资/归一化 `skill_ids[]`/URL/日期）<br>`market_signals`（地域/行业/主题/情感/论点/URL）<br>`learning_projects`（GitHub 仓库/难度/对应技能/预计学时） | **简历抽取与岗位采集必须共用同一套“标准技能词表”**，保证图谱对齐 |
| **Gold（聚合指标与图谱）** | MySQL 快照 + Neo4j | `region_role_metrics`（城市×岗位样本量、薪资 P25/P50/P75、Top 15 技能频次、30 天变化）<br>Neo4j：`(:Role)-[:REQUIRES {weight}]->(:Skill)<-[:PRACTICES]-(:Project\|:Course)` | **数字统计必须由确定性 SQL/Python 计算**，绝不让 LLM 凭印象估算比例 |

### 2.4 暴露给 `agent-cloud` 的 4 个业务 MCP 工具契约
位于 `domains/cpa-core/agent_bridge/mcp_server.py`：
- `market_region_brief(region, role_family, window_days=30)`：返回聚合统计指标 + 代表性舆情摘录（强制附带样本量、时间窗口与来源 URL）；
- `search_jobs(region, role_family, user_skills, limit=10)`：返回匹配岗位 + 已具备/缺失技能逐项对比；
- `query_skill_graph(target_role, user_skills)`：从 Neo4j 返回最短技能补齐路径 + 对应 GitHub 开源实战项目/课程；
- `live_intel_search(query, freshness="week")`：实时长尾检索（带来源链接），结果异步回流 Bronze 层。

---

## 3. Personal Agent 产品与内容架构（对标 Today AI，打透垂直职业场景）

### 3.1 吸收 Today AI 的 4 个精华 + 垂直赛道的天然护城河
- **值得借鉴的 4 点**：
  1. **首屏“建关系”Onboarding**：60 秒完成称呼、搭子风格（如“严厉面试官”或“温和学长”）、目标阶段与首份简历导入，不甩空白聊天框；
  2. **Career Brief + 个人任务网**：把记忆、日程 DDL、未完成计划与岗位流串成一张网，“早你一步发现风险与机会”；
  3. **高频轻触达入口**：未来可借微信服务号/小程序做 Brief 推送与语音/截图随手记，降低独立 App 召回门槛；
  4. **敏感动作人机确认**：AI 准备好草稿与方案，关键操作（如向导师发送交接简报、写入外部状态）留给人点最后一下（复用 `APPROVAL_REQUIRED`）。
- **相对通用生活 PA 的结构性优势**：通用生活 PA 被国内超级 App 高墙锁死上下文；而职业与学习的核心上下文（简历、图谱、投递、面经、开源项目、公开招聘）**全部在自有平台与开放技术生态内**，能做到真正的全量上下文与高密度 Brief。

### 3.2 活的个人职业 Wiki（数字孪生，基于两层记忆 + LLM Wiki 底层）
在 `agent-cloud` 的 L1（`USER.md` + `MEMORY.md` + 冻结 `wiki/INDEX.md`）与 L2（`wiki/<domain>/<slug>.md`）之上，职业应用层约定 **3 种不同更新语义的页面**：

| 页面类型 | 代表路径 | 更新语义 | 解决的核心问题 |
|---|---|---|---|
| **状态页（State）** | `wiki/profile/current-state.md` | **新覆盖旧**，旧决定移入底部“历史转向记录” | 防止“考研”和“秋招”两套过时目标并存导致 Agent 精分 |
| **成长流水页（Log）** | `wiki/career/interview-log.md`<br>`wiki/learning/progress-log.md` | **只追加不覆盖**，保留时间戳与来源 `turn_id` | 沉淀真实面试挂点与能力演化证据，驱动周末复盘 |
| **个人弹药库（Asset）** | `wiki/profile/star-stories.md`<br>`wiki/career/target-companies.md` | **持续提炼增强**，可直接复用 | 日常对话挖出的项目亮点直接沉淀为简历与面试口述资产 |

> **信任底线**：前端必须提供可视、可手动编辑的「我的职业档案（Wiki 视图）」，任何自动提炼写入均保留 SQLite 修订快照支持一键回滚。

### 3.3 移动端「3 个 2 分钟微场景」与反打扰护栏
1. **「随手扔」碎片捕获（30 秒）**：扔进 JD 截图 / 面试吐槽 / GitHub 链接 → 自动视觉/网页解析、匹配画像、输出 **1 张结构化卡片**（`emit_card`）并后台静默归档 Wiki；
2. **「通勤/课间」微推进（2~3 分钟）**：每日最多 1 张轻行动卡——从 `weak-spots` 抽 1 道模拟面试快问快答，或把实战项目切成一个 15 分钟微任务；
3. **「周末 3 分钟」可视化复盘**：汇总本周攻克的薄弱点与目标岗位技能覆盖率变化（如 `62% → 70%`），并用 `ask_user` 确认下周是否随课业/考试周降负荷。
- **反打扰铁律**：心跳无紧急事项默认 `HEARTBEAT_OK` 静默；每日主动触达 ≤ 1~2 条；避开免打扰时段；每条推送必须带一键可执行动作。

### 3.4 贯穿全平台的「隐式上下文」
前端在「探索 / 成长 / 成果」任意页面呼出助手时，统一透传 `ImplicitContextRef(surface, active_refs)`：
- 岗位详情页：`surface="job_detail"` → 直接问“我投这个有戏吗？”无需重复贴 JD；
- 技能图谱页：`surface="skill_graph"` → 直接问“这个节点怎么最快补？”；
- 职业报告页：`surface="career_report"` → 直接说“把第二阶段拆成下周每天 1 小时”。

---

## 4. AI 陪跑 ↔ 真人经验付费、实战项目、社区与 B 端演进

| 业务延伸 | 与 Personal Agent 的衔接机制 | 价值闭环 |
|---|---|---|
| **预订式实战项目**（快速 AI Coding / 开源项目实战） | 每个项目封装为结构化 **Skill + 7~14 天里程碑剧本**；AI 带读源码并每日微推进，完成后自动提炼 STAR 故事入 `wiki/profile/star-stories.md` | 补齐学生“缺硬核简历项目”的最大短板 |
| **真人经验付费陪伴**（学长/工程师 1v1） | AI 扛住 80% 高频日常；在拿到关键面试或架构卡点时推出导师卡；预约后经 `APPROVAL_REQUIRED` 授权，自动生成 **1 页纸《学员状态交接简报》**给导师；咨询纪要回流进学生 `wiki/career/` | 导师第 1 分钟直击要害，真人经验永久沉淀 |
| **社区经验分享** | 面完试/拿 Offer 后，Agent 一键将 `interview-log.md` 脱敏生成结构化面经帖（换积分/陪伴券）；高赞经验脱敏后反哺轨道 A 情报池与图谱 | 发帖零门槛，社区活水越用越反哺 Agent |
| **B 端高校 / 组织** | 复用 `ActorScope.tenant_id` 多租户隔离：学校挂载本校政策/培养方案/宣讲会 MCP；学校仅看**严格脱敏的院系群体技能缺口大盘**（绝不触碰个人私密吐槽）；复用实战剧本交付线上就业实训课 | 零重写底座，自然长出组织级价值 |

---

## 5. 4 层 Agent 评测与持续优化体系（`evals/`）

> 位于仓库根 `evals/`，独立于 `domains/agent-cloud/` 内核运行，直接消费 `ItemEvent`、`audit_events`、`wiki_revisions` 与 `TokenUsage`。

| 层级 | 评测对象 | 核心指标 | 运行频率与成本 |
|---|---|---|---|
| **L1 轨迹与护栏评测** | `ItemEvent` 流 + 权限审计 | 工具路由准确率、跨用户 404 / 注入拦截、`is_secret` 脱敏、平均 `steps`、**KV-Cache 命中率**、死循环拦截率 | 每次改动必跑（确定性断言，极低成本） |
| **L2 记忆与 Wiki 专项** | 15~20 组多轮 Persona 剧本 | 跨会话召回率、**目标转向冲突覆写率**（不精分）、领域目录收敛度（无碎片目录）、无幻觉记忆率 | 每周 / 改 Reflector 必跑 |
| **L3 垂直质量裁判** | 简历诊断 / 职业报告 / 模拟面试 / 行动卡 | LLM-as-a-Judge 4 维 Rubric（0~5 分）：**数据有据、真个性化、可执行性、交互克制**（新旧版本盲测 A/B） | 改 Prompt / Skill / 换模型前必跑 |
| **L4 线上 Bad Case 飞轮** | 显式 👍/👎 + 隐式纠错（手动改 Wiki、忽略行动卡、重复纠正） | 每周脱敏沉淀进 `evals/golden_cases.yaml` 永久防退化 | 持续闭环 |

---

## 6. 阶段落地优先级建议

1. **当前（本地进行中）**：按 [`backend-domain-refactor-plan.md`](./backend-domain-refactor-plan.md) 完成老 `backend/` 的 M0~M8 业务域拆分与 `agent_bridge` 接入；
2. **紧随其后（第一版垂直闭环）**：在 `agent_bridge/` 写出职业规划 `AgentProfile` + 3 个核心垂直 Skills（`resume-diagnosis`、`career-roadmap`、`mock-interview`）+ 4 个数据 MCP 工具；
3. **建立质量底线**：在 `evals/` 放入首批 20 条黄金评测题 + L1/L3 自动跑批脚本，用数据驱动 Prompt 与模型选型优化；
4. **体验与飞轮放大**：落地移动端优先的 Today 风格行动流界面 + 首个开源实战项目剧本 + 轨道 A 定时情报采集 Agent。
