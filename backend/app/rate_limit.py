"""Sliding-window rate limiting with an optional shared Redis store.

The default in-process store is enough for a single backend process and keeps
local development dependency-free. Setting ``RATE_LIMIT_REDIS_URL`` switches
to a shared Redis sorted set so several replicas enforce the same budget. If
Redis is unreachable the limiter degrades to the in-process store rather than
failing requests.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections import defaultdict, deque
from typing import Protocol
from uuid import uuid4

from fastapi import HTTPException, Request, status

logger = logging.getLogger(__name__)

_DISABLED_VALUES = {"0", "false", "no", "off"}
_PRUNE_INTERVAL_SECONDS = 300
_MAX_TRACKED_KEYS = 10000

_LOCK = threading.Lock()


def rate_limiting_enabled() -> bool:
    raw = os.getenv("RATE_LIMIT_ENABLED", "true")
    return raw.strip().lower() not in _DISABLED_VALUES


def _configured_limit(env_name: str, default_limit: int) -> int:
    raw = os.getenv(env_name)

    if raw is None:
        return default_limit

    try:
        value = int(raw)
    except ValueError:
        return default_limit

    return max(1, value)


class InMemoryStore:
    """Allow at most ``limit`` events per key in a rolling window."""

    def __init__(self) -> None:
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._last_prune = time.monotonic()

    def allow(
        self,
        key: str,
        limit: int,
        window_seconds: int,
    ) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - window_seconds
        self._maybe_prune(now)

        with _LOCK:
            bucket = self._events[key]

            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= limit:
                retry_after = max(
                    1,
                    int(bucket[0] + window_seconds - now) + 1,
                )
                return False, retry_after

            bucket.append(now)
            return True, 0

    def _maybe_prune(self, now: float) -> None:
        if (
            now - self._last_prune < _PRUNE_INTERVAL_SECONDS
            and len(self._events) < _MAX_TRACKED_KEYS
        ):
            return

        self.prune(now)

    def prune(self, now: float | None = None) -> int:
        """Drop empty or fully expired buckets and return the removed count."""

        current_time = now or time.monotonic()

        with _LOCK:
            self._last_prune = current_time
            stale_keys = [
                key
                for key, bucket in self._events.items()
                if not bucket
                or bucket[-1] <= current_time - 3600
            ]

            for key in stale_keys:
                del self._events[key]

            return len(stale_keys)

    @property
    def bucket_count(self) -> int:
        with _LOCK:
            return len(self._events)

    def clear(self) -> None:
        with _LOCK:
            self._events.clear()


class RedisStore:
    """Redis-backed sliding window using an atomic Lua script."""

    _SCRIPT = """
    local key = KEYS[1]
    local now = tonumber(ARGV[1])
    local window = tonumber(ARGV[2])
    local limit = tonumber(ARGV[3])
    local member = ARGV[4]
    redis.call('ZREMRANGEBYSCORE', key, '-inf', now - window)
    local count = redis.call('ZCARD', key)
    if count >= limit then
        local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
        local retry_after = 1
        if oldest[2] then
            retry_after = math.max(
                1,
                math.ceil(tonumber(oldest[2]) + window - now)
            )
        end
        return {0, retry_after}
    end
    redis.call('ZADD', key, now, member)
    redis.call('EXPIRE', key, math.ceil(window) + 1)
    return {1, 0}
    """

    def __init__(self, url: str, prefix: str) -> None:
        self.url = url
        self.prefix = prefix
        self._client = None
        self._fallback = InMemoryStore()

    def _get_client(self):
        if self._client is None:
            # Imported lazily so the default deployment does not need the
            # redis package installed.
            import redis

            self._client = redis.Redis.from_url(
                self.url,
                socket_timeout=1,
                socket_connect_timeout=1,
                decode_responses=True,
            )

        return self._client

    def allow(
        self,
        key: str,
        limit: int,
        window_seconds: int,
    ) -> tuple[bool, int]:
        try:
            client = self._get_client()
            result = client.eval(
                self._SCRIPT,
                1,
                f"{self.prefix}:{key}",
                time.time(),
                window_seconds,
                limit,
                f"{time.time()}-{uuid4().hex}",
            )
            return bool(result[0]), int(result[1])
        except Exception as error:  # noqa: BLE001 - degrade, do not fail
            logger.warning(
                "Redis rate limiter unavailable, using in-process store: %s",
                error,
            )
            return self._fallback.allow(key, limit, window_seconds)

    def prune(self, now: float | None = None) -> int:
        return self._fallback.prune(now)

    @property
    def bucket_count(self) -> int:
        return self._fallback.bucket_count

    def clear(self) -> None:
        self._fallback.clear()

        if self._client is None:
            return

        try:
            for key in self._client.scan_iter(
                match=f"{self.prefix}:*",
                count=500,
            ):
                self._client.delete(key)
        except Exception as error:  # noqa: BLE001
            logger.warning("Could not clear Redis rate limits: %s", error)

    def health(self) -> bool:
        try:
            return bool(self._get_client().ping())
        except Exception:  # noqa: BLE001
            return False


class LimiterStore(Protocol):
    def allow(
        self,
        key: str,
        limit: int,
        window_seconds: int,
    ) -> tuple[bool, int]: ...

    def clear(self) -> None: ...


_STORE_CACHE: tuple[str, LimiterStore] | None = None


def get_store() -> LimiterStore:
    global _STORE_CACHE

    redis_url = os.getenv("RATE_LIMIT_REDIS_URL", "").strip()
    cache_key = redis_url or "memory"

    if _STORE_CACHE is not None and _STORE_CACHE[0] == cache_key:
        return _STORE_CACHE[1]

    if redis_url:
        store: LimiterStore = RedisStore(
            url=redis_url,
            prefix=os.getenv(
                "RATE_LIMIT_REDIS_PREFIX",
                "incident-copilot:ratelimit",
            ),
        )
    else:
        store = InMemoryStore()

    _STORE_CACHE = (cache_key, store)
    return store


class SlidingWindowLimiter:
    """Allow at most ``limit`` events per key in a rolling window."""

    def __init__(self, scope: str, window_seconds: int = 60) -> None:
        self.scope = scope
        self.window_seconds = window_seconds

    def allow(
        self,
        key: str,
        limit: int,
    ) -> tuple[bool, int]:
        return get_store().allow(
            key=f"{self.scope}:{key}",
            limit=limit,
            window_seconds=self.window_seconds,
        )


def _client_key(request: Request) -> str:
    # Only trust proxy headers when explicitly enabled; otherwise a client
    # could spoof X-Forwarded-For to evade the limiter.
    if os.getenv("TRUST_PROXY_HEADERS", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }:
        forwarded_for = request.headers.get("x-forwarded-for", "")

        if forwarded_for:
            return forwarded_for.split(",")[0].strip()

    if request.client and request.client.host:
        return request.client.host

    return "unknown"


def rate_limit(
    scope: str,
    env_name: str,
    default_limit: int,
    window_seconds: int = 60,
):
    """Build a FastAPI dependency for one rate-limited scope."""

    limiter = SlidingWindowLimiter(
        scope=scope,
        window_seconds=window_seconds,
    )

    def dependency(request: Request) -> None:
        if not rate_limiting_enabled():
            return

        limit = _configured_limit(env_name, default_limit)
        allowed, retry_after = limiter.allow(
            key=_client_key(request),
            limit=limit,
        )

        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=(
                    "Too many requests. Please wait a moment and "
                    "try again."
                ),
                headers={"Retry-After": str(retry_after)},
            )

    return dependency


def reset_rate_limits() -> None:
    """Clear all buckets and the cached store. Intended for tests."""

    global _STORE_CACHE

    if _STORE_CACHE is not None:
        _STORE_CACHE[1].clear()

    _STORE_CACHE = None


def rate_limit_health() -> dict[str, object]:
    """Describe the active limiter for the readiness endpoint."""

    store = get_store()
    redis_url = os.getenv("RATE_LIMIT_REDIS_URL", "").strip()
    backend = "redis" if redis_url else "memory"

    return {
        "backend": backend,
        "healthy": (
            store.health()  # type: ignore[attr-defined]
            if backend == "redis"
            else True
        ),
        "enabled": rate_limiting_enabled(),
    }
