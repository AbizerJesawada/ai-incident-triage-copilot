from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import EngineerNotification, Incident
from app.slack_service import (
    is_slack_configured,
    post_engineer_review_alert,
)
from app.task_queue import (
    JOB_DELIVER_NOTIFICATION_SLACK,
    enqueue,
    register_job_handler,
)


def create_review_notification_if_needed(
    db: Session,
    incident: Incident,
) -> EngineerNotification | None:
    """Create the in-app notification row; queue the Slack delivery.

    The row is created synchronously in the caller's transaction so unread
    counts are correct immediately. Slack delivery is deferred to the
    background worker because it is a network call that must not sit inside
    the incident-creation request, and because a Slack outage must never
    block intake. The job retries with backoff until Slack accepts.
    """

    if not incident.human_review_required:
        return None

    existing_notification = db.scalar(
        select(EngineerNotification)
        .where(EngineerNotification.incident_id == incident.id)
        .where(
            EngineerNotification.notification_type
            == "human_review_required"
        )
        .where(EngineerNotification.status == "pending")
    )

    if existing_notification is not None:
        return existing_notification

    notification = EngineerNotification(
        incident_id=incident.id,
        notification_type="human_review_required",
        message=(
            f"Incident '{incident.title}' for "
            f"{incident.service_name} requires engineer review. "
            f"Reason: {incident.triage_reason}"
        ),
    )

    db.add(notification)
    db.flush()

    enqueue(
        db,
        JOB_DELIVER_NOTIFICATION_SLACK,
        {"notification_id": str(notification.id)},
    )

    return notification


def _deliver_notification_slack(
    db: Session,
    payload: dict,
) -> str:
    """Job handler: send the Slack alert and stamp the notification.

    Idempotent: if the notification already carries a Slack message
    timestamp the job succeeds without sending again.
    """

    notification_id = payload.get("notification_id")

    if not notification_id:
        return "skipped"

    notification = db.get(EngineerNotification, UUID(notification_id))

    if notification is None or notification.slack_message_ts:
        return "skipped"

    incident = db.get(Incident, notification.incident_id)

    if incident is None:
        # The incident was merged or removed after enqueue; nothing to send.
        return "skipped"

    if not is_slack_configured():
        # Advisory channel not in use in this deployment.
        return "skipped"

    slack_message = post_engineer_review_alert(incident)

    if slack_message is None:
        # post_engineer_review_alert only returns None when Slack is not
        # configured; re-checked for safety.
        return "skipped"

    notification.slack_channel_id = slack_message["channel_id"]
    notification.slack_message_ts = slack_message["message_ts"]
    return "delivered"


register_job_handler(
    JOB_DELIVER_NOTIFICATION_SLACK,
    _deliver_notification_slack,
)
