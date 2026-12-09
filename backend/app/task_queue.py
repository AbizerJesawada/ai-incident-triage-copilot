"""Database-backed job queue with an in-process worker thread.

Single-container deployments (including Render's free tier) cannot run a
separate worker service, so the queue lives in PostgreSQL next to everything
else and one daemon thread inside the API process drains it.

Design rules:

- Jobs are enqueued in the same database transaction as the business write
  that needs them, so a committed row always has its follow-up work queued.
- Claiming uses an optimistic ``UPDATE ... WHERE status = 'pending'`` after
  selecting the oldest due candidate. That is portable across PostgreSQL and
  SQLite and safe with more than one worker.
- Only advisory side effects belong here (today: Slack delivery of a review
  alert). Anything that changes incident state or pages a human stays a
  synchronous, authenticated API action.
"""

import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from typing import Callable
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import BackgroundJob

logger = logging.getLogger("app.task_queue")

JOB_DELIVER_NOTIFICATION_SLACK = BackgroundJob.JOB_DELIVER_NOTIFICATION_SLACK

MAX_ATTEMPTS_DEFAULT = 5
BASE_BACKOFF_SECONDS = 5.0
MAX_BACKOFF_SECONDS = 300.0
CLAIM_BATCH_LIMIT = 20

_HANDLERS: dict[str, Callable[[Session, dict], str]] = {}
_HANDLERS_LOCK = threading.Lock()

_WORKER_STATE: dict[str, object] = {
    "thread": None,
    "running": False,
    "started_at": None,
    "last_drain_at": None,
    "last_error": None,
    "processed_total": 0,
    "failed_total": 0,
}


def register_job_handler(
    job_type: str,
    handler: Callable[[Session, dict], str],
) -> None:
    """Register the function that executes a job type.

    The handler receives the session and the job payload and returns a short
    outcome string ("done", "skipped"). Raising marks the job for retry.
    """

    with _HANDLERS_LOCK:
        _HANDLERS[job_type] = handler


def _now() -> datetime:
    return datetime.now(timezone.utc)


def enqueue(
    db: Session,
    job_type: str,
    payload: dict,
    max_attempts: int = MAX_ATTEMPTS_DEFAULT,
    run_after: datetime | None = None,
) -> BackgroundJob:
    """Queue a job inside the caller's transaction (caller commits)."""

    job = BackgroundJob(
        job_type=job_type,
        payload=payload,
        status="pending",
        max_attempts=max_attempts,
        run_after=run_after or _now(),
    )
    db.add(job)
    db.flush()
    return job


def _backoff_seconds(attempts: int) -> float:
    seconds = BASE_BACKOFF_SECONDS * (attempts**2)
    return min(seconds, MAX_BACKOFF_SECONDS)


def claim_next_job(db: Session) -> BackgroundJob | None:
    """Claim the oldest due pending job, or return None when idle.

    The UPDATE is guarded by ``status = 'pending'`` so two workers can never
    both run the same job; the loser's UPDATE matches zero rows.
    """

    candidate_id = db.scalar(
        select(BackgroundJob.id)
        .where(BackgroundJob.status == "pending")
        .where(BackgroundJob.run_after <= _now())
        .order_by(BackgroundJob.created_at)
        .limit(1)
    )

    if candidate_id is None:
        return None

    result = db.execute(
        update(BackgroundJob)
        .where(BackgroundJob.id == candidate_id)
        .where(BackgroundJob.status == "pending")
        .values(
            status="running",
            attempts=BackgroundJob.attempts + 1,
            updated_at=_now(),
        )
    )
    db.commit()

    if result.rowcount == 0:
        return None

    return db.get(BackgroundJob, candidate_id)


def finish_job(job: BackgroundJob, outcome: str) -> None:
    job.status = "succeeded"
    job.last_error = None
    job.updated_at = _now()
    logger.info(
        "background job %s (%s) finished: %s",
        job.id,
        job.job_type,
        outcome,
    )


def fail_job(db: Session, job: BackgroundJob, error: Exception) -> None:
    """Retry with squared backoff, or dead-letter when attempts run out."""

    if job.attempts >= job.max_attempts:
        job.status = "failed"
        job.last_error = str(error)[:2000]
        job.updated_at = _now()
        logger.error(
            "background job %s (%s) dead-lettered after %s attempts: %s",
            job.id,
            job.job_type,
            job.attempts,
            error,
        )
    else:
        job.status = "pending"
        job.last_error = str(error)[:2000]
        job.run_after = _now() + timedelta(
            seconds=_backoff_seconds(job.attempts)
        )
        job.updated_at = _now()
        logger.warning(
            "background job %s (%s) attempt %s failed, retrying: %s",
            job.id,
            job.job_type,
            job.attempts,
            error,
        )
    db.commit()


