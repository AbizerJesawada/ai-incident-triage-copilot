"""Aggregate LLM generation logs into operational summaries.

The `llm_generation_logs` table is the audit trail for every AI call. This
module turns it into per-model, per-surface, and total statistics so
operators can see latency, token spend, provider-fallback rate, and grounding
quality without querying the table by hand.

Percentiles are computed in Python instead of `percentile_cont` because the
test suite must also run on SQLite. Row volumes here are small; the query is
windowed by `hours`.
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import LLMGenerationLog

DEFAULT_WINDOW_HOURS = 168
MAX_WINDOW_HOURS = 24 * 90


def _empty_bucket() -> dict[str, object]:
    return {
        "calls": 0,
        "successful_calls": 0,
        "failed_calls": 0,
        "latencies_ms": [],
        "prompt_tokens": 0,
        "response_tokens": 0,
        "grounded_calls": 0,
    }


def _finalize(
    bucket: dict[str, object],
) -> dict[str, object]:
    latencies = sorted(bucket.pop("latencies_ms"))

    def percentile(values: list[float], fraction: float) -> float | None:
        if not values:
            return None
        index = min(
            len(values) - 1,
            int(round(fraction * (len(values) - 1))),
        )
        return round(values[index], 2)

    calls = bucket["calls"]
    successful = bucket["successful_calls"]

    return {
        "calls": calls,
        "successful_calls": successful,
        "failed_calls": bucket["failed_calls"],
        "average_latency_ms": (
            round(sum(latencies) / len(latencies), 2) if latencies else None
        ),
        "p95_latency_ms": percentile(latencies, 0.95),
        "total_prompt_tokens": bucket["prompt_tokens"],
        "total_response_tokens": bucket["response_tokens"],
        "grounded_calls": bucket["grounded_calls"],
        "success_rate": round(successful / calls, 4) if calls else None,
    }


def summarize_generation_logs(
    db: Session,
    hours: int = DEFAULT_WINDOW_HOURS,
) -> dict[str, object]:
    """Aggregate generation logs over the trailing `hours` window."""

    since = datetime.now(timezone.utc) - timedelta(hours=hours)

    rows = db.execute(
        select(
            LLMGenerationLog.surface,
            LLMGenerationLog.model_name,
            LLMGenerationLog.status,
            LLMGenerationLog.grounding_status,
            LLMGenerationLog.latency_ms,
            LLMGenerationLog.prompt_token_count,
            LLMGenerationLog.response_token_count,
        ).where(LLMGenerationLog.created_at >= since)
    ).all()

    per_model: dict[str, dict[str, object]] = {}
    per_surface: dict[str, dict[str, object]] = {}
    total = _empty_bucket()

    for (
        surface,
        model_name,
        status_value,
        grounding_status,
        latency_ms,
        prompt_tokens,
        response_tokens,
    ) in rows:
        model_bucket = per_model.setdefault(model_name, _empty_bucket())
        surface_key = surface or "unlabeled"
        surface_bucket = per_surface.setdefault(surface_key, _empty_bucket())

        for bucket in (total, model_bucket, surface_bucket):
            bucket["calls"] += 1
            bucket["latencies_ms"].append(latency_ms)

            if prompt_tokens:
                bucket["prompt_tokens"] += prompt_tokens
            if response_tokens:
                bucket["response_tokens"] += response_tokens

            if status_value == "success":
                bucket["successful_calls"] += 1
            elif status_value == "error":
                bucket["failed_calls"] += 1

            if grounding_status == "verified":
                bucket["grounded_calls"] += 1

    primary_model = _primary_model_name()
    fallback_calls = sum(
        bucket["calls"]
        for model_name, bucket in per_model.items()
        if model_name not in {primary_model, "unknown"}
    )

    return {
        "window_hours": hours,
        "totals": _finalize(total),
        "fallback_calls": fallback_calls,
        "fallback_rate": (
            round(fallback_calls / total["calls"], 4) if total["calls"] else None
        ),
        "by_model": {
            model: _finalize(bucket) for model, bucket in sorted(per_model.items())
        },
        "by_surface": {
            surface: _finalize(bucket)
            for surface, bucket in sorted(per_surface.items())
        },
    }


def _primary_model_name() -> str:
    import os

    return (os.getenv("GEMINI_MODEL") or "gemini-3.5-flash").strip()
