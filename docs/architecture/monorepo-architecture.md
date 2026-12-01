# CPA-Agent Monorepo 全局目录、模型与外部服务依赖架构

> **定位**：本仓顶层总览架构文档，统一定义 **8 大顶层目录边界**、**6 类模型槽位归属**、**5 类外部服务/基础设施直连红线**，以及通过 `deploy/profiles/` 将三大平级域零代码耦合装配为可运行产品的方式。
>
> **子域架构文档**：
> - 通用 Agent OS 底座：[`domains/agent-cloud/README.md`](../../domains/agent-cloud/README.md)
> - 公共职业情报域：[`docs/architecture/intel-pipeline-architecture.md`](./intel-pipeline-architecture.md)
> - 移动端业务接入规划：[`docs/architecture/mobile-pa-business-integration-plan.md`](./mobile-pa-business-integration-plan.md)
> - 编排、双图推理与实证信息流 Spec：[`docs/architecture/agent-orchestration-graph-stream-spec.md`](./agent-orchestration-graph-stream-spec.md)
> - 三层评测体系：[`docs/architecture/evals-architecture.md`](./evals-architecture.md)

---

## 1. 仓库根级 8 大正交目录架构

```text
cpa-agent/
├── domains/                         # [1] 核心业务与内核域（跨语言平级，彼此零源码互导，仅通过 MCP/HTTP 协作）
│   ├── agent-cloud/                 #     [Python] 通用微内核 + PA 运行时扩展（L0→L4 严格 DAG）
│   ├── intel-pipeline/              #     [Python] 公共职业情报域（Bronze→Silver→Gold + 5 工具只读 MCP）
│   ├── cpa-core/                    #     [Python] 私有职业业务域（6 子域 + 6 工具私有 MCP + 6 垂直 Skills）
│   ├── account-billing/             #     [TS] 短信验证码登录/注销 + 微信支付 V3 / 支付宝 + 权益账本
│   └── campus-hub/                  #     [TS] 多高校统一认证与校内接口适配网关（首批内置四川轻化工大学 suse/10622）
│
├── packages/                        # [2] 跨域共享纯底层包（零业务逻辑，各域可单向引用以消除跨域依赖）
│   ├── python/cpa_platform/         #     鉴权上下文、脱敏、配置加载、预算统计
│   ├── python/cpa_orchestration/    #     [预留] 跨 Python 域共享的无业务编排原语（TaskDAG / StructuredLLM 接口）
│   └── contracts/                   #     跨语言 JSON Schema（UI 卡片 / Today 简报 / JWT / 权益 / 校园身份 / 实证校准 / 新颖性事件）
│
├── clients/                         # [3] 多端前端交互层（端云共脑，形态分治）
│   ├── web-workbench/               #     桌面工作台（原 cpa-xingtu：长报告、多岗横评、全量图谱）
│   └── mobile-pa/                   #     移动端 PA（Today 简报流 + 随手扔对话 + 活的职业资产台账）
│
├── deploy/                          # [4] 部署编排 & 运行时产品装配层
│   ├── profiles/                    #     声明式运行时 Profile（例：mobile-career-pa.yaml）
│   ├── compose/                     #     基础库 / Sidecar / Langfuse / 生产编排（逐步收口根目录 compose）
│   └── migrations/                  #     权威 MySQL 迁移与 Neo4j 索引初始化
│
├── evals/                           # [5] 独立顶层评测域（Inspect AI + Suite A/B/C + 冻结快照）
│
├── workspace/                       # [6] 运行时租户/工作区配置覆写（rules.yaml / prompt tone.md）
│
├── scripts/                         # [7] 工程与运维脚本（check_all.sh 全仓门禁等）
│
├── docs/                            # [8] 权威文档（architecture / specs / adr / guides / runbooks）
│
└── [过渡/退场区]
    ├── backend/                     #     老 Flask 壳层（按 M0→M8 迁完 cpa-core 后退场）
    └── cleaning_data/ · models/     #     离线数据/本地权重（仅挂载给独立 parse-sidecar，不进在线进程）
```

---

## 2. 模型层槽位与依赖红线

