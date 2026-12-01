# Agent 编排、双图推理与实证信息流架构设计 Spec

> **定位**：定义 CPA-Agent 从“线性 ReAct + 静态硬兜底”升级为“**Task-DAG 并行流式编排 + 双图推理 + AI 时代实证校准 + 舒适型新信息主动分析**”的正式目录变更、核心数据/数学模型与验收口径。
>
> **硬红线（瘦身原则：Skill + MCP 优先，硬规则仅守系统生死线）**：
> 1. `domains/agent-cloud/kernel/`（L2 微内核）**零改动**，编排与通用扩展落位在 `runtime/` 或 `packages/python/cpa_orchestration/`。
> 2. 跨 `domains/*` 保持**零源码互导**，跨语言/跨域契约沉淀到 `packages/contracts/*.schema.json`。
> 3. **硬代码拦截只保留 4 条系统生死线**：身份隔离（`owner_key`/JWT）、资金与幂等安全、系统密钥防泄露、未授权不强爬私网。其余业务表达（简历润色、模拟面试节奏、温和沟通与反焦虑建议）全部交给 **Skills + MCP 工具 + 真实数据上下文**，绝不用零碎硬规则把 Agent 捆死。

---

## 1. 正式目录架构变更清单

```text
cpa-agent/
├── domains/
│   ├── agent-cloud/
│   │   ├── kernel/                                   # [零改动] 严格领域无关微内核
│   │   └── runtime/
│   │       ├── orchestrator/                         # [新增 · L3] 通用 Task-DAG 并行流式编排层
│   │       │   ├── task_dag.py                       #   DAG 节点/条件边/Superstep 数据模型
│   │       │   ├── dag_executor.py                   #   并行 Fan-out + 条件路由 + Progressive SSE 流式出卡
│   │       │   ├── tool_router.py                    #   按 DAG 节点意图做工具/Skill 子图裁剪
│   │       │   └── context_knapsack.py               #   基于价值密度/Token 成本的动态上下文背包
│   │       └── extensions/
│   │           ├── inbox_ranker.py                   # [升级] 静态权重 → Beta-Bandit + MMR 多样性重排
│   │           └── comfort_gate.py                   # [新增] 情绪/焦虑熔断 + 新信息 4 段式舒适分析模板
│   │
│   ├── intel-pipeline/
│   │   └── processors/
│   │       ├── graph_algorithms.py                   # [新增] 公共图 PPR / 先修 DAG 最短路 / 帕累托转岗前沿
│   │       ├── empirical_calibrator.py               # [新增] AI 时代外部采集耗时基准 & 真实转岗样本统计
│   │       └── novelty_detector.py                   # [新增] 定量趋势突变 + 新观点冲突检测（高增益事件流）
│   │
│   └── cpa-core/
│       └── cpa_core/mobile_mcp/
│           └── personal_calibrator.py                # [新增] 个人速率因子 α_u、脱敏群体基线与双图融合计算
│
├── packages/contracts/                               # [新增 3 份跨语言标准契约]
│   ├── effort_calibration.schema.json                #   实证校准时间预算 & 转岗可行性输出契约
│   ├── novelty_signal.schema.json                    #   高增益新信息/新观点事件流契约
│   └── dag_stream_event.schema.json                  #   DAG 并行流式进度与证据卡事件契约
│
└── evals/
    └── datasets/
        └── suite_c_algorithm_ablation.yaml           # [新增] 消融评测：硬兜底版 vs 实证算法/舒适流版
```

### 模块间依赖流向（严格单向 DAG）

```mermaid
flowchart LR
    IP_DATA["intel-pipeline<br/>(外部采集: 岗位/项目/社区观点)"] --> EMP["empirical_calibrator<br/>(AI时代耗时基准 + 转岗样本)"]
    IP_DATA --> G_PUB["graph_algorithms<br/>(公共图 PPR / 先修DAG / 帕累托)"]
    IP_DATA --> NOV["novelty_detector<br/>(信息增益滤噪 → 新信息事件流)"]

    CC_PRIV["cpa-core<br/>(个人档案 / 学习记录 / 投递漏斗)"] --> PCAL["personal_calibrator<br/>(个人速率 α_u + 群体基线)"]
    EMP -.MCP 只读基准.-> PCAL
    G_PUB -.MCP 公共图.-> PCAL

    PCAL -->|MCP 实证结果| ORCH["agent-cloud/runtime/orchestrator<br/>(Task-DAG 并行扇出 + 渐进式 SSE)"]
    NOV -.Redis Streams / 事件触发.-> GATE["agent-cloud/runtime/extensions<br/>(comfort_gate + Bandit/MMR Ranker)"]
    GATE --> TODAY["clients/* (Today Top-3 & 证据卡)"]
    ORCH --> TODAY
```

