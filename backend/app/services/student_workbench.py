"""Compatibility entry point for the student navigation workbench."""

from cpa_core.domains.career_navigation.workbench import StudentWorkbench, WorkbenchSourceInvalid, _payload

from .pipeline import require_confirmed_profile
from .resume_diagnostic_report import read_resume_diagnostic
from .student_self_report import portrait_scoring_current, revision as self_report_revision
from .agent_runtime.pipeline_reference import resolve_pipeline_task_ref


def _review_current(*args, **kwargs):
    from .school_tier_review import portrait_review_current
    return portrait_review_current(*args, **kwargs)


def _snapshot_api():
    from .student_portrait_snapshot import PortraitSnapshotInvalid, read_snapshot_for_task
    return read_snapshot_for_task, PortraitSnapshotInvalid


_workbench = StudentWorkbench(
    confirmed_profile=lambda *args, **kwargs: require_confirmed_profile(*args, **kwargs),
    read_diagnostic=lambda *args, **kwargs: read_resume_diagnostic(*args, **kwargs),
    scoring_current=portrait_scoring_current,
    self_report_revision=self_report_revision,
    resolve_task=resolve_pipeline_task_ref,
    review_current=_review_current,
    snapshot_api=_snapshot_api,
)
_portrait_state = _workbench._portrait_state
_diagnostic_state = _workbench._diagnostic_state
read_student_workbench = _workbench.read_student_workbench
