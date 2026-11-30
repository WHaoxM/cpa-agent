"""A bounded student exploration lifecycle, not a market scorer or Agent engine.

Domain records live in MySQL. Existing plans, attachment readers and the configured
LLM client remain authoritative; a model never submits the student's decision.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from typing import Callable

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from .positioning import experience_items
from .prompts import read_prompt


@dataclass(frozen=True)
class ExplorationPorts:
    """Host capabilities; the domain never resolves a Principal."""

    redact_text: Callable
    load_confirmed_profile: Callable
    safe_context: Callable
    session_manager: Callable
    plan_store: Callable
    file_service: Callable
    personal_resource: Callable
    analysis_service: Callable
    model_json: Callable
    transaction_reader: type


class ExplorationConflict(ValueError):
    pass


def decoded(value, default=None):
    if isinstance(value, str):
        return json.loads(value)
    return value if value is not None else ({} if default is None else default)


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def fingerprint(value):
    return hashlib.sha256(encoded(value).encode('utf-8')).hexdigest()


def clean(value, maximum, label, *, redact):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= maximum:
        raise ValueError(f'{label}需填写 1 至 {maximum} 个字')
    return redact(value.strip(), max_len=None)


def strict(payload, fields):
    if not isinstance(payload, dict) or set(payload) - set(fields):
        raise ValueError('请求包含不支持的字段，不能指定归属、报告或来源版本')


def validate_selection(payload, allowed_roles, *, redact):
    strict(payload, {'selected_role', 'question', 'reason', 'weekly_hours'})
    if payload.get('selected_role') not in allowed_roles:
        raise ValueError('请从本次比较的方向中选择一个进行尝试')
    return {'selected_role': payload['selected_role'],
            'question': clean(payload.get('question'), 500, '想验证的问题', redact=redact),
            'reason': clean(payload.get('reason'), 1000, '选择理由', redact=redact),
            'weekly_hours': clean(payload.get('weekly_hours'), 120, '本周投入时间', redact=redact)}


def project_candidate(row, skills):
    role = row.get('role_name')
    damaged = re.compile(r'[\ufffd\u0080-\u009f]|æœ|å™|å­|Ã|Â')
    if not isinstance(role, str) or not role.strip() or damaged.search(role):
        return None
    raw = decoded(row.get('core_skills'), [])
    names = []
    for item in raw if isinstance(raw, list) else []:
        name = item if isinstance(item, str) else item.get('name') if isinstance(item, dict) else None
        if isinstance(name, str) and name.strip() and not damaged.search(name) and name.strip() not in names:
            names.append(name.strip())
    known = {s.casefold() for s in skills}
    category = row.get('category')
    if not isinstance(category, str) or not category or damaged.search(category):
        category = '分类待核对'
    return {'role_name': role.strip(), 'category': category,
            'skills': names, 'matched_skills': [n for n in names if n.casefold() in known],
            'source_status': 'unverified_catalogue',
            'source_note': '职业目录中的技能线索，不代表实时招聘要求或适合程度'}


def _public_model_text(value, maximum, *, redact):
    result = clean(value, maximum, '生成内容', redact=redact)
    if re.search(r'https?://|career://|(?:task|plan|art|round|exp)_[a-f0-9]{8,}|[a-f0-9]{32,}', result, re.I):
        raise ValueError('生成内容含有未经核验的链接或内部标识，未保存，请重试')
    return result


def validate_steps(payload, *, redact):
    strict(payload, {'steps'})
    steps = payload.get('steps')
    if not isinstance(steps, list) or not 3 <= len(steps) <= 5:
        raise ValueError('试做计划需要 3 至 5 个具体步骤')
    result = []
    for step in steps:
        strict(step, {'title', 'detail'})
        result.append({'title': _public_model_text(step.get('title'), 160, redact=redact),
                       'detail': _public_model_text(step.get('detail'), 600, redact=redact)})
    return result


def validate_review(payload, *, redact):
    fields = {'observed', 'difficulties', 'uncertain', 'next_options'}
    strict(payload, fields)
    if set(payload) != fields:
        raise ValueError('复盘尚未形成完整结构，未保存')
    result = {}
    for key in fields:
        value = payload[key]
        # Models commonly express alternatives as a list. It is the same
        # bounded public prose, not a new action/decision protocol.
        if key == 'next_options' and isinstance(value, list) and 1 <= len(value) <= 3 and all(isinstance(v, str) for v in value):
            value = '\n'.join(value)
        result[key] = _public_model_text(value, 1600, redact=redact)
    return result


def model_json(instruction, evidence, *, max_tokens, response_format=None, output_function=None, llm_factory):
    """Use the existing model/budget client. Never silently slice source text."""
    body = encoded(evidence)
    if len(body) > 18000:
        raise ValueError('本轮资料超过读取范围，未生成；请缩小比较范围或精简练习说明后重试')
    output = ({'output_function': output_function} if output_function is not None else
              {'response_format': response_format or {'type': 'json_object'}})
    reply = llm_factory().chat_with_metadata(messages=[
        {'role': 'system', 'content': instruction +
         read_prompt("model-boundary")},
        {'role': 'user', 'content': body},
    ], temperature=0.2, max_tokens=max_tokens, **output)
    finished = reply.finish_reason == 'tool_calls' if output_function is not None else reply.finish_reason in (None, 'stop')
    if not finished or getattr(reply.context_status, 'fits', None) is False:
        raise ValueError('本轮生成或读取范围不完整，未保存为完整结果；请缩小范围后重试')
    value = str(reply.text or '').strip()
    fenced = re.fullmatch(r'```(?:json)?\s*(.*?)\s*```', value, re.S | re.I)
    if fenced:
        value = fenced.group(1)
    try:
        return json.loads(value)
    except (ValueError, TypeError) as exc:
        raise ValueError('模型未返回完整可核对的内容，原记录保留，请稍后重试') from exc


class ExplorationService:
    def __init__(self, mysql, ports: ExplorationPorts):
        self.mysql = mysql
        self.ports = ports
        self._clean = partial(clean, redact=ports.redact_text)
        self._selection = partial(validate_selection, redact=ports.redact_text)
        self._validate_steps = partial(validate_steps, redact=ports.redact_text)
        self._validate_review = partial(validate_review, redact=ports.redact_text)

    def _in_transaction(self, conn):
        return ExplorationService(self.ports.transaction_reader(conn), self.ports)

    def context(self, student_id):
        """Only selected, redacted owner facts; directory skills are not evidence of mastery."""
        row = self.mysql.fetch_one('SELECT profile_json FROM student_profile WHERE student_id=:sid', {'sid': student_id})
        profile = {}
        status = 'missing'
        if row:
            raw = decoded(row['profile_json'])
            if raw.get('_resume_confirmation'):
                profile = self.ports.load_confirmed_profile(self.mysql, student_id)
                status = 'confirmed'
        skills = []
        for item in profile.get('skills') or []:
            name = item if isinstance(item, str) else item.get('name') if isinstance(item, dict) else None
            if isinstance(name, str) and name.strip() not in skills:
                skills.append(name.strip())
        facts = {'resume_status': status,
                 'resume_version': (profile.get('_resume_confirmation') or {}).get('task_id'),
                 'skills': skills,
                 'projects': [{k: item[k] for k in ('name', 'role', 'desc', 'description') if k in item}
                              for item in profile.get('projects') or [] if isinstance(item, dict)],
                 'experiences': experience_items(profile),
                 'self_report': profile.get('_user_self_report') or {},
                 'skill_exploration': profile.get('_skill_exploration') or {}}
        reflection = self.mysql.fetch_one('''SELECT reflection_snapshot FROM student_self_assessment
            WHERE student_id=:sid AND reflection_snapshot IS NOT NULL ORDER BY id DESC LIMIT 1''', {'sid': student_id})
        facts['self_reflection'] = decoded(reflection['reflection_snapshot']) if reflection else None
        # Redact prose recursively before storage, not just at model egress.
        facts = self.ports.safe_context(facts)
        rows = self.mysql.fetch_all('''SELECT role_name,category,core_skills FROM career_insights
            ORDER BY role_name ASC LIMIT 61''')
        candidates = [c for row in rows[:60] if (c := project_candidate(row, skills))]
        return {'facts': facts, 'version': fingerprint(facts), 'candidates': candidates,
                'catalogue_partial': len(rows) > 60 or len(candidates) != len(rows[:60]),
                'boundary': '技能线索用于探索，不是胜任力评级；自评、自述和练习不自动成为简历事实。'}

    def list(self, sid, role=None):
        if role is not None and (not isinstance(role, str) or not role.strip() or len(role) > 100):
            raise ValueError('方向名称无效')
        rows = self.mysql.fetch_all('''SELECT exploration_id,revision,draft_json,created_at,updated_at
            FROM career_exploration WHERE student_id=:sid ''' +
            ("AND JSON_CONTAINS(JSON_EXTRACT(draft_json,'$.compared_roles'),JSON_QUOTE(:role)) " if role else '') +
            'ORDER BY created_at DESC,exploration_id DESC LIMIT 20', {'sid': sid, **({'role': role} if role else {})})
        items = [{**row, 'draft': decoded(row.pop('draft_json'))} for row in rows]
        if role:
            # Bounded, owner-only projection. Never restore a stale result as current.
            for item in items:
                record = self.get(item['exploration_id'], sid)
                turns = record['analysis_turns']
                latest = turns[-1] if turns else None
                result = (latest or {}).get('result') or {}
                positioning = result.get('positioning')
                item['source_status'] = record['source_status']
                item['analysis_available'] = record['analysis_available']
                item['latest_analysis'] = ({'status': latest['status'], 'stale': latest['stale'],
                    'positioning': positioning if positioning and positioning.get('role') == role and not latest['stale'] else None}
                    if latest else None)
        return items

    def _owner(self, eid, sid, conn=None, lock=False):
        sql = 'SELECT * FROM career_exploration WHERE exploration_id=:eid AND student_id=:sid'
        if conn is not None:
            row = conn.execute(text(sql + (' FOR UPDATE' if lock else '')), {'eid': eid, 'sid': sid}).mappings().first()
        else:
            row = self.mysql.fetch_one(sql, {'eid': eid, 'sid': sid})
        if not row:
            raise LookupError('探索记录不存在或不属于当前账号')
        return dict(row)

    def _revision(self, row, revision):
        if type(revision) is not int or revision != row['revision']:
            raise ExplorationConflict('记录已在另一处更新，请重新载入后核对；本页输入尚未覆盖')

    def create(self, sid, payload):
        strict(payload, {'request_id', 'interest', 'session_id'})
        key = payload.get('request_id')
        if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9_-]{8,64}', key):
            raise ValueError('创建请求缺少有效的重试标识')
        prior = self.mysql.fetch_one('SELECT exploration_id FROM career_exploration WHERE student_id=:sid AND request_id=:key', {'sid': sid, 'key': key})
        if prior:
            return self.get(prior['exploration_id'], sid)
        interest = payload.get('interest', '')
        if not isinstance(interest, str) or len(interest) > 64:
            raise ValueError('兴趣说明限 64 字')
        bound_session = payload.get('session_id')
        if bound_session:
            session = self.ports.session_manager().refresh_session(bound_session, require_authoritative=True)
            if not session or session.student_id != sid:
                raise PermissionError('不能绑定他人或失效的任务会话')
        sources = self.context(sid)
        eid = 'exp_' + uuid.uuid4().hex[:24]
        params = {'eid': eid, 'sid': sid, 'key': key, 'session': bound_session or 'session_' + uuid.uuid4().hex[:12],
                  'draft': encoded({'interest': self.ports.redact_text(interest, max_len=None), 'compared_roles': []}), 'sources': encoded(sources)}
        try:
            self.mysql.execute('''INSERT INTO career_exploration
                (exploration_id,student_id,request_id,session_id,revision,draft_json,sources_json)
                VALUES (:eid,:sid,:key,:session,1,:draft,:sources)''', params, commit=True)
        except IntegrityError:
            prior = self.mysql.fetch_one('SELECT exploration_id FROM career_exploration WHERE student_id=:sid AND request_id=:key', {'sid': sid, 'key': key})
            if not prior:
                raise
            eid = prior['exploration_id']
        return self.get(eid, sid)

    def patch(self, eid, sid, payload):
        strict(payload, {'expected_revision', 'compared_roles', 'interest', 'refresh_sources', 'selection_draft'})
        row = self._owner(eid, sid)
        self._revision(row, payload.get('expected_revision'))
        sources = self.context(sid) if payload.get('refresh_sources') is True else decoded(row['sources_json'])
        draft = decoded(row['draft_json'])
        if 'compared_roles' in payload:
            roles = payload['compared_roles']
            valid = {c['role_name'] for c in sources['candidates']}
            if not isinstance(roles, list) or len(roles) > 2 or len(set(map(str, roles))) != len(roles) or any(not isinstance(r, str) or r not in valid for r in roles):
                raise ValueError('请从实际目录中选择至多两个不同方向')
            draft['compared_roles'] = roles
        if 'interest' in payload:
            draft['interest'] = self._clean(payload['interest'], 64, '兴趣说明')
        if 'selection_draft' in payload:
            selection = payload['selection_draft']
            strict(selection, {'selected_role', 'question', 'reason', 'weekly_hours'})
            limits = {'selected_role': 100, 'question': 500, 'reason': 1000, 'weekly_hours': 120}
            if any(not isinstance(v, str) or len(v) > limits[k] for k, v in selection.items()):
                raise ValueError('探索草稿内容超出范围')
            if selection.get('selected_role') and selection['selected_role'] not in draft['compared_roles']:
                raise ValueError('草稿方向必须属于本次比较')
            draft['selection_draft'] = {k: self.ports.redact_text(v, max_len=None) for k, v in selection.items()}
        with self.mysql.engine.begin() as conn:
            current = self._owner(eid, sid, conn, True)
            self._revision(current, payload.get('expected_revision'))
            conn.execute(text('''UPDATE career_exploration SET draft_json=:draft,sources_json=:sources,
                revision=revision+1,updated_at=NOW() WHERE exploration_id=:eid'''),
                {'draft': encoded(draft), 'sources': encoded(sources), 'eid': eid})
        return self.get(eid, sid)

    def round_for_owner(self, rid, sid):
        row = self.mysql.fetch_one('''SELECT r.*,e.student_id,e.session_id FROM career_exploration_round r
            JOIN career_exploration e ON e.exploration_id=r.exploration_id
            WHERE r.round_id=:rid AND e.student_id=:sid''', {'rid': rid, 'sid': sid})
        if not row:
            raise LookupError('尝试轮次不存在或不属于当前账号')
        return row

    def source_status(self, sources, sid):
        try:
            current = self.context(sid)
            if current['version'] != sources['version']:
                return 'expired'
            saved = {c['role_name']: c for c in sources['candidates']}
            now = {c['role_name']: c for c in current['candidates']}
            if any(now.get(name) != candidate for name, candidate in saved.items()):
                return 'expired'
            return 'current'
        except Exception:
            return 'unavailable'

    def require_current_sources(self, row, sid):
        if self.source_status(decoded(row['sources_json']), sid) != 'current':
            raise ExplorationConflict('本轮参考资料已变化或暂不可核对，请回探索页刷新资料后开始新一轮；旧进度仍保留')

    def plan_source(self, rid, sid):
        row = self.round_for_owner(rid, sid)
        return {'kind': 'career_exploration', 'label': '本轮方向探索与本人提交资料',
                'status': self.source_status(decoded(row['sources_json']), sid),
                'exploration_id': row['exploration_id'], 'round_id': rid}

    def start_round(self, eid, sid, payload):
        if isinstance(payload, dict) and 'proposal_id' in payload:
            return self.ports.analysis_service(self.mysql).confirm(eid, sid, payload)
        strict(payload, {'expected_revision', 'selected_role', 'question', 'reason', 'weekly_hours'})
        row = self._owner(eid, sid)
        draft = decoded(row['draft_json'])
        selection = self._selection({k: v for k, v in payload.items() if k != 'expected_revision'}, draft.get('compared_roles') or [])
        self.require_current_sources(row, sid)
        with self.mysql.engine.begin() as conn:
            row = self._owner(eid, sid, conn, True)
            rounds = list(conn.execute(text('SELECT * FROM career_exploration_round WHERE exploration_id=:eid ORDER BY ordinal DESC LIMIT 1'), {'eid': eid}).mappings())
            if rounds and not rounds[0]['decision_json'] and not rounds[0]['closed_reason']:
                if decoded(rounds[0]['selection_json']) != selection:
                    raise ExplorationConflict('上一轮尚未作出决定，请先继续或复盘原尝试')
                return self._in_transaction(conn).get(eid, sid)
            self._revision(row, payload.get('expected_revision'))
            # Draft may have changed after the initial read.
            self._selection(selection, decoded(row['draft_json']).get('compared_roles') or [])
            rid = 'round_' + uuid.uuid4().hex[:24]
            round_sources = decoded(row['sources_json'])
            compared = decoded(row['draft_json']).get('compared_roles') or []
            round_sources['candidates'] = [c for c in round_sources['candidates'] if c['role_name'] in compared]
            conn.execute(text('''INSERT INTO career_exploration_round
                (round_id,exploration_id,ordinal,selection_json,sources_json)
                VALUES (:rid,:eid,:ordinal,:selection,:sources)'''),
                {'rid': rid, 'eid': eid, 'ordinal': (rounds[0]['ordinal'] + 1) if rounds else 1,
                 'selection': encoded(selection), 'sources': encoded(round_sources)})
            conn.execute(text('UPDATE career_exploration SET revision=revision+1,updated_at=NOW() WHERE exploration_id=:eid'), {'eid': eid})
        return self.get(eid, sid)

    def restart_unplanned(self, eid, rid, sid, payload):
        """Explicitly retain an abandoned choice, without inventing a decision."""
        strict(payload, {'expected_revision'})
        with self.mysql.engine.begin() as conn:
            parent = self._owner(eid, sid, conn, True)
            row = conn.execute(text('SELECT * FROM career_exploration_round WHERE round_id=:rid AND exploration_id=:eid FOR UPDATE'),
                               {'rid': rid, 'eid': eid}).mappings().first()
            if not row:
                raise LookupError('轮次不属于这次探索')
            if row['closed_reason']:
                return self._in_transaction(conn).get(eid, sid)
            self._revision(parent, payload.get('expected_revision'))
            if row['plan_id'] or row['decision_json']:
                raise ExplorationConflict('已有试做计划的轮次请通过复盘作决定，不丢弃原实践记录')
            conn.execute(text("UPDATE career_exploration_round SET closed_reason='reprepared_before_plan' WHERE round_id=:rid"), {'rid': rid})
            conn.execute(text('UPDATE career_exploration SET revision=revision+1,updated_at=NOW() WHERE exploration_id=:eid'), {'eid': eid})
        return self.get(eid, sid)

    def _session(self, row, sid):
        manager = self.ports.session_manager()
        session = manager.get_session(row['session_id'])
        if session and session.student_id != sid:
            raise PermissionError('探索会话归属不一致')
        if not session:
            session = manager.create_session(student_id=sid, session_id=row['session_id'])
        if session.student_id != sid:
            raise PermissionError('探索会话归属不一致')

    def generate_plan(self, eid, rid, sid):
        row = self.round_for_owner(rid, sid)
        if row['exploration_id'] != eid:
            raise LookupError('轮次不属于这次探索')
        store = self.ports.plan_store(self.mysql)
        if row['plan_id']:
            return self.get(eid, sid)
        if row['closed_reason']:
            raise ExplorationConflict('这一轮已保留为未开始的历史选择，请重新确认下一轮')
        self.require_current_sources(row, sid)
        selection = decoded(row['selection_json'])
        sources = decoded(row['sources_json'])
        selected = next(c for c in sources['candidates'] if c['role_name'] == selection['selected_role'])
        evidence = {'student_selection': selection, 'student_facts': sources['facts'], 'direction': selected,
                    'purpose': '用一次低风险练习了解自己是否愿意继续这个方向，不是岗位胜任或能力认证'}
        steps = self._validate_steps(self.ports.model_json(
            read_prompt("practice-plan"),
            evidence, max_tokens=1500))
        self._session(row, sid)
        store.create_exploration_steps(steps, student_id=sid, session_id=row['session_id'], round_id=rid)
        return self.get(eid, sid)

    def evidence_version(self, plan, sid):
        items = []
        for step in plan['steps']:
            evidence = step.get('evidence')
            attachment = (evidence or {}).get('attachment')
            meta = None
            if attachment:
                try:
                    meta = self.ports.file_service().get(attachment['file_id'])
                    if not meta or meta.get('student_id') != sid or meta.get('session_id') != plan['session_id']:
                        meta = {'status': 'unavailable'}
                except Exception:
                    meta = {'status': 'unavailable'}
            items.append({'step': step['step_id'], 'completed': step['completed'],
                          'summary': (evidence or {}).get('summary'), 'attachment': meta})
        return fingerprint({'items': items, 'source': plan['source']})

    def _plan(self, row, sid):
        plan = self.ports.plan_store(self.mysql, schema_ready=isinstance(self.mysql, self.ports.transaction_reader)).get_for_owner(row['plan_id'], student_id=sid) if row['plan_id'] else None
        if row['plan_id'] and not plan:
            raise LookupError('本轮计划未通过权威记录校验')
        return plan

    def generate_review(self, eid, rid, sid, payload):
        strict(payload, {'expected_revision', 'reflection'})
        reflection = self._clean(payload.get('reflection'), 2000, '实践感受或遇到的困难')
        parent = self._owner(eid, sid)
        row = self.round_for_owner(rid, sid)
        if row['exploration_id'] != eid:
            raise LookupError('轮次不属于这次探索')
        if row['decision_json']:
            raise ExplorationConflict('这一轮已经作出决定，历史复盘不再覆盖；请开始下一轮')
        plan = self._plan(row, sid)
        if not plan:
            raise ValueError('请先形成一次尝试安排，再记录实践或讨论遇到的困难')
        version = self.evidence_version(plan, sid)
        prior = decoded(row['review_json'])
        if prior and prior['evidence_version'] == version and prior['reflection'] == reflection:
            return self.get(eid, sid)
        self._revision(parent, payload.get('expected_revision'))
        pages = [self.ports.personal_resource(self.mysql, student_id=sid,
                 uri='career://me/action-plans/' + plan['plan_id'], section='evidence', offset=offset, limit=3)
                 for offset in range(0, len(plan['steps']), 3)]
        reading = []
        submissions = []
        planned_titles = []
        for page in pages:
            for item in page['data']:
                step = item['step']
                planned_titles.append({'position': step['position'],
                                       'progress_self_marked_only': step.get('progress_self_marked', step.get('completed', False))})
                record = item['step'].get('practice_record') or {}
                if record:
                    submissions.append({'position': step['position'], 'student_submission': record})
                if record.get('attachment'):
                    attachment = record['attachment']
                    reading.append({'name': attachment.get('filename') or '练习附件', 'status': attachment['read_status']})
        report = self._validate_review(self.ports.model_json(
            read_prompt("practice-review"),
            {'selection': decoded(row['selection_json']),
             'task_background_not_execution_evidence': planned_titles,
             'student_submissions': submissions,
             'student_reflection': reflection, 'source_status': plan['source']['status']}, max_tokens=2200))
        # Facts are quoted from the authoritative student records, not inferred
        # from a completed checkbox or copied out of the generated assignment.
        quotes = [f"第 {item['position']} 步的本人文字记录：{item['student_submission']['summary']}" for item in submissions]
        quotes.append('本人填写的实践感受或困难：' + reflection)
        report['observed'] = '\n\n'.join(quotes)
        review = {'content': report, 'reflection': reflection, 'evidence_version': version,
                  'attachments': reading, 'created_at': datetime.now().isoformat(),
                  'boundary': '基于学生提交材料的探索复盘，不是能力认证或职业结论'}
        # Model latency cannot overwrite newer student choices or practice records.
        with self.mysql.engine.begin() as conn:
            current = self._owner(eid, sid, conn, True)
            self._revision(current, payload.get('expected_revision'))
            conn.execute(text('SELECT step_id FROM agent_action_plan_step WHERE plan_id=:pid FOR UPDATE'), {'pid': plan['plan_id']})
            conn.execute(text('SELECT step_id FROM agent_action_plan_step_evidence WHERE plan_id=:pid FOR UPDATE'), {'pid': plan['plan_id']})
            bound = self._in_transaction(conn)
            latest = bound._plan(bound.round_for_owner(rid, sid), sid)
            if self.evidence_version(latest, sid) != version:
                raise ExplorationConflict('生成期间练习记录发生变化，未把旧复盘存为当前结果，请重新核对')
            conn.execute(text('UPDATE career_exploration_round SET review_json=:review WHERE round_id=:rid'), {'rid': rid, 'review': encoded(review)})
            conn.execute(text('UPDATE career_exploration SET revision=revision+1,updated_at=NOW() WHERE exploration_id=:eid'), {'eid': eid})
        return self.get(eid, sid)

    def decide(self, eid, rid, sid, payload):
        strict(payload, {'expected_revision', 'choice', 'reason'})
        if payload.get('choice') not in {'continue', 'adjust', 'switch'}:
            raise ValueError('请由本人选择继续、调整或换方向')
        decision = {'choice': payload['choice'], 'reason': self._clean(payload.get('reason'), 1000, '决定理由')}
        with self.mysql.engine.begin() as conn:
            parent = self._owner(eid, sid, conn, True)
            bound = self._in_transaction(conn)
            row = bound.round_for_owner(rid, sid)
            if row['exploration_id'] != eid:
                raise LookupError('轮次不属于这次探索')
            prior = decoded(row['decision_json'])
            if prior:
                if prior['choice'] == decision['choice'] and prior['reason'] == decision['reason']:
                    return bound.get(eid, sid)
                raise ExplorationConflict('本人决定已经保存；调整请开始新一轮，不改写历史')
            self._revision(parent, payload.get('expected_revision'))
            if row['plan_id']:
                conn.execute(text('SELECT step_id FROM agent_action_plan_step WHERE plan_id=:pid FOR UPDATE'), {'pid': row['plan_id']})
                conn.execute(text('SELECT step_id FROM agent_action_plan_step_evidence WHERE plan_id=:pid FOR UPDATE'), {'pid': row['plan_id']})
            review = decoded(row['review_json'])
            plan = bound._plan(row, sid)
            if not review or not plan or review['evidence_version'] != self.evidence_version(plan, sid):
                raise ExplorationConflict('请先核对基于当前练习记录的复盘，再作出本轮决定')
            decision['created_at'] = datetime.now().isoformat()
            conn.execute(text('UPDATE career_exploration_round SET decision_json=:decision WHERE round_id=:rid'), {'rid': rid, 'decision': encoded(decision)})
            conn.execute(text('UPDATE career_exploration SET revision=revision+1,updated_at=NOW() WHERE exploration_id=:eid'), {'eid': eid})
        return self.get(eid, sid)

    def get(self, eid, sid):
        row = self._owner(eid, sid)
        sources = decoded(row['sources_json'])
        rounds = self.mysql.fetch_all('SELECT * FROM career_exploration_round WHERE exploration_id=:eid ORDER BY ordinal ASC', {'eid': eid})
        result = []
        for entry in rounds:
            plan = self._plan(entry, sid)
            review = decoded(entry['review_json']) or None
            if review:
                review['status'] = 'current' if plan and review['evidence_version'] == self.evidence_version(plan, sid) else 'stale'
            result.append({'round_id': entry['round_id'], 'ordinal': entry['ordinal'],
                           'closed_reason': entry['closed_reason'],
                           'selection': decoded(entry['selection_json']),
                           'source_status': self.source_status(decoded(entry['sources_json']), sid),
                           'plan': {'plan_id': plan['plan_id'], 'artifact_id': plan['artifact_id'],
                                    'progress': plan['progress'],
                                    'steps': [{'title': s['title'], 'detail': s['detail']} for s in plan['steps']]} if plan else None,
                           'review': review, 'decision': decoded(entry['decision_json']) or None,
                           'created_at': str(entry['created_at'])})
        from sqlalchemy.exc import ProgrammingError
        try:
            turns = self.ports.analysis_service(self.mysql).list(eid, sid)
            analysis_available = True
        except ProgrammingError as exc:
            if getattr(exc.orig, 'args', (None,))[0] != 1146:
                raise
            # Existing explorations remain readable before the additive migration.
            turns, analysis_available = [], False
        return {'exploration_id': eid, 'revision': row['revision'], 'session_id': row['session_id'],
                'draft': decoded(row['draft_json']), 'sources': sources,
                'source_status': self.source_status(sources, sid), 'rounds': result,
                'analysis_turns': turns, 'analysis_available': analysis_available,
                'created_at': str(row['created_at']), 'updated_at': str(row['updated_at'])}
