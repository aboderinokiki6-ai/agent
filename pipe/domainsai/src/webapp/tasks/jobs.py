from __future__ import annotations

from datetime import timedelta

from flask import current_app
from redis import Redis
from rq import Queue


def _queue() -> Queue:
    redis_conn = Redis.from_url(current_app.config["REDIS_URL"])
    return Queue(current_app.config["RQ_QUEUE"], connection=redis_conn)


def enqueue_order_processing(order_id: str, trigger: str = "payment", delay_seconds: int | None = None):
    queue = _queue()
    kwargs = {"job_timeout": 1800, "result_ttl": 3600}
    if delay_seconds and delay_seconds > 0:
        return queue.enqueue_in(
            timedelta(seconds=delay_seconds),
            process_order_job,
            order_id,
            trigger,
            **kwargs,
        )
    return queue.enqueue(process_order_job, order_id, trigger, **kwargs)


def enqueue_dns_recheck(order_id: str, delay_seconds: int | None = None):
    queue = _queue()
    kwargs = {"job_timeout": 1800, "result_ttl": 3600}
    if delay_seconds and delay_seconds > 0:
        return queue.enqueue_in(
            timedelta(seconds=delay_seconds),
            recheck_dns_job,
            order_id,
            **kwargs,
        )
    return queue.enqueue(recheck_dns_job, order_id, **kwargs)


def process_order_job(order_id: str, trigger: str = "payment") -> None:
    from .. import create_app
    from ..services.workflow_service import process_order_workflow

    app = create_app()
    with app.app_context():
        process_order_workflow(order_id=order_id, trigger=trigger)


def recheck_dns_job(order_id: str) -> None:
    from .. import create_app
    from ..services.workflow_service import process_order_workflow

    app = create_app()
    with app.app_context():
        process_order_workflow(order_id=order_id, trigger="dns_recheck")
