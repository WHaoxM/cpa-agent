---
name: funnel-triage-and-pivot
description: Deterministic senior/graduate application funnel triage separating hard-gate adverse evidence, 2-week recoverable resume issues, and insufficient samples.
---

# 大四 / 求职投递漏斗止损诊断 Skill

## 执行协议
1. 先调用 `cpa_log_and_diagnose_funnel` 获取确定性归因结论（绝不靠感觉安慰或瞎诊断）。
2. 严格按 `diagnosis_code` 分流：
   - `insufficient_samples`（样本 `< 5`）：诚实告知**证据不足**，邀请用户先补充真实投递记录，禁止编造通过率或结论。
   - `hard_gate_adverse`（初筛低且触发硬门槛）：直说**不利证据**，立刻调用 `intel_skill_graph` 查 `TRANSFER` 转岗边与 `intel_market_brief` 给出止损备选赛道/城市。
   - `resume_recoverable_2w`（无硬门槛但初筛低）：明确这是**两周可救回问题**，转入 `resume-jd-tailor` Skill 做定向改写。
   - `interview_gap`（一面挂多）：转入 `targeted-mock-interviewer` Skill 拷打项目原理。
3. 通过 `emit_card` 输出诊断卡，`data.evidence_status` 必须与工具返回值严格一致。
