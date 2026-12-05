from fastapi.testclient import TestClient

from app.main import app
from app.rate_limit import (
    SlidingWindowLimiter,
    reset_rate_limits,
)


def test_sliding_window_blocks_after_limit() -> None:
    limiter = SlidingWindowLimiter(
        scope="unit-test",
        window_seconds=60,
    )

    try:
        assert limiter.allow("client", 2) == (True, 0)
        assert limiter.allow("client", 2) == (True, 0)

        allowed, retry_after = limiter.allow("client", 2)

        assert allowed is False
        assert retry_after >= 1
    finally:
        reset_rate_limits()


def test_login_returns_429_after_too_many_attempts(monkeypatch) -> None:
    reset_rate_limits()
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("RATE_LIMIT_AUTH_PER_MINUTE", "2")
    client = TestClient(app)

    try:
        first = client.post(
            "/auth/login",
            json={
                "email": "nobody@example.com",
                "password": "wrong-password",
            },
        )
        second = client.post(
            "/auth/login",
            json={
                "email": "nobody@example.com",
                "password": "wrong-password",
            },
        )
        third = client.post(
            "/auth/login",
            json={
                "email": "nobody@example.com",
                "password": "wrong-password",
            },
        )

        assert first.status_code == 401
        assert second.status_code == 401
        assert third.status_code == 429
        assert int(third.headers["Retry-After"]) >= 1
    finally:
        reset_rate_limits()
