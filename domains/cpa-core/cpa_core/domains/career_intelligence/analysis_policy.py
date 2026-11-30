"""Career-exploration model instructions, policy and result validation."""

import json
import re
from functools import partial

from pydantic import ValidationError

from .exploration import _public_model_text, encoded, strict, validate_steps, validate_review
from .positioning import (
    CONTENT_VERSION, POSITIONING_INSTRUCTION, check_plain_interpretation,
    positioning_output_constraints, positioning_output_schema, validate_positioning,
)
from .prompts import read_prompt


_BUSINESS_INSTRUCTION = read_prompt("analysis-business", final_newline=True)
_OUTPUT_PROTOCOL = read_prompt("analysis-output", final_newline=True)
_READING_RULES = read_prompt("analysis-reading-rules")
_STRUCTURE_LIMITS = '\n以下是同一校验器的引用数量限制。\n【positioning结构约束】\n' + json.dumps(positioning_output_constraints(),ensure_ascii=False,separators=(',',':'))
INSTRUCTION = _BUSINESS_INSTRUCTION + _OUTPUT_PROTOCOL + _READING_RULES + POSITIONING_INSTRUCTION + _STRUCTURE_LIMITS


def analysis_instruction(bank, *, native_schema=False):
    """Scope generation to the actual answered question, not a new assessment.

    Reuse the conservative answered-turn recognizer. This is a task boundary,
    never a replacement model answer or an additional generation loop.
    """
    from .positioning import answered_duplicate_check_question,reading_question_options
    # The native corrective schema already contains the complete output shape
    # and exact bounds. Do not send a second (and possibly contrary) JSON demo.
    base = (_BUSINESS_INSTRUCTION + _READING_RULES + POSITIONING_INSTRUCTION
            if native_schema else INSTRUCTION)
    restored=[{**e,'quote':e.get('quote') or '；'.join(f['text'] for f in e.get('fragments',[]))} for e in bank]
    if not answered_duplicate_check_question(restored):
        if reading_question_options(bank):
            if not native_schema:
                # The root demo must teach the SAME current-question protocol,
                # not invite free text which a later sentence then forbids.
                base=base.replace('"next_action":{"kind":"clarify_experience|clarify_question|practice","text":"只做一件事","reader_gain":"听者能明白什么","evidence_ids":[],"anchors":[]}',
                                  '"next_action":{"kind":"clarify_experience","choice":"reading_question_options中的key"}')
            return base + ('\n【复用当前简历解读的问题】\n'
                '本轮bank提供reading_question_options，问题和理由已绑定当前简历原文。'
                'reading_known_fragments是原解读已讲清的片段：起点只选择这些片段并解释它的结果；不要从待澄清核对片段推断判重范围或方法。'
                '若先澄清，next_action只输出{"kind":"clarify_experience","choice":"已有key"}，不要写text/reader_gain/reason；'
                '服务端呈现同一开放问题及理由，不另造疑问、字段例子或实现选项。'
                'uncertainties只保留本人明确没做过的原文项，否则[]；不要在这里重写所选问题。'
                '若确需直接尝试，kind=practice按带来源的text/reader_gain输出；不要为完整性重做项目。')
        return base
    return base + ('\n【本轮已明确的回应范围】\n'
        '本人已补充分工与判定做法，正在询问下一步的用途。请回答如何把已有统计结果简短说明给别人，以及这样做能让别人弄清什么。'
        'next_action以说明已有结果为唯一尝试，不重跑查询、不改写规则、不检查新的异常、不生成方案。'
        '不再补举例子或技术问题，uncertainties没有必要新问题时留空；本人没讲解过这件事可按原话保留。')


def answered_repair_format(bank):
    """Narrow the existing ONE correction to its already-proven stage.

    Reuse the actual positioning schema and recognizer. No answer text,
    evidence, numeric bound, token cap or further correction is fabricated.
    """
    from .positioning import answered_duplicate_check_question, reading_question_options
    answered=answered_duplicate_check_question(bank)
    if not answered and not reading_question_options(bank):return None
    positioning=positioning_output_schema(bank)
    definitions=positioning.pop('$defs')
    if answered:
        definitions['_AnchoredNext']['properties']['kind']={'type':'string','const':'practice'}
        definitions['_AnchoredUncertainty']['properties']['kind']={'type':'string','const':'not_done'}
    comparison={'type':'object','additionalProperties':False,'required':['role','connection','unknown'],
                'properties':{k:{'type':'string'} for k in ('role','connection','unknown')}}
    schema={'type':'object','additionalProperties':False,'$defs':definitions,
            'required':['reply','question','comparisons','proposal','review','positioning'],
            'properties':{'reply':{'type':'string','const':''},'question':{'type':'null'},'proposal':{'type':'null'},
                          'review':{'type':'null'},'comparisons':{'type':'array','maxItems':0,'items':comparison},
                          'positioning':positioning}}
    return {'type':'json_schema','json_schema':{'name':'answered_personal_positioning','strict':True,'schema':schema}}


