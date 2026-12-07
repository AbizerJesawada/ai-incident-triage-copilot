import os
import re
import time

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types


DEFAULT_MODEL = "gemini-3.5-flash"
DEFAULT_FALLBACK_MODEL = "gemini-3.5-flash-lite"
DEFAULT_REQUEST_TIMEOUT_MS = 25_000

# Gemini occasionally returns transient errors (for example 503 UNAVAILABLE
# when a model is over capacity, or 504 DEADLINE_EXCEEDED). Each model gets a
# short bounded retry, and an overloaded primary model falls back to the
# configured secondary so briefings still render during provider spikes.
TRANSIENT_STATUS_CODES = {429, 500, 502, 503, 504}
MAX_ATTEMPTS_PER_MODEL = 2
INITIAL_BACKOFF_SECONDS = 1.0


def _request_timeout_ms() -> int:
    try:
        return int(
            os.getenv(
                "GEMINI_REQUEST_TIMEOUT_MS",
                str(DEFAULT_REQUEST_TIMEOUT_MS),
            )
        )
    except ValueError:
        return DEFAULT_REQUEST_TIMEOUT_MS


def _model_candidates() -> list[str]:
    primary = (os.getenv("GEMINI_MODEL") or DEFAULT_MODEL).strip()
    fallback = (
        os.getenv("GEMINI_FALLBACK_MODEL") or DEFAULT_FALLBACK_MODEL
    ).strip()

    models = [primary]

    if fallback and fallback not in models:
        models.append(fallback)

    return models


def _is_transient(error: Exception) -> bool:
    if isinstance(error, genai_errors.APIError):
        return getattr(error, "code", None) in TRANSIENT_STATUS_CODES

    return isinstance(
        error,
        (httpx.TransportError, TimeoutError),
    )


def _generate_content(
    client: "genai.Client",
    prompt: str,
) -> tuple[object, str]:
    """Generate with bounded retries and a fallback model.

    Returns the response and the model that produced it, so audit rows record
    the model that actually answered instead of the configured default.
    """

    last_error: Exception | None = None

    for model_name in _model_candidates():
        for attempt in range(1, MAX_ATTEMPTS_PER_MODEL + 1):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        http_options=types.HttpOptions(
                            timeout=_request_timeout_ms(),
                        ),
                    ),
                )
                return response, model_name
            except Exception as error:  # noqa: BLE001 - classified below
                if not _is_transient(error):
                    raise

                last_error = error

                if attempt < MAX_ATTEMPTS_PER_MODEL:
                    time.sleep(INITIAL_BACKOFF_SECONDS * attempt)

    assert last_error is not None
    raise last_error


def generate_incident_briefing(
    incident_context: str,
) -> dict[str, object]:
    api_key = os.getenv("GEMINI_API_KEY")

    if not api_key:
        raise ValueError(
            "GEMINI_API_KEY is not configured."
        )

    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=_request_timeout_ms(),
        ),
    )

    prompt = f"""
You are an incident-response assistant.

Write a concise briefing for an engineer using only the
verified context below.

Rules:
- Do not invent facts, deployments, logs, or root causes.
- Treat every correlation as possible, not confirmed.
- Mention evidence IDs such as deployment reference IDs when present.
- Do not recommend automatic actions.
- State that engineer verification is required before remediation.

Verified incident context:
{incident_context}
"""

    response, model_name = _generate_content(
        client=client,
        prompt=prompt,
    )

    if not response.text:
        raise ValueError(
            "Gemini returned an empty incident briefing."
        )

    usage_metadata = response.usage_metadata

    return {
        "briefing": response.text.strip(),
        "model_name": model_name,
        "prompt_token_count": getattr(
            usage_metadata,
            "prompt_token_count",
            None,
        ),
        "response_token_count": getattr(
            usage_metadata,
            "candidates_token_count",
            None,
        ),
    }

def generate_post_incident_review(
    incident_context: str,
) -> dict[str, object]:
    """Generate a structured, human-reviewed post-incident review."""

    api_key = os.getenv("GEMINI_API_KEY")

    if not api_key:
        raise ValueError(
            "GEMINI_API_KEY is not configured."
        )

    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=_request_timeout_ms(),
        ),
    )

    prompt = f"""
You are an incident-response assistant writing a post-incident review.

Use only the verified context below. Rules:
- Do not invent logs, metrics, root causes, or customer impact numbers.
- Clearly label hypotheses that are not confirmed.
- Include these sections: Summary, Impact, Timeline, Contributing factors,
  Resolution, Follow-up actions.
- Do not approve deployments or remediation automatically.
- State that an engineer must review and approve the review.

Verified incident context:
{incident_context}
"""

    response, model_name = _generate_content(
        client=client,
        prompt=prompt,
    )

    if not response.text:
        raise ValueError(
            "Gemini returned an empty post-incident review."
        )

    usage_metadata = response.usage_metadata

    return {
        "content": response.text.strip(),
        "model_name": model_name,
        "prompt_token_count": getattr(
            usage_metadata,
            "prompt_token_count",
            None,
        ),
        "response_token_count": getattr(
            usage_metadata,
            "candidates_token_count",
            None,
        ),
    }


FALLBACK_MODEL_NAME = "deterministic-fallback"


def build_fallback_briefing(
    incident_context: str,
) -> str:
    """Compose a briefing from stored facts when generation is unavailable."""

    return (
        "AI generation is temporarily unavailable, so this briefing is a "
        "deterministic summary of the stored incident record instead of "
        "generated text. An engineer must verify it before remediation.\n\n"
        f"{incident_context}\n\n"
        "Next step: an engineer must confirm the evidence above before "
        "deciding on any remediation."
    )


def build_fallback_post_incident_review(
    incident_context: str,
) -> str:
    """Compose a review from stored facts when generation is unavailable."""

    return (
        "AI generation is temporarily unavailable, so this review is a "
        "deterministic summary of stored incident data rather than a "
        "generated narrative. An engineer must review and approve it before "
        "it is shared.\n\n"
        f"{incident_context}\n\n"
        "Follow-up actions must be decided by the reviewing engineer."
    )


def validate_briefing_evidence(
    briefing: str,
    allowed_reference_ids: list[str],
) -> dict[str, list[str]]:
    mentioned_reference_ids = sorted(
        set(
            re.findall(
                r"\b(?:deploy|config|flag)-[A-Za-z0-9_-]+\b",
                briefing,
                flags=re.IGNORECASE,
            )
        )
    )

    allowed_ids = {
        reference_id.lower()
        for reference_id in allowed_reference_ids
    }

    unsupported_reference_ids = [
        reference_id
        for reference_id in mentioned_reference_ids
        if reference_id.lower() not in allowed_ids
    ]

    return {
        "mentioned_reference_ids": mentioned_reference_ids,
        "unsupported_reference_ids": unsupported_reference_ids,
    }