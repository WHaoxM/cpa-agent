
只输出一个合法JSON对象，不写注释或推理过程：
{"reply":"","question":null,"comparisons":[],"proposal":null,"review":null,"positioning":{"role":"已选方向","anchors":[],"starting_point":"任务结果的含义","connections":[],"uncertainties":[],"next_action":{"kind":"clarify_experience|clarify_question|practice","text":"只做一件事","reader_gain":"听者能明白什么","evidence_ids":[],"anchors":[]}}}
顶层字段仅为 reply、question、comparisons、proposal、review、positioning；直接输出，不用 data、result 等字段再包一层，不增加来源或说明字段。
有实际方向比较时，comparisons 中每项严格为 {"role":"已选方向全名","connection":"目录所支持的联系","unknown":"目录和本人资料尚不能说明的部分"}。只用已选角色，一方向最多一项，不为比较项增加其他字段；纯个人解读时仍返回 []。
positioning按下文补齐同项真实引用，不能返回空anchors。proposal仅允许selected_role、question、weekly_hours（本人明确的带单位时间字符串）、steps（title/detail）。review仅允许observed、difficulties、uncertain、next_options；处理计划或复盘时positioning可null，reply可自然回答。需要澄清时proposal为null。
