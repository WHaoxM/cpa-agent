"""Host capabilities for the established owner-bound exploration lifecycle."""

from functools import partial

from cpa_core.domains.career_intelligence import exploration as _domain
from cpa_core.domains.career_intelligence.exploration import (
    ExplorationConflict, decoded, encoded, fingerprint, project_candidate, strict,
)

from .agent_runtime.tool_egress import redact_text
from .pipeline_events import ConfirmationTransaction


class _ExplorationRead(ConfirmationTransaction):
    """Reuse the active SQL transaction for exploration reads and plan adapters."""

    def fetch_one(self, sql, parameters=None):
        rows = self.fetch_all(sql, parameters)
        return dict(rows[0]) if rows else None


def _confirmed_profile(mysql, student_id):
    from .pipeline import require_confirmed_profile
    return require_confirmed_profile(mysql, student_id)


def _safe_context(facts):
    from .agent_runtime.business_resources import _safe
    return _safe(facts)


def _session_manager():
    from .session_manager import get_session_manager
    return get_session_manager()


def _plan_store(mysql, **settings):
    from .agent_runtime.action_plan_store import ActionPlanStore
    return ActionPlanStore(mysql, **settings)


def _file_service():
    from .agent_runtime.media.file_store import get_agent_file_service
    return get_agent_file_service()


def _personal_resource(*args, **kwargs):
    from .agent_runtime.personal_resources import read_personal_resource
    return read_personal_resource(*args, **kwargs)


def _analysis_service(mysql):
    from .career_exploration_analysis import AnalysisService
    return AnalysisService(mysql)


def _llm_client():
    from ..utils.llm_client import get_llm_client
    return get_llm_client()


clean = partial(_domain.clean, redact=redact_text)
_public_model_text = partial(_domain._public_model_text, redact=redact_text)
validate_selection = partial(_domain.validate_selection, redact=redact_text)
validate_steps = partial(_domain.validate_steps, redact=redact_text)
validate_review = partial(_domain.validate_review, redact=redact_text)
model_json = partial(_domain.model_json, llm_factory=_llm_client)

_HOST = _domain.ExplorationPorts(
    redact_text=redact_text,
    load_confirmed_profile=_confirmed_profile,
    safe_context=_safe_context,
    session_manager=_session_manager,
    plan_store=_plan_store,
    file_service=_file_service,
    personal_resource=_personal_resource,
    analysis_service=_analysis_service,
    model_json=lambda *args, **kwargs: model_json(*args, **kwargs),
    transaction_reader=_ExplorationRead,
)


class ExplorationService(_domain.ExplorationService):
    def __init__(self, mysql):
        super().__init__(mysql, _HOST)

    @classmethod
    def in_transaction(cls, conn):
        return cls(_ExplorationRead(conn))
