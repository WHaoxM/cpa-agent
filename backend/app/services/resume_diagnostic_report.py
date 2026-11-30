"""Existing Flask/worker service entry points for navigation reports."""

from config.prompt_loader import load_prompt
from cpa_core.domains.career_navigation.resume_diagnostic import (
    ResumeDiagnostic, ResumeReportNeedsInput, ResumeReportStale,
    _DISPLAY, _META, _ROLE_PROMPT_VERSION, _SYNTHESIS_VERSION,
    build_resume_diagnostic_report,
)

from .career_positioning import check_plain_interpretation
from .job_publication import canonical_json, content_sha256
from .pipeline import require_confirmed_profile


def _model_client():
    from ..utils.llm_client import get_llm_client
    return get_llm_client()


def _transaction_reader(connection):
    from .pipeline_events import ConfirmationTransaction
    return ConfirmationTransaction(connection)


def _published_jobs(*args, **kwargs):
    from .job_catalog_listing import list_published_job_candidates
    return list_published_job_candidates(*args, **kwargs)


_reports = ResumeDiagnostic(
    canonical_json=canonical_json,
    content_sha256=content_sha256,
    load_prompt=lambda *args, **kwargs: load_prompt(*args, **kwargs),
    confirmed_profile=lambda mysql, sid: require_confirmed_profile(mysql, sid),
    text_guard=check_plain_interpretation,
    model_factory=_model_client,
    transaction_reader=_transaction_reader,
    published_jobs=_published_jobs,
)

synthesis_facts = _reports.synthesis_facts
_question_choices = _reports._question_choices
synthesis_model = _reports.synthesis_model
validate_synthesis = _reports.validate_synthesis
project_reading_questions = _reports.project_reading_questions
_synthesize = _reports._synthesize
_synthesize_role_directions = _reports._synthesize_role_directions
_require_current = _reports._require_current
create_or_read_resume_diagnostic = _reports.create_or_read_resume_diagnostic
read_resume_diagnostic = _reports.read_resume_diagnostic
