"""Host wiring for the established career-direction inference functions."""

from cpa_core.domains.career_intelligence.role_inference import (
    SkillInput, apply_preferred_boost, canonicalize_skills, fetch_neo4j_role_requirements,
    finalize_candidates, idf_weight, normalize_skill_inputs, score_insights_coverage,
    score_neo4j_coverage, score_taxonomy_vote, skill_document_frequency,
    infer_roles_from_skills as _infer,
)

from .db import get_mysql_client, get_neo4j_client


def infer_roles_from_skills(skills, *, top_k=5, preferred_role=None, mysql_client=None, neo4j_client=None):
    return _infer(skills, top_k=top_k, preferred_role=preferred_role,
                  mysql_client=mysql_client, neo4j_client=neo4j_client,
                  mysql_factory=get_mysql_client, neo4j_factory=get_neo4j_client)
