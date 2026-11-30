"""Positioning policy with the existing confirmed-material readers."""

from functools import partial

from cpa_core.domains.career_intelligence import positioning as _domain
from cpa_core.domains.career_intelligence.positioning import (
    CONTENT_VERSION, POSITIONING_INSTRUCTION, _Anchor, answered_duplicate_check_question,
    bind_current_reading_questions, evidence_for_positioning, experience_items,
    positioning_output_constraints, positioning_output_schema, reading_question_options,
    unresolved_team_scope,
)

from .career_exploration import _public_model_text


check_plain_interpretation = partial(_domain.check_plain_interpretation, text_guard=_public_model_text)
validate_positioning = partial(_domain.validate_positioning, text_guard=_public_model_text)


def current_starting_sources(mysql, sid, confirmation_id):
    from .student_workbench import read_student_workbench
    from .student_portrait_snapshot import read_portrait_snapshot
    from .resume_diagnostic_report import read_resume_diagnostic

    return _domain.current_starting_sources(
        mysql, sid, confirmation_id,
        read_student_workbench=read_student_workbench,
        read_portrait_snapshot=read_portrait_snapshot,
        read_resume_diagnostic=read_resume_diagnostic,
    )
