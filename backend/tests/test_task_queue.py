"""Tests for the database-backed job queue and the Slack delivery job."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient

from app import task_queue
from app.database import SessionLocal
from app.main import app
from app.models import BackgroundJob, EngineerNotification, Incident
from app.notification_service import create_review_notification_if_needed
from app.slack_service import SlackDeliveryError


def _clear_jobs() -> None:
    with SessionLocal() as db:
        for job in db.query(BackgroundJob).all():
            db.delete(job)
        db.commit()


def _delete_fixture_rows(incident_id, notification_id) -> None:
    """Remove the incident and notification a test created.

    Tests run against the local development database as well as CI's fresh
    database; without this, every run leaks fixture rows into the dev data.
    """

    with SessionLocal() as db:
        db.query(EngineerNotification).filter_by(id=notification_id).delete()
        db.query(Incident).filter_by(id=incident_id).delete()
        db.commit()


def _register_temp_handler(job_type: str, calls: list, behavior) -> None:
    task_queue.register_job_handler(
        job_type,
        lambda db, payload: behavior(calls, db, payload),
    )


def test_enqueue_and_process_success() -> None:
    _clear_jobs()
    calls: list[dict] = []

    _register_temp_handler(
        "test_success",
        calls,
        lambda calls, db, payload: calls.append(payload) or "done",
    )

    with SessionLocal() as db:
        job = task_queue.enqueue(db, "test_success", {"n": 1})
        db.commit()
        job_id = job.id

        assert task_queue.process_next_job(db) == "done"

        finished = db.get(BackgroundJob, job_id)
        assert finished.status == "succeeded"
        assert finished.attempts == 1
        assert calls == [{"n": 1}]

    _clear_jobs()


def test_failed_job_retries_with_backoff_then_succeeds() -> None:
    _clear_jobs()
    calls: list[int] = []
    state = {"fail": True}

    def behavior(calls, db, payload):
        calls.append(1)
        if state["fail"]:
            state["fail"] = False
            raise RuntimeError("transient")
        return "done"

    _register_temp_handler("test_retry", calls, behavior)

    with SessionLocal() as db:
        task_queue.enqueue(db, "test_retry", {}, max_attempts=3)
        db.commit()

        assert task_queue.process_next_job(db) == "retry"
        pending = db.query(BackgroundJob).one()
        assert pending.status == "pending"
        assert pending.attempts == 1
        assert "transient" in pending.last_error
        assert pending.run_after > datetime.now(timezone.utc)

        # Force it due and run again; this time the handler succeeds.
        pending.run_after = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()

        assert task_queue.process_next_job(db) == "done"
        finished = db.query(BackgroundJob).one()
        assert finished.status == "succeeded"
        assert finished.attempts == 2
        assert len(calls) == 2

    _clear_jobs()


def test_job_dead_letters_after_max_attempts() -> None:
    _clear_jobs()
    calls: list[int] = []

    def behavior(calls, db, payload):
        calls.append(1)
        raise RuntimeError("always broken")

    _register_temp_handler("test_dead", calls, behavior)

    with SessionLocal() as db:
        task_queue.enqueue(db, "test_dead", {}, max_attempts=2)
        db.commit()

        for attempt in range(2):
            job = db.query(BackgroundJob).one()
            job.run_after = datetime.now(timezone.utc) - timedelta(seconds=1)
            db.commit()
            expected = "retry" if attempt == 0 else "dead"
            assert task_queue.process_next_job(db) == expected

        dead = db.query(BackgroundJob).one()
        assert dead.status == "failed"
        assert dead.attempts == 2
        assert len(calls) == 2

    _clear_jobs()


def test_unknown_job_type_dead_letters() -> None:
    _clear_jobs()

    with SessionLocal() as db:
        task_queue.enqueue(db, "no_such_handler", {})
        db.commit()

        assert task_queue.process_next_job(db) == "dead"
        dead = db.query(BackgroundJob).one()
        assert dead.status == "failed"
        assert "no handler" in dead.last_error

    _clear_jobs()


def test_reclaim_stale_running_jobs() -> None:
    _clear_jobs()

    with SessionLocal() as db:
        task_queue.enqueue(db, "test_reclaim", {})
        db.commit()
        job = db.query(BackgroundJob).one()
        job.status = "running"
        job.updated_at = datetime.now(timezone.utc) - timedelta(minutes=10)
        db.commit()

        assert task_queue.reclaim_stale_jobs(db) == 1
        reclaimed = db.query(BackgroundJob).one()
        assert reclaimed.status == "pending"

        # A fresh running job must not be touched.
        job.status = "running"
        job.updated_at = datetime.now(timezone.utc)
        db.commit()
        assert task_queue.reclaim_stale_jobs(db) == 0

    _clear_jobs()


def test_claim_is_single_owner() -> None:
    _clear_jobs()

    with SessionLocal() as db:
        task_queue.enqueue(db, "test_claim", {})
        db.commit()

        first = task_queue.claim_next_job(db)
        assert first is not None
        assert first.status == "running"

        second = task_queue.claim_next_job(db)
        assert second is None

    _clear_jobs()


def test_notification_row_created_and_slack_job_enqueued() -> None:
    _clear_jobs()
    incident_id = uuid4()

    with SessionLocal() as db:
        incident = Incident(
            id=incident_id,
            title="Queue test incident",
            description="Used to verify queued Slack delivery.",
            service_name="queue-test-service",
            severity="critical",
            status="open",
            human_review_required=True,
            triage_reason="engineer review required",
            source="test",
            sla_status="on_track",
        )
        db.add(incident)
        db.commit()

        notification = create_review_notification_if_needed(
            db=db,
            incident=incident,
        )
        db.commit()

        assert notification is not None
        assert notification.status == "pending"
        assert notification.slack_message_ts is None

        job = db.query(BackgroundJob).filter_by(
            job_type=task_queue.JOB_DELIVER_NOTIFICATION_SLACK
        ).one()
        assert job.payload == {"notification_id": str(notification.id)}
        assert job.status == "pending"

        # A second call for the same incident must not queue a second send.
        again = create_review_notification_if_needed(db=db, incident=incident)
        db.commit()

        assert again.id == notification.id
        assert (
            db.query(BackgroundJob)
            .filter_by(job_type=task_queue.JOB_DELIVER_NOTIFICATION_SLACK)
            .count()
            == 1
        )

        db.delete(notification)
        db.delete(incident)
        db.commit()

    _clear_jobs()


def test_slack_job_delivers_and_is_idempotent(monkeypatch) -> None:
    _clear_jobs()
    sends: list[int] = []

    monkeypatch.setattr(
        "app.notification_service.is_slack_configured",
        lambda: True,
    )

    def fake_post(incident):
        sends.append(1)
        return {"channel_id": "C123", "message_ts": "1700000000.000100"}

    monkeypatch.setattr(
        "app.notification_service.post_engineer_review_alert",
        fake_post,
    )

    incident_id = uuid4()
    notification_id = uuid4()

    with SessionLocal() as db:
        db.add(
            Incident(
                id=incident_id,
                title="Queue test incident",
                description="Direct insert.",
                service_name="queue-test-service",
                severity="critical",
                status="open",
                human_review_required=True,
                triage_reason="test",
            )
        )
        db.flush()

        db.add(
            EngineerNotification(
                id=notification_id,
                incident_id=incident_id,
                notification_type="human_review_required",
                message="test",
                status="pending",
            )
        )
        task_queue.enqueue(
            db,
            task_queue.JOB_DELIVER_NOTIFICATION_SLACK,
            {"notification_id": str(notification_id)},
        )
        db.commit()

        assert task_queue.process_next_job(db) == "done"
        notification = db.get(EngineerNotification, notification_id)
        assert notification.slack_channel_id == "C123"
        assert notification.slack_message_ts == "1700000000.000100"
        assert sends == [1]

        # A duplicate job (restart replay) must not send twice.
        task_queue.enqueue(
            db,
            task_queue.JOB_DELIVER_NOTIFICATION_SLACK,
            {"notification_id": str(notification_id)},
        )
        db.commit()
        assert task_queue.process_next_job(db) == "done"
        assert sends == [1]

    _delete_fixture_rows(incident_id, notification_id)
    _clear_jobs()


def test_slack_job_retries_when_slack_fails(monkeypatch) -> None:
    _clear_jobs()

    monkeypatch.setattr(
        "app.notification_service.is_slack_configured",
        lambda: True,
    )

    def failing_post(incident):
        raise SlackDeliveryError("slack rejected")

    monkeypatch.setattr(
        "app.notification_service.post_engineer_review_alert",
        failing_post,
    )

    incident_id = uuid4()
    notification_id = uuid4()

    with SessionLocal() as db:
        db.add(
            Incident(
                id=incident_id,
                title="Queue test incident",
                description="Direct insert.",
                service_name="queue-test-service",
                severity="critical",
                status="open",
                human_review_required=True,
                triage_reason="test",
            )
        )
        db.flush()

        db.add(
            EngineerNotification(
                id=notification_id,
                incident_id=incident_id,
                notification_type="human_review_required",
                message="test",
                status="pending",
            )
        )
        task_queue.enqueue(
            db,
            task_queue.JOB_DELIVER_NOTIFICATION_SLACK,
            {"notification_id": str(notification_id)},
        )
        db.commit()

        assert task_queue.process_next_job(db) == "retry"
        job = db.query(BackgroundJob).one()
        assert job.status == "pending"
        assert "slack rejected" in job.last_error

    _delete_fixture_rows(incident_id, notification_id)
    _clear_jobs()


def test_slack_job_skips_when_not_configured(monkeypatch) -> None:
    _clear_jobs()
    sends: list[int] = []

    monkeypatch.setattr(
        "app.notification_service.is_slack_configured",
        lambda: False,
    )

    def failing_post(incident):
        sends.append(1)
        raise AssertionError("must not be called when unconfigured")

    monkeypatch.setattr(
        "app.notification_service.post_engineer_review_alert",
        failing_post,
    )

    notification_id = uuid4()
    incident_id = uuid4()

    with SessionLocal() as db:
        db.add(
            Incident(
                id=incident_id,
                title="Queue test incident",
                description="Direct insert.",
                service_name="queue-test-service",
                severity="critical",
                status="open",
                human_review_required=True,
                triage_reason="test",
            )
        )
        db.flush()

        db.add(
            EngineerNotification(
                id=notification_id,
                incident_id=incident_id,
                notification_type="human_review_required",
                message="test",
                status="pending",
            )
        )
        task_queue.enqueue(
            db,
            task_queue.JOB_DELIVER_NOTIFICATION_SLACK,
            {"notification_id": str(notification_id)},
        )
        db.commit()

        assert task_queue.process_next_job(db) == "done"
        assert sends == []

    _delete_fixture_rows(incident_id, notification_id)
    _clear_jobs()


def test_readiness_reports_queue_health() -> None:
    _clear_jobs()

    client = TestClient(app)
    response = client.get("/ready")
    assert response.status_code == 200
    checks = response.json()["checks"]
    assert "background_jobs" in checks
    assert checks["background_jobs"]["enabled"] is False
    assert checks["background_jobs"]["pending"] == 0

    _clear_jobs()
