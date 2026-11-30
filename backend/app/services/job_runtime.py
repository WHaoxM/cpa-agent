"""CPA composition of the shared Celery app; task bodies remain with their domains."""

from __future__ import annotations

import os

from cpa_platform.jobs import create_celery_app


MEDIA_QUEUE = "cpa.media"
PIPELINE_QUEUE = os.environ.get("CPA_PIPELINE_QUEUE", "cpa.pipeline").strip() or "cpa.pipeline"
AGENT_QUEUE = os.environ.get("CPA_AGENT_QUEUE", "cpa.agent").strip() or "cpa.agent"


def _pipeline_replay_interval() -> int:
    try:
        seconds = int(os.environ.get("CPA_PIPELINE_REPLAY_INTERVAL_SECONDS", "60"))
    except ValueError:
        seconds = 60
    return max(5, min(seconds, 3600))


def _redis_url() -> str:
    explicit = (
        os.environ.get("CPA_MEDIA_BROKER_URL")
        or os.environ.get("CELERY_BROKER_URL")
        or os.environ.get("REDIS_URL")
    )
    if explicit:
        return explicit
    try:
        from ..config import Config

        return str(Config.REDIS_URL)
    except Exception:
        return "redis://localhost:6379/0"


celery_app = create_celery_app(
    name="cpa_agent_media",
    broker=_redis_url(),
    default_queue=MEDIA_QUEUE,
    task_routes={
        "cpa.media.*": {"queue": MEDIA_QUEUE},
        "cpa.graph.*": {"queue": "cpa.graph"},
        "cpa.pipeline.*": {"queue": PIPELINE_QUEUE},
        "cpa.agent.*": {"queue": AGENT_QUEUE},
        "cpa.catalog.*": {"queue": PIPELINE_QUEUE},
    },
    imports=(
        "app.services.personal_graph_jobs",
        "app.services.personal_entity_link_jobs",
        "app.services.pipeline_match_jobs",
        "app.services.pipeline_resume_jobs",
        "app.services.pipeline_portrait_jobs",
        "app.services.resume_diagnostic_jobs",
        "app.services.agent_runtime.agent_run_jobs",
        "app.services.job_source_verification_jobs",
        "app.services.agent_runtime.media.jobs",
    ),
    beat_schedule={
        "pipeline-match-replay": {
            "task": "cpa.pipeline.replay", "schedule": _pipeline_replay_interval(),
            "options": {"queue": PIPELINE_QUEUE},
        },
        "pipeline-resume-replay": {
            "task": "cpa.pipeline.resume_replay", "schedule": _pipeline_replay_interval(),
            "options": {"queue": PIPELINE_QUEUE},
        },
        "pipeline-portrait-replay": {
            "task": "cpa.pipeline.portrait_replay", "schedule": _pipeline_replay_interval(),
            "options": {"queue": PIPELINE_QUEUE},
        },
        "resume-diagnostic-replay": {
            "task": "cpa.pipeline.diagnostic_replay", "schedule": _pipeline_replay_interval(),
            "options": {"queue": PIPELINE_QUEUE},
        },
        "agent-run-replay": {
            "task": "cpa.agent.replay", "schedule": _pipeline_replay_interval(),
            "options": {"queue": AGENT_QUEUE},
        },
        "official-source-refresh": {
            "task": "cpa.catalog.refresh_source_feed", "schedule": 60,
            "options": {"queue": PIPELINE_QUEUE},
        },
    },
    timezone="Asia/Shanghai",
)