def exploration_repair_format(bank, roles):
    """Give the existing single correction the domain's actual response shape."""
    def record(properties):
        return {'type': 'object', 'additionalProperties': False,
                'required': list(properties), 'properties': properties}

    def prose(maximum, minimum=1):
        return {'type': 'string', 'minLength': minimum, 'maxLength': maximum}

    def nullable(field):
        return {'anyOf': [field, {'type': 'null'}]}

    role = {'type': 'string', 'enum': list(roles)}
    positioning = positioning_output_schema(bank)
    definitions = positioning.pop('$defs')
    positioning['properties']['role'] = role
    # The server resolves the anchor back to its original fragment and applies
    # claim checks. Supply only IDs that truly occur in the model's evidence.
    anchors = [
        (entry['kind'], record({'evidence_id': {'type': 'string', 'const': entry['id']},
                               'fragment_id': {'type': 'string', 'enum': [f['id'] for f in entry['fragments']]}}))
        for entry in bank if entry.get('fragments')
    ]
    if anchors:
        definitions['_Anchor'] = {'anyOf': [anchor for _, anchor in anchors]}
        personal = [anchor for kind, anchor in anchors if kind != 'direction_catalogue']
        if personal:
            positioning['properties']['anchors']['items'] = {'anyOf': personal}
    proposal = record({
        'selected_role': role, 'question': prose(500), 'weekly_hours': prose(120),
        'steps': {'type': 'array', 'minItems': 3, 'maxItems': 5,
                  'items': record({'title': prose(160), 'detail': prose(600)})},
    })
    comparison = record({'role': role, 'connection': prose(1200), 'unknown': prose(800)})
    schema = record({
        'reply': prose(2400, 0),
        'question': nullable(prose(500)),
        'comparisons': {'type': 'array', 'maxItems': len(roles), 'items': comparison},
        'proposal': nullable(proposal),
        'review': {'type': 'null'},  # A new exploration has no recorded trial.
        'positioning': nullable(positioning),
    })
    schema['$defs'] = definitions
    schema['anyOf'] = [
        {'properties': {'positioning': {'type': 'object'}, 'question': {'type': 'null'}}},
        {'properties': {'proposal': {'type': 'object'}, 'question': {'type': 'null'}}},
    ]
    return {'type': 'json_schema', 'json_schema': {
        'name': 'career_exploration_analysis', 'strict': True, 'schema': schema,
    }}


def complete_positioning_envelope(value):
    """Restore only absent presentation slots and IDs implied by actual anchors.

    Some compatible endpoints omit empty keys even with a response schema.
    This does not produce a positioning, accept extra keys, invent anchors,
    or override any explicitly supplied value. The ordinary validator still
    checks the full result against the owner's original, unprojected bank.
    """
    if not isinstance(value, dict) or not isinstance(value.get('positioning'), dict):
        return value
    result = dict(value)
    for field, empty in (
        ('reply', ''), ('question', None), ('comparisons', []), ('proposal', None), ('review', None),
    ):
        result.setdefault(field, empty)

    def complete_point(point):
        if not isinstance(point, dict) or 'evidence_ids' in point:
            return point
        anchors = point.get('anchors')
        if not isinstance(anchors, list) or not anchors or not all(
            isinstance(anchor, dict) and isinstance(anchor.get('evidence_id'), str) for anchor in anchors
        ):
            return point
        return {**point, 'evidence_ids': list(dict.fromkeys(a['evidence_id'] for a in anchors))}

    positioning = dict(result['positioning'])
    for name in ('connections', 'uncertainties'):
        values = positioning.get(name, [])
        if isinstance(values, list):
            positioning[name] = [complete_point(point) for point in values]
    if 'next_action' in positioning:
        positioning['next_action'] = complete_point(positioning['next_action'])
    result['positioning'] = positioning
    return result


def analysis_validation_feedback(error):
    """Field-level feedback from the actual validator, never a looser schema.

    Pydantic input excerpts can repeat untrusted prose and consume the repair
    budget; retain complete locations/messages, not candidate dumps or URLs.
    """
    if isinstance(error, ValidationError):
        return encoded([{'field': 'positioning.' + '.'.join(map(str, item['loc'])),
                         'message': item['msg']} for item in error.errors(include_input=False, include_url=False)])
    return str(error)


def discussion_history_turn(message, result):
    """Read the canonical question/reason already stored on a personal turn.

    Public text-only reply omits the reason and public question is deliberately
    null; neither omission means that the preceding turn asked no question.
    This remains discussion context, not evidence of a student's experience.
    """
    position=result.get('positioning') or {}
    # Prior v2 questions remain discussion context, never current v3 evidence.
    step=(position.get('next_action') or {}) if position.get('content_version') in {2,3,CONTENT_VERSION} else {}
    reply=result.get('reply')
    reason=step.get('reason')
    if reply and reason and reason not in reply:
        reply+='\n这一步的用途：'+reason
    return {'student_message':message,'assistant_reply':reply,
        'assistant_question':step.get('text') if step.get('kind') in {'clarify_experience','clarify_question'} else result.get('question')}