| 模型槽位 | 唯一调用域 | 协议与形态 | 隔离红线 |
|---|---|---|---|
| **主对话模型** `AGENT_MODEL` | [`domains/agent-cloud/`](../../domains/agent-cloud/) | 远端 OpenAI-compatible API | 仅在 L1 `services/model/` 接入；L2 `kernel/` 零厂商依赖 |
| **辅助视觉模型** `AGENT_VISION_MODEL` | `domains/agent-cloud/` | 远端多模态 API（可选） | 仅主模型不支持看图时由 `ContextBuilder` 路由调用 |
| **后台反思模型** `AGENT_REFLECT_MODEL` | `domains/agent-cloud/` | 远端低价小模型 API（可选） | 仅后台异步编译 `USER.md` / `wiki/`，不阻塞前台 |
| **情报分类/摘要小模型** `INTEL_EXTRACT_MODEL` | [`domains/intel-pipeline/`](../../domains/intel-pipeline/)（及受限语义解析） | 远端小模型 API（可选） | 负责体裁分类、摘要、观点/耗时线索提取；无 Key 诚实标 `not_configured`；**严禁用于算薪资/趋势统计数字** |
| **媒体/创意微 AI 模型** `MEDIA_IMAGE_MODEL` / `MEDIA_AUDIO_MODEL` | 创意微 AI 扩展 / `creative-studio`（预留） | 远端生图/语音 API（异步 + OSS） | 小精灵头像/海报/语音交互专用；必须走权益配额限次与内容安全审核，**严禁在线进程加载本地权重** |
| **本地解析/OCR 权重**（YOLO / MinerU） | `parse-sidecar`（被 `cpa-core/document_intelligence` 异步调用） | **独立容器进程**挂载 `models/` | **严禁在线 Web/Agent 进程直接加载本地模型权重进内存** |
| **异构评测裁判模型** `EVAL_JUDGE_MODEL` | [`evals/`](../../evals/) 独占 | 远端强模型 API | 代码层硬拦截 **`EVAL_JUDGE_MODEL != EVAL_TARGET_MODEL`** |

> **Bounded Semantic LLM 原则**：`campus-hub`（校招通知语义提取）与 `account-billing`（注销/客服工单意图归类）允许在只读/旁路围栏内调用受限轻量 LLM，但资金金额、支付验签、学籍真伪、JWT 签发永远保持 100% 确定性代码。

---

## 3. 外部服务与基础设施依赖矩阵

| 类别 | 具体服务 | 唯一允许直连的域 | 隔离红线 |
|---|---|---|---|
| **基础有状态存储** | **MySQL** | `intel-pipeline`（标准本体 + Bronze/Silver/Gold）<br>`cpa-core`（私有用户/简历/漏斗表）<br>`account-billing`（`auth_*` / `billing_*`）<br>`campus-hub`（`campus_*`） | `agent-cloud` **不直连业务 MySQL**，仅通过 MCP / 验签 JWT 交互 |
| | **Neo4j** | `intel-pipeline`（**只写公共子图 ①②③**）<br>`cpa-core`（**独占读写私有子图 ④**） | `agent-cloud` **不直连 Neo4j**；`intel-pipeline` 代码层硬拒绝写 ④ |
| | **Redis** | `intel-pipeline`（写 `taxonomy:aliases:v{N}`）<br>`cpa-core`（只读共享别名 + 会话）<br>`account-billing`（OTP / 限流 / Session） | 按 DB index 与键前缀隔离 |
| **认证、支付与短信** | 微信支付 V3 / 支付宝 (`alipay-sdk`) / 阿里云·腾讯云短信 | **`domains/account-billing/` 独占** | 仅签发标准 JWT（`auth_jwt_claims.schema.json`）；下游域无状态验签，绝不触碰支付/短信密钥 |
| **高校外部系统** | 四川轻化工大学 (`suse/10622`) 等 N 所高校 CAS / OIDC / 就业接口 | **`domains/campus-hub/` 独占** | 一校一适配器，对外只吐 `campus_identity.schema.json`（`scoring_effect="none"`）；未授权不爬虫 |
| **外部情报源与采集 Sidecar** | Tencent / Ashby / Greenhouse / Remotive / GitHub / ESCO / V2EX RSS<br>+ `RSSHub` / `TrendRadar MCP` / `Bocha` / `Tavily` | **`domains/intel-pipeline/` 独占** | 其他域绝不私自抓网写业务库；实时搜索必须回流 Bronze→Silver→Gold |
| **通用外部工具 MCP & 合规** | `time` / `fetch` / `deepwiki` / `context7`<br>+ 内容安全审核 / 推送分发 / 对象存储直传 | **`domains/agent-cloud/`**（L3 插件与 `mcp.public.yaml`） | 仅做通用协议、安全护栏与预算限流，不写业务真相 |
| **独立重算 Sidecar** | `parse-sidecar`（PDF 版面 / OCR / MinerU） | **`domains/cpa-core/document_intelligence`** | 异步队列调用，防止大文件 OOM 拖垮在线服务 |
| **可观测与评测飞轮** | `Langfuse`（可选自托管 Docker） | `agent-cloud`（上报 Trace）+ `evals/`（拉取 Bad Case） | 纯旁路，不可用时绝不影响主链路 |

