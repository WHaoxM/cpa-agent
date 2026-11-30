"""Established hybrid retrieval functions wired to the existing CPA data adapters."""

from cpa_core.domains.knowledge_graph.hybrid_retrieve import (
    RRF_K,
    CandidateCatalogUnavailable,
    HybridRetrieval,
    VectorRetrievalUnavailable,
    _matches_publication_binding,
    _norm_skill,
    _skill_names,
    rrf_fuse,
)

from .ability_graph_service import resolve_ability_role
from .db import get_mysql_client, get_neo4j_client, get_milvus_client


def get_embedding_service():
    from .embedding_service import get_embedding_service as factory

    return factory()


def list_published_job_candidates(*args, **kwargs):
    from .job_catalog_listing import list_published_job_candidates as lookup

    return lookup(*args, **kwargs)


def read_published_job(*args, **kwargs):
    from .job_publication import read_published_job as lookup

    return lookup(*args, **kwargs)


_retrieval = HybridRetrieval(
    get_mysql_client_fn=lambda: get_mysql_client(),
    get_neo4j_client_fn=lambda: get_neo4j_client(),
    get_milvus_client_fn=lambda: get_milvus_client(),
    get_embedding_service_fn=lambda: get_embedding_service(),
    list_published_job_candidates_fn=lambda *args, **kwargs: list_published_job_candidates(*args, **kwargs),
    read_published_job_fn=lambda *args, **kwargs: read_published_job(*args, **kwargs),
    resolve_ability_role_fn=lambda role: resolve_ability_role(role),
)
keyword_retrieve_jobs = _retrieval.keyword_retrieve_jobs
vector_retrieve_jobs = _retrieval.vector_retrieve_jobs
graph_hop_for_skills = _retrieval.graph_hop_for_skills
_safe_retrieval_hits = _retrieval._safe_retrieval_hits
project_public_jd_vector_hits = _retrieval.project_public_jd_vector_hits
hybrid_recommend = _retrieval.hybrid_recommend
build_match_explain = _retrieval.build_match_explain
