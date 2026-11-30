"""Established public skills entrypoint with a host Neo4j client."""

from cpa_core.domains.knowledge_graph import public_skill_graph as _graph
# The existing full-text reader shares the same publisher-scope predicate.
from cpa_core.domains.knowledge_graph.public_skill_graph import QUERIES, SOURCE_ID, _public

from .db import get_neo4j_client


def query_public_skills(template, params=None, *, client=None):
    return _graph.query_public_skills(template, params, client=client, client_factory=get_neo4j_client)