---

## 4. 全景依赖拓扑图

```mermaid
flowchart TB
    CLIENTS["clients/* (Web 工作台 / 移动端 PA)"]
    CLIENTS -->|短信登录/注销/微信·支付宝下单| AB["domains/account-billing/ (TS · 认证 + 支付 + 权益)"]
    CLIENTS -->|Bearer JWT + SSE| PROFILE["deploy/profiles/mobile-career-pa.yaml"]

    SCHOOLS["N 所高校系统 (首批: 四川轻化工大学 suse/10622)"] --> CH["domains/campus-hub/ (TS · 多校适配网关)"]
    CH -->|标准身份绑定| AB
    CH -.标准化校招事件.-> IP

    AB -.JWT 验签 / 套餐配额 / 注销广播.-> AC
    AB -.注销清理事件.-> CC

    PROFILE --> AC["domains/agent-cloud/ (Python · 微内核 + L3 安全/扩展)"]
    AC -->|只读 MCP (5工具)| IP["domains/intel-pipeline/ (Python · 公共情报域)"]
    AC -->|Owner 绑定私有 MCP (6工具)| CC["domains/cpa-core/ (Python · 私有业务域)"]

    AC --> M_AC["远端模型槽位<br/>AGENT / VISION / REFLECT"]
    AC --> EXT_MCP["通用公开 MCP & 内容安全"]
    AC -.旁路 Trace.-> LF["Langfuse (可选)"]

    IP --> M_IP["可选抽取小模型<br/>INTEL_EXTRACT_MODEL"]
    IP --> EXT_DATA["外部采集源 & Sidecar"]
    IP -->|写公共表 / 子图①②③| INFRA["基础存储 (MySQL · Neo4j · Redis)"]
    AB -->|写 auth_* / billing_*| INFRA
    CH -->|写 campus_*| INFRA

    CC -->|写私有表 / 子图④| INFRA
    CC -->|异步解析| PARSE["parse-sidecar (独占挂载 models/)"]

    EVAL["evals/ (Inspect AI)"] -.黑盒/白盒验证.-> AC & IP & CC
    EVAL --> M_JUDGE["异构裁判模型 (EVAL_JUDGE != TARGET)"]
    LF -.Bad Case 回流.-> EVAL
```

---

## 5. 多语言业务域 / 新外域接入规范（零耦合扩展协议）

后续无论是新增 **Go / TypeScript / Rust / Python** 业务域，还是接入新的外部数据/工具域，均遵循以下 4 条硬规范，**无需改动 `domains/agent-cloud/kernel/`**：

1. **独立目录与运行时**：放在 `domains/<new-domain>/`（或外部独立服务），自带语言工具链（`go.mod` / `package.json` / `Cargo.toml` / `pyproject.toml`）与独立单测，禁止跨 `domains/*` 直接源码导入。
2. **协议解耦接入**：对外仅通过 **MCP（`stdio` 或 `streamable-http`）** 暴露工具/资源，或提供声明式 `skills/` 目录；涉及用户私有数据必须由服务进程启动环境绑定身份（严禁信任模型入参的 `user_id`）。
3. **契约与迁移外置**：端云共享数据结构统一沉淀到 `packages/contracts/*.schema.json`；有状态表结构按编号追加到 `deploy/migrations/`（如 `003_<domain>.sql`），基础设施编排追加到 `deploy/compose/`。
4. **声明式装配与门禁**：在 `deploy/profiles/<product>.yaml` 中声明新域的 MCP server 与 `skill_dirs`，并在 `scripts/check_all.sh` 追加该域的测试/构建门禁即可纳入全仓回归。

