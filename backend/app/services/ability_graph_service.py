"""Legacy ability-graph API and CLI entrypoints."""

from cpa_core.domains.knowledge_graph.ability_graph import DEFAULT_PACKAGE, AbilityGraph

from .db import get_mysql_client, get_neo4j_client


_graph = AbilityGraph(lambda: get_mysql_client(), lambda: get_neo4j_client())

resolve_ability_role = _graph.resolve_ability_role
clear_role_graph = _graph.clear_role_graph
import_role_payload = _graph.import_role_payload
load_package = _graph.load_package
get_ability_graph = _graph.get_ability_graph
get_course_system_graph = _graph.get_course_system_graph
generate_from_mysql = _graph.generate_from_mysql
