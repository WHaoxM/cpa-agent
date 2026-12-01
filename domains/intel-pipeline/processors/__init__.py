"""L2 Processors — normalization, curation, fact extraction, deduplication, Gold aggregation & graph projection."""

from processors.deduplicator import FactDeduplicator
from processors.fact_extractor import FactExtractor
from processors.gold_aggregator import GoldAggregator
from processors.graph_projector import GraphProjector
from processors.normalizer import TaxonomyNormalizer
from processors.project_ranker import ProjectRanker
from processors.query_planner import QueryPlan, QueryPlanner
from processors.taxonomy_curator import TaxonomyCurator

__all__ = [
    "TaxonomyNormalizer",
    "TaxonomyCurator",
    "FactExtractor",
    "FactDeduplicator",
    "GoldAggregator",
    "GraphProjector",
    "ProjectRanker",
    "QueryPlan",
    "QueryPlanner",
]
