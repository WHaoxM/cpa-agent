"""Shared Celery transport defaults, with task registration supplied by the host."""

from typing import Any

from celery import Celery


def create_celery_app(
    *,
    name: str,
    broker: str,
    default_queue: str,
    task_routes: dict[str, dict[str, str]],
    imports: tuple[str, ...],
    beat_schedule: dict[str, dict[str, Any]],
    timezone: str,
) -> Celery:
    app = Celery(name, broker=broker)
    app.conf.update(
        task_default_queue=default_queue,
        task_routes=task_routes,
        imports=imports,
        beat_schedule=beat_schedule,
        task_serializer="json",
        accept_content=["json"],
        result_serializer="json",
        result_backend=None,
        task_ignore_result=True,
        task_track_started=True,
        task_acks_late=True,
        task_acks_on_failure_or_timeout=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        broker_connection_timeout=2,
        broker_connection_retry_on_startup=True,
        broker_transport_options={
            # Keep this above the expected maximum OCR duration or Redis can
            # redeliver a still-running task. No hard Celery time limit is set:
            # killing a late-ack child with reject_on_worker_lost would create a
            # poison-message redelivery loop. The Sidecar has its own HTTP timeout.
            "visibility_timeout": 6 * 60 * 60,
            "socket_connect_timeout": 2,
            "socket_timeout": 5,
        },
        timezone=timezone,
        enable_utc=True,
    )
    return app
