"""L1 Collectors — external source adapters (only return RawDocuments, zero business logic)."""

from collectors.ats_collector import AshbyCollector, GreenhouseCollector
from collectors.base import CollectorResult
from collectors.esco_collector import EscoTaxonomyCollector
from collectors.github_projects_collector import GitHubProjectsCollector
from collectors.remotive_collector import RemotiveCollector
from collectors.rss_collector import RssCollector, RssHubCollector
from collectors.tencent_collector import TencentCareersCollector
from collectors.trendradar_collector import TrendRadarCollector
from collectors.web_search_collector import WebSearchCollector

__all__ = [
    "CollectorResult",
    "TencentCareersCollector",
    "AshbyCollector",
    "GreenhouseCollector",
    "RemotiveCollector",
    "GitHubProjectsCollector",
    "EscoTaxonomyCollector",
    "RssCollector",
    "RssHubCollector",
    "WebSearchCollector",
    "TrendRadarCollector",
]
