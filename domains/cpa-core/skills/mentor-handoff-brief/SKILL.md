---
name: mentor-handoff-brief
description: Compress user profile, project progress, and mock-interview gaps into a 1-page AI-to-Human senior mentor handoff brief.
---

# AI → 真人学长 1 页交接单 Skill

当学生需要预约真人学长/导师校准时，把零散对话压缩为 **1 页高信息密度交接单**，避免学长前 15 分钟全在问基础背景。

## 生成步骤
1. 调用 `cpa_get_workbench_profile` + `cpa_interpret_school_context` + `cpa_query_personal_graph` 拉取已确认背景。
2. 结合个人 `wiki/` 中的项目进展与 `wiki/interviews/weaknesses.md` 模拟面薄弱点，按以下固定结构输出并 `emit_card`：
   - **基础档案与目标**（学校/阶段/目标方向/时间窗口）
   - **已有真实弹药**（已核实核心技能 + 1~2 个已完成/进行中项目）
   - **已暴露的 3 个关键卡点**（直接列出需要真人学长拍板的决策或技术难点）
   - **证据状态声明**（标明哪些来自已核实档案、哪些为待核实假设）
