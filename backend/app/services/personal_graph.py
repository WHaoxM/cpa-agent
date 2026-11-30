"""Existing owner-bound personal graph entrypoints; confirmation stays host-owned."""

from cpa_core.domains.knowledge_graph import personal_graph as _graph
from cpa_core.domains.knowledge_graph.personal_graph import (
    INTEGRITY_QUERY,
    PAGE_SIZE,
    SKILLS_QUERY,
    SNAPSHOT_QUERY,
    SOURCE_ID,
    PersonalGraphSuperseded,
    _digest,
    _integrity_ok,
)

from .db import get_mysql_client


def _load_confirmed_profile(mysql, owner_student_id):
    from .pipeline import require_confirmed_profile

    return require_confirmed_profile(mysql, owner_student_id)


def confirmed_projection(mysql, owner_student_id):
    return _graph.confirmed_projection(mysql, owner_student_id, load_confirmed_profile=_load_confirmed_profile)


def publish_confirmed_personal_graph(mysql, client, *, owner_student_id, expected_source_task_id=None):
    from .pipeline_events import ConfirmationTransaction

    return _graph.publish_confirmed_personal_graph(
        mysql, client, owner_student_id=owner_student_id,
        expected_source_task_id=expected_source_task_id,
        load_confirmed_profile=_load_confirmed_profile,
        confirmation_transaction=ConfirmationTransaction,
    )


def query_personal_skills(client, *, owner_student_id: str, entity_name: str = "", offset: int = 0, mysql=None):
    return _graph.query_personal_skills(
        client, owner_student_id=owner_student_id, entity_name=entity_name, offset=offset,
        mysql=mysql, mysql_factory=get_mysql_client, load_confirmed_profile=_load_confirmed_profile,
    )
