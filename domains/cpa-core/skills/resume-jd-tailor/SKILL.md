---
name: resume-jd-tailor
description: Multi-version JD-targeted resume tailoring with strict no-fabrication fact boundary and Wiki version isolation.
---

# 多版本简历定向改写 Skill（严禁编造经历）

## 硬性红线
1. **先做事实边界 Diff**：改写前必须先调用 `cpa_diagnose_resume(target_jd_text=..., target_role=...)`。
2. **严禁编造**：凡是落在 `do_not_fabricate` / `missing_jd_skills` 中的技能或项目，**绝对禁止**直接写进简历正文；只能列在“两周补齐建议”里，并配合 `intel_project_radar(missing_skills=..., max_hours=20)` 推荐最小实战项目。
3. **版本快照隔离**：定向改写稿写入个人 `wiki/resumes/<role_slug>.md`（保留时间戳与目标 JD 摘要），**绝不覆盖**主档案原文。
4. **量化已有事实**：只对 `matched_verified_skills` 对应的真实经历做 STAR 重排与关键词对齐，若用户缺少指标，用 `ask_user` 追问真实数字。
