from types import SimpleNamespace

import app.slack_service as slack_service


class FakeResponse:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self) -> bytes:
        return self.body


def make_incident() -> SimpleNamespace:
    return SimpleNamespace(
        id="incident-id",
        title="Payment outage",
        service_name="payment-api",
        triage_reason="Engineer review required.",
    )


def test_non_json_slack_response_is_treated_as_failure(
    monkeypatch,
) -> None:
    monkeypatch.setenv("SLACK_BOT_TOKEN", "test-token")
    monkeypatch.setenv("SLACK_CHANNEL_ID", "test-channel")
    monkeypatch.setattr(
        slack_service,
        "urlopen",
        lambda *args, **kwargs: FakeResponse(b"<html>proxy error</html>"),
    )

    assert (
        slack_service.send_engineer_review_alert(make_incident())
        is None
    )


def test_non_object_slack_response_is_treated_as_failure(
    monkeypatch,
) -> None:
    monkeypatch.setenv("SLACK_BOT_TOKEN", "test-token")
    monkeypatch.setenv("SLACK_CHANNEL_ID", "test-channel")
    monkeypatch.setattr(
        slack_service,
        "urlopen",
        lambda *args, **kwargs: FakeResponse(b"[]"),
    )

    assert (
        slack_service.send_engineer_review_alert(make_incident())
        is None
    )


def test_slack_timeout_is_treated_as_failure(monkeypatch) -> None:
    monkeypatch.setenv("SLACK_BOT_TOKEN", "test-token")
    monkeypatch.setenv("SLACK_CHANNEL_ID", "test-channel")

    def raise_timeout(*args, **kwargs):
        raise TimeoutError("Slack timed out.")

    monkeypatch.setattr(slack_service, "urlopen", raise_timeout)

    assert (
        slack_service.send_engineer_review_alert(make_incident())
        is None
    )