def process_next_job(db: Session) -> str | None:
    """Claim and run one due job. Returns "done", "retry", "dead", or None."""

    job = claim_next_job(db)

    if job is None:
        return None

    handler = _HANDLERS.get(job.job_type)

    if handler is None:
        # Retry cannot help until code ships a handler; dead-letter now.
        job.status = "failed"
        job.last_error = f"no handler registered for {job.job_type}"
        job.updated_at = _now()
        db.commit()
        _WORKER_STATE["failed_total"] += 1
        return "dead"

    try:
        outcome = handler(db, dict(job.payload))
        finish_job(job, outcome or "done")
        db.commit()
        _WORKER_STATE["processed_total"] += 1
        return "done"
    except Exception as error:  # noqa: BLE001 - job errors must retry, not crash
        db.rollback()
        job = db.get(BackgroundJob, job.id)

        if job is not None:
            fail_job(db, job, error)

        _WORKER_STATE["failed_total"] += 1
        return "retry" if (job is not None and job.status == "pending") else "dead"


def drain_pending_jobs(max_jobs: int = CLAIM_BATCH_LIMIT) -> int:
    """Process due jobs until the queue is empty or the batch is exhausted."""

    processed = 0

    with SessionLocal() as db:
        while processed < max_jobs:
            result = process_next_job(db)

            if result is None:
                break

            processed += 1

    _WORKER_STATE["last_drain_at"] = _now()
    return processed


def reclaim_stale_jobs(
    db: Session,
    older_than: timedelta = timedelta(minutes=5),
) -> int:
    """Put jobs back to pending if a worker died mid-run."""

    cutoff = _now() - older_than
    result = db.execute(
        update(BackgroundJob)
        .where(BackgroundJob.status == "running")
        .where(BackgroundJob.updated_at < cutoff)
        .values(status="pending", updated_at=_now())
    )
    db.commit()
    return result.rowcount


def queue_health() -> dict[str, object]:
    """Counters for the readiness endpoint and ops dashboards."""

    with SessionLocal() as db:
        rows = db.execute(
            select(BackgroundJob.status, func.count())
            .group_by(BackgroundJob.status)
        ).all()

    counts = {status: count for status, count in rows}
    thread = _WORKER_STATE.get("thread")

    return {
        "enabled": worker_enabled(),
        "worker_running": bool(_WORKER_STATE.get("running")),
        "pending": counts.get("pending", 0),
        "jobs_running": counts.get("running", 0),
        "succeeded": counts.get("succeeded", 0),
        "failed": counts.get("failed", 0),
        "processed_total": _WORKER_STATE["processed_total"],
        "failed_total": _WORKER_STATE["failed_total"],
        "last_drain_at": _WORKER_STATE["last_drain_at"].isoformat()
        if isinstance(_WORKER_STATE.get("last_drain_at"), datetime)
        else None,
        "last_error": _WORKER_STATE.get("last_error"),
        "thread_alive": bool(
            isinstance(thread, threading.Thread) and thread.is_alive()
        ),
    }


def worker_enabled() -> bool:
    return os.getenv(
        "BACKGROUND_WORKER_ENABLED",
        "true",
    ).strip().lower() not in {"0", "false", "no"}


def worker_poll_seconds() -> float:
    raw = os.getenv("BACKGROUND_WORKER_POLL_SECONDS", "2.0").strip()

    try:
        seconds = float(raw)
    except ValueError:
        return 2.0

    return min(max(seconds, 0.2), 60.0)


class BackgroundWorker(threading.Thread):
    """Daemon thread that drains the queue on a fixed interval."""

    def __init__(self) -> None:
        super().__init__(daemon=True, name="background-worker")
        self._stop_event = threading.Event()

    def run(self) -> None:
        _WORKER_STATE["running"] = True
        _WORKER_STATE["started_at"] = _now()
        poll = worker_poll_seconds()

        while not self._stop_event.wait(poll):
            try:
                with SessionLocal() as db:
                    reclaim_stale_jobs(db)
                drain_pending_jobs()
                _WORKER_STATE["last_error"] = None
            except Exception as error:  # noqa: BLE001 - keep the worker alive
                _WORKER_STATE["last_error"] = str(error)[:500]
                logger.exception("background worker drain failed")

        _WORKER_STATE["running"] = False

    def stop(self) -> None:
        self._stop_event.set()


def start_background_worker() -> BackgroundWorker | None:
    """Start the worker thread once; safe to call on every startup."""

    if not worker_enabled():
        logger.info("background worker disabled by configuration")
        return None

    if isinstance(_WORKER_STATE.get("thread"), threading.Thread):
        if _WORKER_STATE["thread"].is_alive():
            return _WORKER_STATE["thread"]

    worker = BackgroundWorker()
    worker.start()
    _WORKER_STATE["thread"] = worker
    logger.info("background worker started (poll=%ss)", worker_poll_seconds())
    return worker


def stop_background_worker() -> None:
    thread = _WORKER_STATE.get("thread")

    if isinstance(thread, BackgroundWorker):
        thread.stop()
        _WORKER_STATE["thread"] = None
