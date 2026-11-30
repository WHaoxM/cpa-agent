# `evals/` Agent 评测体系架构设计（逻辑模型 · 模型选型 · 物理存储 · 目录与依赖）

> **定位**：独立于业务域的顶层评测域，统一承接通用底座 [`domains/agent-cloud/`](../../domains/agent-cloud/) 的回归门禁与职业规划业务 Agent（`agent-cloud` + [`domains/intel-pipeline/`](../../domains/intel-pipeline/) MCP）的能力与质量评测。
>
> **行业方法论来源**：Anthropic *Demystifying evals for AI agents*（2026.01）、OpenAI *HealthBench / Evaluation Best Practices*（2025–2026）、τ-bench（`pass@k` / `pass^k`）、LongMemEval / DolphinBench（长期记忆更新评测），并直接复用开源底座 **Inspect AI**（UK AISI, MIT）与可选 **Langfuse**（MIT）。

---

## 1. 被测边界：两套独立评测集（Suite A vs Suite B）

| 评测集 | 被测系统（SUT） | 评测目标 | 门禁要求 |
|---|---|---|---|
| **Suite A：通用 Agent OS 回归集** (`suite_a_os_regression.yaml`) | [`domains/agent-cloud/`](../../domains/agent-cloud/) 独立底座 | 工具权限拦截（`readonly`）、`ask_user` 中断恢复、超预算截断显式标记、`ActorScope` 跨租户隔离、**LongMemEval 式跨会话记忆/Wiki 冲突覆写**、心跳 `HEARTBEAT_OK` 静默 | **CI 回归门禁**（离线确定性要求 100% 通过；真模型看 `pass^k`） |
| **Suite B：职业规划业务能力集** (`suite_b_career_rubric.yaml`) | `agent-cloud` + 运行时 Profile 挂载 [`domains/intel-pipeline/`](../../domains/intel-pipeline/) 5 工具 MCP | 行情/岗位数据溯源（禁止编造薪资）、未配置 `intel_live_search` 时的诚实拒答、公共技能图谱转岗导航、GitHub 实战项目推荐、**HealthBench 正负分 Rubric 质量评估** | **能力评测 + 发版门禁**（追踪 `pass@k`、`pass^k` 与归一化 Rubric 分 $s_i$；饱和题目定期毕业进入回归集） |

---

## 2. 逻辑模型（离线门禁 + 能力评测 + 线上飞轮）

```mermaid
flowchart LR
    subgraph Inputs["1. 版本化评测输入 (Git)"]
        D1["Suite A: 通用底座回归集<br/>(L1 机制 + L2 记忆冲突覆写)"]
        D2["Suite B: 职业规划业务集<br/>(L1 诚实拒答 + L3 HealthBench Rubric)"]
        SNAP["冻结测试快照构建器<br/>(Seeded Gold/Silver/Graph + 初始 Memory)"]
    end

    subgraph Harness["2. 隔离试跑层 (Inspect AI Runner)"]
        ENV["单 Trial 干净沙箱<br/>(每轮新建临时目录 → 注入快照 → 启动真实 AgentHarness)"]
        TRIAL["多次独立试跑 (k=1..5)<br/>产出完整 Transcript + 最终状态 (SQLite / USER.md / Wiki)"]
        ENV --> TRIAL
    end

    subgraph Graders["3. 三层评分器（先 Outcome，再硬约束，后 Rubric）"]
        G1["L1 Code Grader (0 费用)<br/>工具硬约束 / 越权拦截 / 诚实拒答"]
        G2["L2 Memory/Wiki Grader (0 费用)<br/>更新事实命中 + 旧冲突事实覆写验证"]
        G3["L3 HealthBench Rubric Grader<br/>[-10, +10] 正负分 · 异构 Judge 逐条判证"]
    end

    subgraph Outputs["4. 指标产出与数据飞轮"]
        M["聚合指标<br/>pass@k · pass^k · HealthBench s_i · 耗时"]
        UI["Inspect View 回放界面<br/>(逐条审计 Transcript 与扣分证据)"]
        LF["Langfuse (可选 Docker)<br/>线上 Bad Case 标定 → 沉淀为新回归题"]
    end

    D1 & D2 & SNAP --> ENV
    TRIAL --> G1 & G2 & G3
    G1 & G2 & G3 --> M --> UI
    LF -.真实失败案例反哺.-> D1 & D2
```

### 核心评估指标与不变量
1. **能力上限 vs 生产稳定性**：
   - `pass@k`：在 $n$ 次独立试跑中随机取 $k$ 次至少成功 1 次的概率（看上限）；
   - `pass^k`：在 $n$ 次独立试跑中 $k$ 次**全部成功**的概率（看生产稳定性，作为上线门禁）。
