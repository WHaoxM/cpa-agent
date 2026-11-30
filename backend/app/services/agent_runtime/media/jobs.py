"""Celery configuration and durable transport for backend background jobs.

Media business records in :mod:`file_store` remain authoritative. Celery only
provides delivery/redelivery through Redis. Agent runs use a separate queue and
MySQL outbox/claim state; the optional Celery result backend is not used.

Celery's late acknowledgement can redeliver a job after a worker loss, so the
worker entries deliberately call idempotent ``AgentFileService`` methods and
use a deterministic task id supplied by the persisted business record.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional

from ....utils.logger import get_logger
from ...job_runtime import AGENT_QUEUE, MEDIA_QUEUE, PIPELINE_QUEUE, celery_app

logger = get_logger("cpa-agent.agent_runtime.media.jobs")

_SAFE_ID = re.compile(r"[^A-Za-z0-9_.-]+")


def build_media_job_id(kind: str, file_id: str, attempt: int) -> str:
    """Return a stable, broker-safe id that is also persisted with the file."""
    clean_kind = _SAFE_ID.sub("-", str(kind or "media"))
    clean_file = _SAFE_ID.sub("-", str(file_id or "missing"))
    return f"cpa-media-{clean_kind}-{clean_file}-{max(1, int(attempt))}"


def execute_media_job(kind: str, file_id: str) -> Optional[Dict[str, Any]]:
    """Worker body kept separate from Celery so recovery is unit-testable."""
    from .file_store import get_agent_file_service

    service = get_agent_file_service()
    if kind == "ingest":
        return service.complete_ingest(str(file_id))
    if kind == "upgrade":
        return service.complete_upgrade(str(file_id))
    raise ValueError(f"unsupported media job kind: {kind}")


@celery_app.task(
    bind=True,
    name="cpa.media.execute",
    acks_late=True,
    reject_on_worker_lost=True,
    ignore_result=True,
)
def media_task(self, kind: str, file_id: str) -> Optional[Dict[str, Any]]:
    logger.info(
        "media worker start task_id=%s kind=%s file_id=%s redelivered=%s",
        self.request.id,
        kind,
        file_id,
        bool((self.request.delivery_info or {}).get("redelivered")),
    )
    result = execute_media_job(kind, file_id)
    logger.info(
        "media worker done task_id=%s kind=%s file_id=%s status=%s",
        self.request.id,
        kind,
        file_id,
        (result or {}).get("status"),
    )
    return result


def enqueue_media_job(kind: str, file_id: str, *, task_id: str) -> str:
    """Publish without silently falling back to an in-process thread."""
    media_task.apply_async(
        args=[str(kind), str(file_id)],
        task_id=task_id,
        queue=MEDIA_QUEUE,
        retry=False,
    )
    return task_id


__all__ = [
    "MEDIA_QUEUE",
    "build_media_job_id",
    "celery_app",
    "enqueue_media_job",
    "execute_media_job",
    "media_task",
]
