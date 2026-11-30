"""Bind the career resource bridge to the existing Flask business readers."""

from cpa_core.career_resources.resources import discover_resources, read_resource

from .business_resources import (
    OVERVIEW_URI, PORTRAIT_URI, RESUME_URI,
    list_current_resources, read_current_resource,
)


def _providers():
    from .match_report_resources import list_match_report_resources
    from .personal_resources import list_personal_resources
    from .resume_report_resources import list_resume_report_resources
    from ..career_exploration_resources import list_exploration_resources

    return (
        ("resume_portrait", list_current_resources),
        ("match_report", list_match_report_resources),
        ("resume_report", list_resume_report_resources),
        ("personal", list_personal_resources),
        ("exploration", list_exploration_resources),
    )


def _readers():
    yield _accepts_current_resource, read_current_resource, True
    from ..career_exploration_resources import URI, read_exploration_resource
    yield URI.fullmatch, read_exploration_resource, False
    from .match_report_resources import handles_uri, read_match_report_resource
    yield handles_uri, read_match_report_resource, True
    from .resume_report_resources import handles_uri as handles_resume_report_uri, read_resume_report_resource
    yield handles_resume_report_uri, read_resume_report_resource, False
    from .personal_resources import accepts_personal_resource, read_personal_resource
    yield accepts_personal_resource, read_personal_resource, False


def _accepts_current_resource(uri):
    return uri in {OVERVIEW_URI, RESUME_URI, PORTRAIT_URI}


def list_platform_resources(mysql, *, student_id: str) -> dict:
    return discover_resources(mysql, student_id=student_id, providers=_providers)


def read_platform_resource(
    mysql, *, student_id: str, uri: str, section: str = "overview",
    offset: int = 0, limit: int = 3, dimension: str = "",
) -> dict:
    return read_resource(
        mysql, student_id=student_id, uri=uri, section=section, offset=offset,
        limit=limit, dimension=dimension, readers=_readers,
    )
