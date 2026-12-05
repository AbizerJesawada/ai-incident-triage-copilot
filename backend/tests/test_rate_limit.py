from fastapi.testclient import TestClient

from app.main import app
from app.rate_limit import (
    InMemoryStore,
    RedisStore,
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


def test_in_memory_store_prunes_expired_buckets() -> None:
    store = InMemoryStore()
    assert store.allow("client", 2, 60) == (True, 0)

    assert store.bucket_count == 1

    removed = store.prune(now=10**9)

    assert removed == 1
    assert store.bucket_count == 0


def test_redis_store_falls_back_to_memory_when_unreachable() -> None:
    store = RedisStore(
        url="redis://127.0.0.1:6399/0",
        prefix="incident-copilot:test",
    )

    allowed, retry_after = store.allow("client", 2, 60)

    assert allowed is True
    assert retry_after == 0
    assert store.bucket_count == 1
