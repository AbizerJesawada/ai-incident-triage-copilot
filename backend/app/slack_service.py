import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.models import Incident


SLACK_POST_MESSAGE_URL = (
    "https://slack.com/api/chat.postMessage"
)


class SlackDeliveryError(RuntimeError):
    """Slack was configured but the delivery attempt failed."""


def is_slack_configured() -> bool:
    return bool(
        os.getenv("SLACK_BOT_TOKEN", "").strip()
        and os.getenv("SLACK_CHANNEL_ID", "").strip()
    )


def post_engineer_review_alert(
    incident: Incident,
) -> dict[str, str] | None:
    """Deliver the review alert. Raises on transport or API failure.

    Returns None when Slack is not configured, so callers can distinguish
    "nothing to do" from "tried and failed".
    """

    bot_token = os.getenv("SLACK_BOT_TOKEN")
    channel_id = os.getenv("SLACK_CHANNEL_ID")

    if not bot_token or not channel_id:
        return None

    message = (
        ":rotating_light: *Engineer review required*\n"
        f"*Incident:* {incident.title}\n"
        f"*Service:* {incident.service_name}\n"
        f"*Incident ID:* {incident.id}\n"
        f"*Reason:* {incident.triage_reason}\n\n"
        "React with :eyes: after you have reviewed this alert."
    )

    request = Request(
        SLACK_POST_MESSAGE_URL,
        data=json.dumps(
            {
                "channel": channel_id,
                "text": message,
            }
        ).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {bot_token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    with urlopen(request, timeout=5) as response:
        payload = json.loads(
            response.read().decode("utf-8")
        )

    if (
        not isinstance(payload, dict)
        or not payload.get("ok")
        or not payload.get("channel")
        or not payload.get("ts")
    ):
        raise SlackDeliveryError(
            f"Slack rejected the review alert: {payload!r}"
        )

    return {
        "channel_id": str(payload["channel"]),
        "message_ts": str(payload["ts"]),
    }


def send_engineer_review_alert(
    incident: Incident,
) -> dict[str, str] | None:
    """Advisory wrapper: Slack failures must never block incident intake.

    Used by code paths that treat Slack as best-effort inline. The queued
    delivery path uses :func:`post_engineer_review_alert` so failures retry.
    """

    try:
        return post_engineer_review_alert(incident)
    except (
        SlackDeliveryError,
        HTTPError,
        URLError,
        TimeoutError,
        OSError,
        ValueError,
    ):
        return None
