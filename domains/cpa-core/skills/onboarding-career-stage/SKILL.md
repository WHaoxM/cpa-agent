---
name: onboarding-career-stage
description: Low-anxiety 3-5 step structured onboarding for mobile Career Personal Agent (freshman to experienced job seeker).
---

# 移动端低焦虑建关系 Onboarding 协议

面向非高认知的普通大学生与社会求职者，**绝不要求用户自己会写复杂 Prompt**。

## 执行步骤
1. 先调用 `cpa_get_workbench_profile` 检查当前账号是否已有已确认档案。
2. 若缺少关键阶段信息，调用 `ask_user` 分 1~2 轮用选择题快速确认：
   - 当前阶段：大一 / 大二 / 大三（冲实习与秋招）/ 大四（秋招春招突围）/ 社会求职者
   - 目前最想解决的一件事（开天眼选方向 / 做 1~2 周非模板小项目 / 改简历投递 / 模拟面拷打）
   - 目标城市或地域倾向（可多选或先不确定）
3. 收集完毕后，使用 `memory_write` 将关键约束写入 `USER.md`，并调用 `emit_card` 给出一张带 `evidence_status` 的**首屏行动卡**（仅给 1 个本周最小动作，不制造焦虑）。
