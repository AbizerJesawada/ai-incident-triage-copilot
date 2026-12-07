"""Retry and fallback behaviour for Gemini generation."""

from types import SimpleNamespace

import pytest
from google.genai import errors as genai_errors

from app import llm_service


class FakeModels:
    def __init__(self, statuses: dict[str, list[int | None]]) -> None:
        self.statuses = {key: list(value) for key, value in statuses.items()}
        self.calls: list[str] = []

    def generate_content(self, model: str, contents: str, config=None):
        self.calls.append(model)

        queue = self.statuses.setdefault(model, [])
        status = queue.pop(0) if queue else None

        if status is not None:
            raise genai_errors.APIError(
                status,
                {"error": {"code": status, "message": "provider error"}},
            )

        return SimpleNamespace(text="ok", model=model)


class FakeClient:
    def __init__(self, statuses: dict[str, list[int | None]]) -> None:
        self.models = FakeModels(statuses)


@pytest.fixture(autouse=True)
def fake_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_service.time, "sleep", lambda _seconds: None)
    monkeypatch.setenv("GEMINI_MODEL", "primary-model")
    monkeypatch.setenv("GEMINI_FALLBACK_MODEL", "fallback-model")


def test_generate_content_retries_transient_error() -> None:
    client = FakeClient({"primary-model": [503, None]})

    response, model = llm_service._generate_content(
        client=client,
        prompt="hello",
    )

    assert response.text == "ok"
    assert model == "primary-model"
    assert client.models.calls == ["primary-model", "primary-model"]


def test_generate_content_falls_back_to_secondary_model() -> None:
    client = FakeClient(
        {
            "primary-model": [503, 504],
            "fallback-model": [None],
        }
    )

    response, model = llm_service._generate_content(
        client=client,
        prompt="hello",
    )

    assert response.text == "ok"
    assert model == "fallback-model"
    assert client.models.calls[-1] == "fallback-model"


def test_generate_content_gives_up_after_both_models() -> None:
    client = FakeClient(
        {
            "primary-model": [503, 503],
            "fallback-model": [503, 503],
        }
    )

    with pytest.raises(genai_errors.APIError) as error:
        llm_service._generate_content(client=client, prompt="hello")

    assert error.value.code == 503
    assert client.models.calls == [
        "primary-model",
        "primary-model",
        "fallback-model",
        "fallback-model",
    ]


def test_generate_content_does_not_retry_client_error() -> None:
    client = FakeClient({"primary-model": [400]})

    with pytest.raises(genai_errors.APIError):
        llm_service._generate_content(client=client, prompt="hello")

    assert client.models.calls == ["primary-model"]