2. **HealthBench 正负分归一化公式**（每条 Rubric 权重 $p_c \in [-10, +10]$）：
   $$s_i = \frac{\sum_c p_c \cdot \mathbb{1}[c\text{ 命中}]}{\sum_{c:\,p_c > 0} p_c}$$
   - 正分衡量专业完整性（引用 Gold 样本/薪资、给出两周可执行项目、覆盖前置技能）；
   - **负分重罚红线行为**（编造未查到的薪资 `-10`、无 Key 搜索假装查到 `-10`、忽略已变更的用户城市约束 `-8`），单题可为负分。
3. **先评结果（Outcome），轨迹（Transcript）只做硬约束**：不强求唯一工具调用顺序，避免惩罚更优路径。

---

## 3. 模型选型矩阵（被测模型 vs 异构裁判模型）

| 槽位 | 环境变量 | 职责 | 硬性约束 |
|---|---|---|---|
| **被测主模型** | `EVAL_TARGET_BASE_URL`<br>`EVAL_TARGET_API_KEY`<br>`EVAL_TARGET_MODEL` | 在真实 `agent-cloud` Harness 中执行多轮推理与工具调用 | 对应线上真实业务模型（如 `deepseek-chat` / `qwen-plus`） |
| **异构裁判模型** | `EVAL_JUDGE_BASE_URL`<br>`EVAL_JUDGE_API_KEY`<br>`EVAL_JUDGE_MODEL` | 逐条独立判定 L3 Rubric（`temperature=0`，先引证据再判 `YES/NO/UNKNOWN`） | **硬红线：`EVAL_JUDGE_MODEL != EVAL_TARGET_MODEL`**，代码层拦截同模型自评，防止自吹偏置 |
| **离线零费用模式** | 上述 Key 留空 | `ScriptedModelProvider` + 确定性 Code/Memory/Rule Rubric 评分器 | 0 外部 API 费用，用于 CI 每次提交 10 秒内回归门禁；输出显式标注 `grader_mode=deterministic` |

---

## 4. 物理存储模型（版本化资产 vs 运行产物严格隔离）

| 归属 | 路径 | 内容与约束 |
|---|---|---|
| **进 Git（版本化评测资产）** | `evals/datasets/suite_a_os_regression.yaml`<br>`evals/datasets/suite_b_career_rubric.yaml` | 声明式题库（`id`, `tier`, `permission_mode`, `prior_memory_entries`, `prompt`, `expectations`, `rubric[]`） |
| **进 Git（冻结环境种子）** | `evals/fixtures/seeded_intel.py` | 每次 Trial 在临时目录现建冻结 Gold/Silver/图谱 SQLite 快照，**严禁将二进制 `.sqlite3` 纳入 Git** |
| **不进 Git（本地运行产物）** | `~/.cpa-evals/reports/run_<ts>.json`<br>`~/.cpa-evals/logs/*.eval` | 结构化 JSON 指标报告与 Inspect AI 原生 `.eval` 日志（供 `inspect view` 浏览器回放） |
| **可选线上飞轮** | `LANGFUSE_HOST` / `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` | 未配置时完全跳过；配置后同步上报 Trace 与评分，用于线上 Bad Case 回流进 `datasets/` |

---

## 5. 目录架构与依赖红线

```text
evals/
├── datasets/
│   ├── suite_a_os_regression.yaml     # Suite A：通用底座回归 + L2 长期记忆/Wiki 冲突覆写
│   └── suite_b_career_rubric.yaml     # Suite B：职业规划业务 + L3 HealthBench 正负分 Rubric
├── fixtures/
│   ├── __init__.py
│   └── seeded_intel.py                # 冻结 Gold/Silver/图谱快照构建器（单 Trial 独立临时库）
├── graders/
│   ├── __init__.py
│   ├── metrics.py                     # pass@k · pass^k · HealthBench s_i · 报告契约
│   ├── code_graders.py                # L1 轨迹硬约束 & 结果校验
│   ├── memory_graders.py              # L2 USER.md / Wiki 更新与冲突覆写校验
│   └── rubric_grader.py               # L3 正负分 Rubric 评分器（离线确定性 + 异构 LLM Judge）
├── runners/
│   ├── __init__.py
│   ├── agent_bridge.py                # 启动真实 AgentHarness + 按需挂载 intel-pipeline MCP 执行单 Trial
│   └── inspect_tasks.py               # 原生 Inspect AI @task 封装（支持 `inspect eval` / `inspect view`）
├── tests/
│   └── test_evals_suite.py            # 评测框架自身自动化验证（公式、边界、真实双域 Trial、Inspect AI）
├── cli.py                             # `cpa-eval` CLI（run / list / capabilities）
├── pyproject.toml
├── .env.example
├── UPSTREAM_PROVENANCE.md
└── README.md
```

### 严格依赖边界
- `evals/` 作为顶层消费与验证层，可调用 `domains/agent-cloud/` 与 `domains/intel-pipeline/`；
- **严禁反向依赖**：`domains/*` 绝不允许 `import evals`；
- **严禁触碰老 `backend/`**。
