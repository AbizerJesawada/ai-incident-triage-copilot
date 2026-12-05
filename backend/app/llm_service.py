import os
import re
from google import genai


DEFAULT_MODEL = "gemini-3.5-flash"


def generate_incident_briefing(
    incident_context: str,
) -> dict[str, object]:
    api_key = os.getenv("GEMINI_API_KEY")

    if not api_key:
        raise ValueError(
            "GEMINI_API_KEY is not configured."
        )

    model_name = os.getenv("GEMINI_MODEL", DEFAULT_MODEL)
    client = genai.Client(api_key=api_key)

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

    response = client.models.generate_content(
        model=model_name,
        contents=prompt,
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

    model_name = os.getenv("GEMINI_MODEL", DEFAULT_MODEL)
    client = genai.Client(api_key=api_key)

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

    response = client.models.generate_content(
        model=model_name,
        contents=prompt,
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