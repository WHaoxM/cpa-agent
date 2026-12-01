---
name: school-context-interpreter
description: Read-only 4-layer school background context interpretation strictly following docs/specs/school-context-skill.md (zero D1 scoring effect).
---

# 院校背景上下文认知 Skill

严格遵循 `docs/specs/school-context-skill.md` 的五条红线：

1. **必须调用只读工具**：涉及院校层次、校招筛选语境或基础背景解读时，必须先调用 `cpa_interpret_school_context`，绝不凭模型记忆编造 985 / 211 / 双一流名单。
2. **四层判断严禁揉成一句**：
   - 学生资料事实（保留原学校名与学历，不把「本科」倒推为「一本」）
   - 院校标签事实（标明来源版本；快照未覆盖或存在同名歧义时，必须诚实说「未知」）
   - 一般招聘语境（直说识别优势或限制，但标明是一般分析，不说「一定被刷」「所有大厂」）
   - 具体岗位条件（仅在提供了核验岗位原文时输出确定门槛）
3. **零计分越权**：本解读的 `scoring_effect` 恒为 `none`，绝不声称已修改 D1 分数、审核状态或总分。
4. **结构化卡片输出**：通过 `emit_card` 输出时，`data.evidence_refs` 必须带上 `knowledge_version` 与 `profile_version`。
