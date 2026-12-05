"""Process-local sliding-window rate limiting.

The limiter guards a few abuse-prone endpoints without adding a dependency.
It is deliberately in-process: a multi-replica deployment should replace the
store with a shared one (for example Redis). The dependency interface would
stay the same.
"""

import os
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request, status

_LOCK = threading.Lock()
_EVENTS: dict[str, deque[float]] = defaultdict(deque)

_DISABLED_VALUES = {"0", "false", "no", "off"}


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
        now = time.monotonic()
        bucket_key = f"{self.scope}:{key}"
        cutoff = now - self.window_seconds

        with _LOCK:
            bucket = _EVENTS[bucket_key]

            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= limit:
                retry_after = max(
                    1,
                    int(bucket[0] + self.window_seconds - now) + 1,
                )
                return False, retry_after

            bucket.append(now)
            return True, 0


def _client_key(request: Request) -> str:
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
    """Clear all buckets. Intended for tests and local tooling."""

    with _LOCK:
        _EVENTS.clear()
