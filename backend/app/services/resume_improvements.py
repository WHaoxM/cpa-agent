"""Compatibility and the existing resume-draft integration."""

from html import escape

from cpa_core.domains.career_navigation import resume_improvements as _domain
from cpa_core.domains.career_navigation.resume_improvements import (
    Advice, AdviceBody, VERSION, _unique_object, reading_question, target_for,
)

from .career_positioning import check_plain_interpretation


def synthesize(report, *, candidates):
    return _domain.synthesize(report, candidates=candidates, text_guard=check_plain_interpretation)


def convert_profile(profile):
    """No model call; refuse unsupported facts rather than silently omitting them."""
    from .resume_draft import validate_form
    from .resume_diagnostic_report import _META, _DISPLAY
    form=validate_form({})
    mapped={'name':'name','phone':'phone','email':'email','school':'school','major':'major','grade':'grade',
            'target_role':'targetRole','gpa':'gpa','summary':'summary','self_eval':'selfEval'}
    for source,target in mapped.items():
        if profile.get(source) is not None:form[target]=str(profile[source])
    form['skills']=[str(s) for s in profile.get('skills',[]) if isinstance(s,str)]
    unmapped=[]
    if any(not isinstance(s,str) for s in profile.get('skills',[])):
        unmapped.append('技能补充信息')
    for i,p in enumerate(profile.get('projects',[])):
        if not isinstance(p,dict):unmapped.append(f'项目 {i+1}');continue
        extras={k:v for k,v in p.items() if k not in {'name','role','desc','description','is_team'} and v not in (None,'',[],{})}
        if extras:unmapped.append(f'项目 {i+1} 的补充字段')
        desc=str(p.get('desc') or p.get('description') or '')
        if isinstance(p.get('is_team'),bool):desc+= '\n团队项目' if p['is_team'] else '\n个人项目'
        form['projects'].append({'name':str(p.get('name','')),'role':str(p.get('role','')),'desc':escape(desc)})
    if profile.get('degree') or form['school']:
        form['educations']=[{'school':form['school'],'major':form['major'],'degree':str(profile.get('degree') or ''),'period':'','gpa':form['gpa']}]
    for certificate in profile.get('certificates',[]):
        if isinstance(certificate,str):form['honors'].append({'type':'cert','label':certificate})
        else:unmapped.append('证书详情')
    for competition in profile.get('competitions',[]):
        if isinstance(competition,dict):
            form['honors'].append({'type':'award','label':' · '.join(str(v) for v in competition.values() if v is not None)})
        else:unmapped.append('竞赛详情')
    supported=set(mapped)|{'skills','projects','degree','certificates','competitions'}
    derived=set(_META)|{'semantic_facts','source_evidence'}
    for k,v in profile.items():
        if k not in supported|derived and not k.startswith('_') and v not in (None,'',[],{},0,False):
            unmapped.append(_DISPLAY.get(k,'其他已确认内容'))
    evidence=profile['_resume_confirmation'].get('source_evidence') or {}
    form['sourceText']='\n'.join(b.get('text','') for b in evidence.get('blocks',[]) if isinstance(b,dict))
    if evidence.get('missing_pages') or profile.get('failed_offsets'):unmapped.append('原文件尚未完整读取')
    return {'status':'mapping_incomplete' if unmapped else 'ready','form':validate_form(form),
            'unmapped_fields':unmapped,'notice':'预填仅整理已确认内容，请对照原文检查；建议没有自动写入。'}