---

## 2. 核心数学与数据模型

### 模型 1：Task-DAG 并行流式编排与上下文背包（`agent-cloud/runtime/orchestrator/`）

1. **任务执行图模型**（参考 LangGraph Pregel Superstep 模型）：
   - $G_{\text{task}} = (V, E, \Phi)$
   - 节点 $v \in V$ 分为四类：`fanout_read`（只读并行扇出，如同时查档案 + 行情 + 漏斗）、`compute_tool`（双图/实证计算）、`conditional_gate`（确定性条件分支，如 `funnel == hard_gate_adverse`）、`synthesize`（证据汇合与流式生成）。
   - **渐进式流式出卡（Progressive Evidence Streaming）**：每个 Superstep 内节点并发 `asyncio.gather`，**任意节点完成即刻发射 `dag.node.completed` + `ui.card` SSE 事件**，大幅降低首卡延迟（TTFT）。
2. **两阶段工具子图裁剪（Tool Router）**：
   - 每个节点仅绑定最小工具子集 $T_v \subset T_{\text{all}}$（$|T_v| \le 5$），避免工具扩张至 30+ 后稀释模型注意力。
3. **动态上下文背包（Context Knapsack）**：
   - 给定上下文预算 $B_{\text{ctx}}$，每段候选证据 $i$（记忆条目 / Wiki 剪藏 / 工具返回 / 历史轮次）计算价值密度：
     $$v_i = \text{Rel}(q, i) \cdot e^{-\lambda_{\text{decay}} \cdot \Delta t_i} \cdot w_{\text{authority}}(i)$$
   - 在 $\sum c_i x_i \le B_{\text{ctx}}$ 下最大化 $\sum v_i x_i$，并显式标记截断项与可继续读取指针（遵守 `AGENTS.md` 不静默丢内容红线）。

---

### 模型 2：双图（公共图 ①②③ × 私有图 ④）推理模型（`intel-pipeline` + `cpa-core`）

1. **Personalized PageRank（PPR，参考 HippoRAG 思路）计算技能可达性与项目边际收益**：
   - 异构图节点集：$\mathcal{V} = \mathcal{V}_{\text{Skill}} \cup \mathcal{V}_{\text{Role}} \cup \mathcal{V}_{\text{Project}} \cup \mathcal{V}_{\text{Job}}$。
   - 以用户私有图 ④ 中已确认技能/项目构造个性化重启向量 $\mathbf{r}_u$，迭代求稳态分布：
     $$\mathbf{p}_u = (1 - \beta)\mathbf{r}_u + \beta \mathbf{W}^\top \mathbf{p}_u \quad (\beta \in [0.7, 0.85])$$
   - 候选技能/项目 $x$ 对目标岗位 $g$ 的综合推荐分 = **目标岗位需求权重 × PPR 可达性 × 市场 30d 趋势增益**，避免推荐“虽然很火但离你当前起点太远”的技能。
2. **先修约束最小代价学习路径（Prerequisite DAG + 带预算规划）**：
   - 技能先修边 $s_a \prec s_b$（如 `Linux → Docker → K8s`），在总可用时间预算 $B_u$ 内求满足先修拓扑序的最大岗位覆盖子集。
3. **转岗帕累托前沿（Role Transition Pareto Frontier）**：
   - 对目标岗位集合 $R$ 计算三维向量：
     $$\mathbf{f}(r) = \Big(-\text{Dist}_{\text{skill}}(u, r),\;\; \Delta_{\text{30d\_demand}}(r),\;\; \text{Salary}_{P50}(r)\Big)$$
   - 仅返回非支配解（Pareto-optimal，通常 2~3 个相邻岗位），彻底替代写死 `if/else` 转岗建议。

---

### 模型 3：AI 时代实证时间预算与转岗校准模型（`empirical_calibrator` + `personal_calibrator`）

解决“LLM 拍脑袋给不切实际的时间预算 / 忽视 AI 时代效率与真实门槛”的核心公式：

$$\hat{T}_{\text{日历天}}(u, s) = \frac{T_{\text{AI时代基准}}(s) \cdot \gamma_{\text{迁移折扣}}(u, s)}{\alpha_u \cdot (H_u / 7)}$$