def validate_analysis(value, roles, *, allow_proposal=True, positioning_evidence=None,
                      require_grounding=False, redact):
    guard = partial(_public_model_text, redact=redact)
    fields = {'reply', 'question', 'comparisons', 'proposal', 'review'}
    _require_shape(value, fields | {'positioning'}, '顶层')
    if set(value) - {'positioning'} != fields:
        missing = ', '.join(sorted(fields - set(value)))
        raise ValueError(f'分析缺少字段：{missing}。请保留输入后重试')
    # Personal reading has one canonical body below. Do not force a second,
    # unused narrative just to satisfy the legacy wrapper's nonempty string.
    reply='' if value['reply']=='' and value.get('positioning') is not None else guard(value['reply'],2400)
    result = {'reply': reply, 'question': None,
              'comparisons': [], 'proposal': None, 'review': None}
    if value['question'] is not None:
        result['question'] = guard(value['question'], 500)
    rows = value['comparisons']
    if not isinstance(rows, list) or len(rows) > 8:
        raise ValueError('比较范围不符')
    grouped = {}
    for index, row in enumerate(rows):
        _require_shape(row, {'role', 'connection', 'unknown'}, f'comparisons[{index}]')
        if row.get('role') not in roles:
            raise ValueError('分析包含未选择的方向')
        target = grouped.setdefault(row['role'], {'connection': [], 'unknown': []})
        for key, limit in (('connection', 1200), ('unknown', 800)):
            content = guard(row.get(key), limit)
            if content not in target[key]:
                target[key].append(content)
    for role, parts in grouped.items():
        # A model may split one direction into several evidence links. Normalize
        # shape, not business meaning: retain all distinct text, never truncate.
        result['comparisons'].append({'role': role,
            'connection': guard('\n'.join(parts['connection']), 1200),
            'unknown': guard('\n'.join(parts['unknown']), 800)})
    # A practice discussion cannot offer a second plan behind the student's
    # existing progress. Ignore this ineligible candidate, not the actual review.
    # Clarification wins over an unconfirmed proposal. A model occasionally
    # returns both; do not promote its incomplete draft, but do not throw away
    # a usable question and force the student to resend the same discussion.
    proposal = value['proposal'] if allow_proposal and not result['question'] else None
    if proposal is not None:
        strict(proposal, {'selected_role', 'question', 'weekly_hours', 'steps'})
        if proposal.get('selected_role') not in roles:
            raise ValueError('尚需澄清，不能保存为待确认方案')
        raw_hours=proposal.get('weekly_hours')
        if type(raw_hours) in (int,float) and 0<raw_hours<=168:
            raw_hours=f'{raw_hours:g} 小时'
        hours = guard(raw_hours, 120)
        if re.fullmatch(r'\d+(?:\.\d+)?', hours):
            hours += ' 小时'
        result['proposal'] = {'selected_role': proposal['selected_role'],
            'question': guard(proposal.get('question'), 500),
            'weekly_hours': hours,
            'steps': validate_steps({'steps': proposal.get('steps')}, redact=redact)}
    if value['review'] is not None:
        result['review'] = validate_review(value['review'], redact=redact)
    if require_grounding and not value.get('positioning') and not result['proposal'] and not result['review']:
        raise ValueError('查看个人起点必须提供含原文锚点的解读，不能以普通正文绕过校验')
    if value.get('positioning') is not None:
        result['positioning'] = validate_positioning(value['positioning'], roles, positioning_evidence or [], require_grounding=require_grounding, text_guard=guard)
        position = result['positioning']
        # Old text-only clients receive the same grounded body, not a second
        # unchecked model answer that could contradict the structured reader.
        result['reply'] = position['starting_point'] + '\n\n下一步：' + position['next_action']['text']
        if require_grounding:
            if result['question']:
                try:
                    result['question'] = check_plain_interpretation(result['question'], bank=positioning_evidence, text_guard=guard)
                except ValueError as exc:
                    raise ValueError(f'question: {exc}') from exc
                if not result['proposal'] and not result['review']:
                    raise ValueError('question: 个人起点只允许null；澄清问题只放positioning.next_action.text，不能另生成第二个问题')
            # One visible next step, not another competing question beneath it.
            result['question'] = None
            # Older clients must not receive unchecked duplicate comparisons.
            result['comparisons'] = [{'role':position['role'],
                'connection':'\n'.join(p['text'] for p in position['connections']) or position['starting_point'],
                'unknown':'\n'.join(p['text'] for p in position['uncertainties']) or '可继续围绕这项具体任务讨论。'}]
        if position.get('reading_status') == 'needs_clarification':
            result['comparisons'] = [{'role':position['role'],'connection':position['starting_point'],
                'unknown':'具体实现范围还需本人说明，不能从未记录推断为没有做过。'}]
    return result


def _require_shape(value, fields, location):
    """Report the allowed keys to the existing correction without echoing model data."""
    try:
        strict(value, fields)
    except ValueError as exc:
        allowed = ', '.join(sorted(fields))
        raise ValueError(f'{location}必须是 JSON 对象且只能包含字段：{allowed}。') from exc
