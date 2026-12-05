"""Resolution memory and recurrence detection.

Every resolved incident is a free training example for the next one. This
module turns resolved incidents into a searchable "fix memory" so an engineer
can immediately see whether the current incident is a repeat, which prior fix
worked, and how confident the match is.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from datetime import datetime
from statistics import median
from typing import Any

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity


MIN_SIMILARITY = 0.08
MIN_MATCH_SCORE = 0.18
MAX_MATCHES = 5
MAX_STEPS = 6

UUID_PATTERN = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-"
    r"[0-9a-f]{4}-[0-9a-f]{12}\b",
    flags=re.IGNORECASE,
)
TOKEN_PATTERN = re.compile(r"[a-z0-9]+")

STOP_WORDS = {
    "a",
    "after",
    "again",
    "all",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "been",
    "before",
    "but",
    "by",
    "can",
    "cannot",
    "could",
    "did",
    "do",
    "does",
    "for",
    "from",
    "had",
    "has",
    "have",
    "how",
    "in",
    "into",
    "is",
    "it",
    "its",
    "just",
    "not",
    "of",
    "on",
    "or",
    "our",
    "out",
    "over",
    "same",
    "she",
    "should",
    "so",
    "some",
    "still",
    "that",
    "the",
    "their",
    "then",
    "there",
    "these",
    "they",
    "this",
    "those",
    "to",
    "too",
    "up",
    "was",
    "we",
    "were",
    "what",
    "when",
    "where",
    "which",
    "who",
    "why",
    "will",
    "with",
    "would",
    "you",
    "your",
}


def build_incident_text(title: str, description: str) -> str:
    """Return the text used for similarity matching."""

    return f"{title} {description}".strip()


def build_problem_signature(
    title: str,
    description: str,
    max_terms: int = 10,
) -> str:
    """Create a short, deterministic signature for an incident family."""

    normalized = UUID_PATTERN.sub(
        " ",
        f"{title} {description}".lower(),
    )

    terms = [
        token
        for token in TOKEN_PATTERN.findall(normalized)
        if token not in STOP_WORDS
        and len(token) > 2
        and not token.isdigit()
    ]

    unique_terms = list(dict.fromkeys(terms))[:max_terms]

    return "-".join(unique_terms) or "unclassified"


def extract_fix_steps(note: str | None) -> list[str]:
    """Turn a free-form resolution note into reusable checklist steps."""

    if not note or not note.strip():
        return []

    parts = re.split(
        r"[\r\n]+|;|(?<=[.!?])\s+",
        note.strip(),
    )

    steps: list[str] = []
    seen: set[str] = set()

    for part in parts:
        cleaned = re.sub(
            r"^[\s\-*•\d.)]+",
            "",
            part,
        ).strip()

        if len(cleaned) < 8:
            continue

        if cleaned[-1] not in ".!?":
            cleaned = f"{cleaned}."

        normalized = cleaned.lower()

        if normalized in seen:
            continue

        seen.add(normalized)
        steps.append(cleaned)

    return steps[:MAX_STEPS]


def _resolution_minutes(incident: Any) -> float | None:
    created_at = getattr(incident, "created_at", None)
    resolved_at = getattr(incident, "resolved_at", None)

    if not isinstance(created_at, datetime) or not isinstance(
        resolved_at,
        datetime,
    ):
        return None

    return round(
        max(
            (resolved_at - created_at).total_seconds() / 60,
            0,
        ),
        2,
    )


def _same_service(left: Any, right: Any) -> bool:
    return str(
        getattr(left, "service_name", ""),
    ).strip().lower() == str(
        getattr(right, "service_name", ""),
    ).strip().lower()


def _same_category(left: Any, right: Any) -> bool:
    left_category = getattr(left, "predicted_category", None)
    right_category = getattr(right, "predicted_category", None)

    return (
        left_category is not None
        and right_category is not None
        and str(left_category) == str(right_category)
    )


def _match_to_dict(
    incident: Any,
    similarity: float,
    match_score: float,
) -> dict[str, object]:
    return {
        "incident_id": getattr(incident, "id", None),
        "title": str(getattr(incident, "title", "Untitled incident")),
        "service_name": str(getattr(incident, "service_name", "unknown")),
        "predicted_category": getattr(
            incident,
            "predicted_category",
            None,
        ),
        "resolved_by": getattr(incident, "resolved_by", None),
        "resolved_at": getattr(incident, "resolved_at", None),
        "resolution_note": str(
            getattr(incident, "resolution_note", "") or "",
        ).strip(),
        "similarity_score": round(similarity, 4),
        "match_score": round(match_score, 4),
        "same_service": False,
        "resolution_minutes": _resolution_minutes(incident),
    }


def _empty_result(summary: str) -> dict[str, object]:
    return {
        "recurrence_status": "new",
        "recurrence_risk_score": 0,
        "recurrence_count": 0,
        "known_fix_available": False,
        "summary": summary,
        "known_fix": None,
        "known_fix_steps": [],
        "matches": [],
        "median_resolution_minutes": None,
    }


def build_fix_memory(
    incident: Any,
    resolved_incidents: Sequence[Any],
) -> dict[str, object]:
    """Find prior resolutions that can guide the current incident."""

    candidates = [
        candidate
        for candidate in resolved_incidents
        if getattr(candidate, "id", None) != getattr(incident, "id", None)
        and str(
            getattr(candidate, "resolution_note", "") or "",
        ).strip()
    ]

    if not candidates:
        return _empty_result(
            "No reusable fix has been captured yet. Investigate this as a "
            "new failure and record the verified fix when it is resolved.",
        )

    target_text = build_incident_text(
        title=str(getattr(incident, "title", "")),
        description=str(getattr(incident, "description", "")),
    )

    candidate_texts = [
        build_incident_text(
            title=str(getattr(candidate, "title", "")),
            description=str(getattr(candidate, "description", "")),
        )
        for candidate in candidates
    ]

    if not target_text.strip() or not any(
        text.strip() for text in candidate_texts
    ):
        return _empty_result(
            "There is not enough incident text to compare against prior "
            "resolutions yet.",
        )

    vectorizer = TfidfVectorizer(
        stop_words="english",
        ngram_range=(1, 2),
        sublinear_tf=True,
    )

    try:
        text_matrix = vectorizer.fit_transform(
            [target_text, *candidate_texts],
        )
    except ValueError:
        # A title/description made only of stop words or one-character
        # tokens has no vocabulary. Do not crash the recurrence radar.
        return _empty_result(
            "There is not enough meaningful incident text to compare "
            "against prior resolutions yet.",
        )

    similarity_scores = cosine_similarity(
        text_matrix[0:1],
        text_matrix[1:],
    ).flatten()

    scored_matches: list[dict[str, object]] = []

    for candidate, similarity in zip(
        candidates,
        similarity_scores,
        strict=False,
    ):
        similarity_value = float(similarity)

        if similarity_value < MIN_SIMILARITY:
            continue

        same_service = _same_service(incident, candidate)
        same_category = _same_category(incident, candidate)

        match_score = (
            similarity_value * 0.72
            + (0.18 if same_service else 0.0)
            + (0.10 if same_category else 0.0)
        )

        if match_score < MIN_MATCH_SCORE:
            continue

        match = _match_to_dict(
            incident=candidate,
            similarity=similarity_value,
            match_score=match_score,
        )
        match["same_service"] = same_service
        match["same_category"] = same_category
        match["problem_signature"] = build_problem_signature(
            title=str(getattr(candidate, "title", "")),
            description=str(getattr(candidate, "description", "")),
        )

        scored_matches.append(match)

    scored_matches.sort(
        key=lambda match: (
            float(match["match_score"]),
            float(match["similarity_score"]),
        ),
        reverse=True,
    )

    matches = scored_matches[:MAX_MATCHES]

    if not matches:
        return _empty_result(
            "No sufficiently similar resolved incident was found. Treat this "
            "as a new investigation and capture the fix for future incidents.",
        )

    recurrence_count = len(matches)
    best_match = matches[0]

    recurrence_status = (
        "chronic" if recurrence_count >= 2 else "repeat"
    )

    risk_score = 45
    risk_score += 15 if float(best_match["similarity_score"]) >= 0.55 else 10
    risk_score += 8 if best_match["same_service"] else 0
    risk_score += min(recurrence_count - 1, 3) * 8
    risk_score = min(risk_score, 100)

    resolution_minutes = [
        float(match["resolution_minutes"])
        for match in matches
        if match["resolution_minutes"] is not None
    ]

    median_resolution_minutes = (
        round(median(resolution_minutes), 2)
        if resolution_minutes
        else None
    )

    known_fix_steps = extract_fix_steps(
        str(best_match["resolution_note"]),
    )

    if recurrence_status == "chronic":
        summary = (
            f"This incident matches {recurrence_count} previously resolved "
            f"incidents. It is likely a recurring problem; verify that the "
            f"known fix addresses the underlying cause, not just the symptom."
        )
    else:
        summary = (
            f"This looks like a repeat of '{best_match['title']}' on "
            f"{best_match['service_name']}. A prior engineer recorded a "
            f"verified fix; confirm it still applies before reusing it."
        )

    return {
        "recurrence_status": recurrence_status,
        "recurrence_risk_score": risk_score,
        "recurrence_count": recurrence_count,
        "known_fix_available": True,
        "summary": summary,
        "known_fix": best_match,
        "known_fix_steps": known_fix_steps,
        "matches": matches,
        "median_resolution_minutes": median_resolution_minutes,
    }


def build_fix_memory_insights(
    resolved_incidents: Sequence[Any],
    reuses: Sequence[Any],
) -> dict[str, object]:
    """Summarise how much reusable operational knowledge the team has."""

    resolved = list(resolved_incidents)
    memories = [
        incident
        for incident in resolved
        if len(
            str(
                getattr(incident, "resolution_note", "") or "",
            ).strip(),
        )
        >= 10
    ]

    total_resolved = len(resolved)
    coverage_percent = (
        round((len(memories) / total_resolved) * 100, 1)
        if total_resolved
        else 0.0
    )

    incidents_by_id = {
        getattr(incident, "id", None): incident
        for incident in resolved
    }

    reuse_counts = Counter(
        getattr(reuse, "source_incident_id", None)
        for reuse in reuses
    )

    latest_reuse: dict[object, datetime] = {}

    for reuse in reuses:
        source_id = getattr(reuse, "source_incident_id", None)
        reused_at = getattr(reuse, "reused_at", None)

        if (
            isinstance(reused_at, datetime)
            and (
                source_id not in latest_reuse
                or reused_at > latest_reuse[source_id]
            )
        ):
            latest_reuse[source_id] = reused_at

    top_fixes = []

    for source_id, reuse_count in reuse_counts.most_common(5):
        source_incident = incidents_by_id.get(source_id)

        if source_incident is None:
            continue

        top_fixes.append(
            {
                "incident_id": source_id,
                "title": str(getattr(source_incident, "title", "")),
                "service_name": str(
                    getattr(source_incident, "service_name", ""),
                ),
                "reuse_count": reuse_count,
                "last_reused_at": latest_reuse.get(source_id),
            }
        )

    return {
        "total_resolved_incidents": total_resolved,
        "memories_available": len(memories),
        "coverage_percent": coverage_percent,
        "total_reuses": len(reuses),
        "top_fixes": top_fixes,
    }