| 变量 | 数据来源 | 含义与校准规则 |
| :--- | :--- | :--- |
| $T_{\text{AI时代基准}}(s)$ | `intel-pipeline` 外部采集（开源项目 `weekend_buildable`、社区实战帖、最新面经） | AI 辅助开发/新时代工具链下的真实中位耗时区间 `[P25, P50, P75]`（小时），带采集日期与样本量 `sample_count` |
| $\gamma_{\text{迁移折扣}}(u, s)$ | 双图 PPR 可达性（$\in [0.4, 1.2]$） | 用户已有相近前置技能时打折，跨度极大时加权放大，拒绝“零基础两周速成” |
| $H_u$ | `cpa-core` 个人档案（学生填报/确认） | 用户真实每周可支配小时数（考虑课业/考试/实习，默认绝不假设全职 40h） |
| $\alpha_u$ | `cpa-core` 个人历史 `learning_mock_records` | 个人速率因子，通过指数移动平均在线校准：$\alpha_u^{(t+1)} = 0.7 \alpha_u^{(t)} + 0.3 \cdot \text{clip}(\frac{\hat{T}_{\text{est}}}{T_{\text{actual}}}, 0.4, 2.0)$ |

**诚实退化红线**：若某技能/转岗路径的外部实证样本量 `< 5` 且内部脱敏群体样本 `< 5`，必须显式输出 `calibration_status = "insufficient_empirical_data"` 与宽区间提示，绝不伪装成精确天数。

---

### 模型 4：新信息/新观点 → “让人舒服”的 4 阶段主动分析管道（`novelty_detector` + `comfort_gate` + `inbox_ranker`）

1. **Stage 1：信息增益滤噪（Novelty & Belief-Shift Score）**
   - 定量突变：$z_{\text{trend}} = \frac{\Delta_{\text{30d}} - \mu}{\sigma}$ 超过显著阈值；
   - 定性观点冲突：新采集观点与既有行业基线或用户 `USER.md` 旧认知存在语义冲突/补充。
   - 低增益信息静默入库，不触发推送。
2. **Stage 2：个人影响半径与“反焦虑豁免”分类**
   - `action_now`：与当前目标/近期时间窗口直接强相关（如川轻化下周双选会、目标岗核心技能跃升）。
   - `reassure_and_watch`（**降噪豁免卡**）：某概念/新闻全网很火，但双图匹配显示对当前阶段目标 JD 渗透率低 → 主动分析后明确告诉用户**“现在不用分心跟风，稳住你当前计划即可”**。
   - `ignore`：无关，直接过滤。
3. **Stage 3：舒适门控（Bandit + MMR + 焦虑熔断）**
   - **在线偏好学习（Beta-Bernoulli Thompson Sampling）**：每个 `(user, topic_tag)` 维护反馈分布 $\text{Beta}(a, b)$（`useful` $\Rightarrow a \mathrel{+}= 1$，`dismiss/mute` $\Rightarrow b \mathrel{+}= 1$，`too_shallow` $\Rightarrow$ 提升 `depth_level`）。
   - **话题多样性（MMR）**：在 Today Top-3 贪心选卡时：
     $$i^* = \arg\max_{i \in C \setminus S} \Big[\lambda \cdot \text{Score}(i) - (1 - \lambda) \max_{j \in S} \text{Sim}(i, j)\Big]$$
   - **焦虑熔断（Sentiment Pacing）**：若用户最近 7 天在漏斗中触发 `hard_gate_adverse` 或连续 `dismiss`，单日最多允许 1 条负面/警示类信号，其余名额强制优先分配高掌控感小步行动或 `reassure_and_watch` 降噪卡。
4. **Stage 4：4 段式轻量分析输出结构**
   - 每条新信息分析卡严格包含 4 个槽位（映射至 `packages/contracts/ui_card.schema.json`）：
     1. `fact_with_sample`（1 句客观事实 + 样本口径与时间窗口）
     2. `personal_anchor`（与你当前画像/漏斗/时间预算的具体关联）
     3. `nuance_and_limits`（多方视角与局限性，祛魅防偏激）
     4. `next_step_or_exempt`（15 分钟最小行动，或明确标注“当前阶段无需跟进”）

---

## 3. 开源参考与适配边界（Open-Source-First）

| 算法能力 | 参考成熟开源方案 | 本项目适配边界 |
| :--- | :--- | :--- |
| Task-DAG Superstep 执行 | LangGraph `StateGraph` / Pregel Supersteps | 以极薄异步 DAG 执行器落在 `agent-cloud/runtime/orchestrator/`，避免把 LangGraph 状态强耦合进自研 L2 微内核 |
| 知识图谱 PPR 多跳推理 | HippoRAG（Personalized PageRank on KG） | 轻量稀疏矩阵幂迭代落在 `intel-pipeline/processors/graph_algorithms.py`，无需引入重型图计算集群 |
| 在线重排与多样性 | Contextual Bandits（Beta-Thompson）+ MMR | 直接升级 `agent-cloud/runtime/extensions/inbox_ranker.py`，持久化到既有 SQLite/MySQL 扩展表 |

---

## 4. 分阶段实施与 `evals/` 消融验收计划

1. **Phase A（实证与双图内核 — 已落地）**：`packages/contracts/{effort_calibration,novelty_signal,dag_stream_event}.schema.json` + `intel-pipeline/processors/{graph_algorithms,empirical_calibrator,novelty_detector}.py` + `cpa-core/.../personal_calibrator.py`。
2. **Phase B（编排与舒适流 — 已落地）**：`agent-cloud/runtime/orchestrator/{task_dag,dag_executor,tool_router,context_knapsack}.py` + `comfort_gate.py` + `inbox_ranker.py`（Bandit + MMR + 焦虑熔断）。
3. **Phase C（消融评测闭环 — 已落地）**：`evals/datasets/suite_c_algorithm_ablation.yaml` + `evals/tests/test_suite_c_ablation.py`。
4. **Phase D（各域自治编排深化 — 规划中）**：按第 5 节落地 `intel-pipeline` 自治采集分析 Agent 环（Silver-Native + 轻量 LLM 分类摘要 + 观点聚类 + Critic Push）与 `cpa-core` 事实锁定简历环 / 自适应模拟面试 FSM。

---

## 5. 五大域 + 创意微 AI 各自专属编排算法与内部目录模型

每个域的问题性质不同，采用各自最匹配的编排算法，**严禁跨 `domains/*` 直接源码互导**：

### 5.1 `domains/intel-pipeline/`（公共职业情报域：4 闭环自治采集分析 Agent）

- **内部目录演进**：
  ```text
  domains/intel-pipeline/
  ├── contracts/platform_native.py          # Silver-Native 平台专属文档 & Schema 契约
  ├── platform_schemas/{tencent,github,rss}.yaml  # 版本化一平台一 Schema + Late-Binding 映射
  ├── storage/native_store.py               # intel_platform_documents (干净原文 + 平台原生 JSON)
  ├── processors/
  │   ├── platform_cleaner.py               # 确定性去脏留 Markdown + SchemaCompiler 漂移自愈
  │   ├── llm_classifier.py                 # [规划] 轻量 LLM 1-Pass 分类/摘要/观点/耗时线索
  │   └── viewpoint_clusterer.py            # [规划] 多篇同话题观点聚类 + 反方观点提取 + Critic 门控
  └── pipelines/native_ingest_pipeline.py   # Bronze → Silver-Native → 按需 Late-Binding → Push
  ```
- **核心 4 闭环编排算法**：
  1. **VOI 动态采集规划（Planner）**：$\text{VOI}(s, q) = w_1 \text{GapUrgency}(q) + w_2 \text{Staleness}(s, q) + w_3 \text{EffectiveYield}(s, q) - w_4 \text{Cost}(s)$；高缺口高产出源优先，429/超时自动熔断退避。
  2. **Schema 漂移守卫 + 影子验证自愈环**：监控每批 `fill_rate`；跌破 `0.70` 或新平台时由 `SchemaCompiler` 看 10~15 样本生成 `v(N+1)`，影子试跑通过才热切换。
  3. **置信度门控的轻量 LLM 分流（Confidence-Gated Triage）**：确定性去脏后经 `INTEL_EXTRACT_MODEL` 单次输出 `genre` / `clean_summary` / `key_viewpoints` / `effort_hours_hint` / `sentiment` / `confidence` / `info_density`：`noise` 早停丢弃、高置信度直接入 L1、低置信度高信息密度长文走升级精抽边；无 Key 诚实标 `llm_not_configured`。
  4. **Synthesis → Critic 反思推送门控**：推送 `NoveltySignal` 前硬校验 `sample_count >= 5`、`独立源 >= 2`、全量 `doc_id` 溯源、7 天语义去重（相似度 `< 0.85`）。

### 5.2 `domains/cpa-core/`（私有职业业务域：事实锁定 FSM + 双图融合）

- **核心 3 套编排算法**（所有入口强绑定服务端 `owner_key`）：
  1. **事实锁定简历精修环**：JD 拆解 → 个人证据召回 → 三路分流（`reframe_only` / `quick_bridge` / `do_not_fabricate`）→ 改写生成 → **Anti-Fabrication Critic**（禁止新增档案外技术栈/指标/头衔，越界打回重写）。
  2. **自适应模拟面试追问树（Adaptive Interview FSM）**：`定级出题 → 回答深度诊断（真做过/背概念/漏洞/不会）→ 最多 2 轮压力追问 / 连续卡壳触发止损引导 → 结算薄弱点写回私有图谱 ④ 并更新个人速率 α_u`。
  3. **漏斗归因与策略路由**：样本 `<5` 诚实拒判；`hard_gate_adverse` 路由帕累托转岗（遵循 `school_context` 4 层客观解释），`resume_recoverable` 路由简历精修环，`interview_gap` 路由定向模拟面；所有排期过 `personal_calibrator` 校准。

### 5.3 `domains/agent-cloud/`（前台 PA：Task-DAG 流式编排 + 舒适推送）

- **算法**：JWT 鉴权与套餐 `TurnBudget` 限流 → L3 内容安全守卫 → `ToolSubgraphRouter` 工具裁剪 → `TaskDAGExecutor` 并行扇出与渐进式 SSE 出卡 → `ContextKnapsack` 动态装包（显式 `truncated_refs`）→ `ComfortGate`（`action_now` / 反焦虑豁免 `reassure_and_watch` / 焦虑熔断）+ `Beta-Bandit + MMR` Today Top-3。

### 5.4 `domains/campus-hub/`（多高校网关：双轨编排）

- **认证轨（100% 确定性 FSM）**：`SchoolRegistry` 按 `school_slug`（首批四川轻化工大学 `suse/10622`）路由 CAS / OIDC 协议 → 归一化 `campus_identity.schema.json`（`scoring_effect="none"`）→ 持久化绑定。
- **校园就业内容轨（Bounded Semantic LLM）**：校内授权拉取 → 去脏留原文 → 轻量 LLM 只读提取校区（自贡汇东/李白河/宜宾）、时间、宣讲教室、面向对象专业 → 匹配本校学生并 Push 校园事件；未授权严禁爬虫。

### 5.5 `domains/account-billing/`（账号支付）& 创意微 AI（小精灵头像等）

- **`account-billing`（Transactional Outbox / Saga + 旁路受限语义）**：微信支付 V3 / 支付宝幂等下单与回调去重验签；注销通过 Outbox 保证至少一次通知 `cpa-core` & `agent-cloud` 清理并留审计；受限轻量 LLM 仅做注销原因归类与客服工单分流，绝不改金额或自动打款。
- **创意微 AI（配额门控异步任务流）**：`校验权益配额 → 装配风格一致 Prompt → 异步调远端 MEDIA_IMAGE_MODEL / MEDIA_AUDIO_MODEL → 内容安全审核 → 存 OSS 返回 URL`（失败退回配额）。

---

## 6. 零跨域依赖治理与两段式推送边界

1. **通用编排原语下沉 `packages/`**：
   - 当 `TaskDAGExecutor`、`StructuredLLMClient` 等纯底层无业务原语被多个 Python 域复用时，统一下沉至 `packages/python/cpa_orchestration/`（与既有 `packages/python/cpa_platform/` 同级）；各 Python 域只允许**单向依赖 `packages/`**，**严禁 `domains/A` 导入 `domains/B`**。
2. **跨语言与跨域通信唯一通道**：
   - 同步查询/动作走 **MCP（`stdio` / `streamable-http`）** 或 **HTTP + Bearer JWT**；
   - 异步通知走 **Redis Streams / Webhook**；
   - 所有数据结构真相源统一沉淀在 **`packages/contracts/*.schema.json`**。
3. **两段式信息推送解耦（Push Decoupling）**：
   - **第一段（域间客观事件推）**：`intel-pipeline` / `campus-hub` 只负责发现高增益变化并 Push 标准化事件（`novelty_signal.schema.json`），不关心具体用户的心理状态或推送配额；
   - **第二段（面向用户的舒适触达推）**：`agent-cloud` 订阅事件后，结合个人画像、漏斗状态与 Bandit/MMR/焦虑熔断门控，决定生成 `action_now`、反焦虑豁免卡 `reassure_and_watch` 还是静默过滤，再推入 Today Top-3 或外部触达通道。
4. **Bounded Semantic LLM 原则**：
   - 资金金额、支付验签、身份认证、样本量门控、薪资/趋势统计数字、事实不可编造校验永远保持**100% 确定性代码**；
   - 自由文本的体裁分类、摘要、观点提取、校招通知解析、客服意图归类、创意头像生成允许在**明确 Schema 与权限围栏内**调用受限轻量 LLM / 远端媒体模型。

