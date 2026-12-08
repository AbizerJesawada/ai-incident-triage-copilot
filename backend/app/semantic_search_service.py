"""Optional pgvector semantic retrieval with a TF-IDF fallback.

Embeddings are generated with Gemini when a key is configured and stored in a
PostgreSQL ``vector`` column. If pgvector, the embedding model, or the API key
is unavailable, callers receive ``None`` and the existing TF-IDF search keeps
working. Nothing here is required for the application to start.
"""

from __future__ import annotations

import logging
import os
import re

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

DEFAULT_EMBEDDING_MODEL = "gemini-embedding-001"
DEFAULT_EMBEDDING_DIMENSION = 768
MAX_CANDIDATES = 40
MAX_EMBEDDINGS_PER_SEARCH = 8
EMBEDDING_TIMEOUT_MS = 15_000

_SCHEMA_READY = False

# The vector column dimension is fixed when the table is created. Once the
# table exists, the stored dimension wins over the environment so a stale
# GEMINI_EMBEDDING_DIMENSION cannot make every insert fail.
_SCHEMA_DIMENSION: int | None = None


def semantic_search_enabled() -> bool:
    raw = os.getenv("SEMANTIC_SEARCH_ENABLED", "true")
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def _embedding_model() -> str:
    return os.getenv(
        "GEMINI_EMBEDDING_MODEL",
        DEFAULT_EMBEDDING_MODEL,
    )


def _configured_embedding_dimension() -> int:
    try:
        return int(
            os.getenv(
                "GEMINI_EMBEDDING_DIMENSION",
                str(DEFAULT_EMBEDDING_DIMENSION),
            )
        )
    except ValueError:
        return DEFAULT_EMBEDDING_DIMENSION


def _embedding_dimension() -> int:
    return _SCHEMA_DIMENSION or _configured_embedding_dimension()


def _stored_vector_dimension(db: Session) -> int | None:
    """Read the dimension of the existing ``vector`` column, if any."""

    try:
        column_type = db.scalar(
            text(
                "SELECT format_type(a.atttypid, a.atttypmod) "
                "FROM pg_attribute a "
                "JOIN pg_class c ON c.oid = a.attrelid "
                "WHERE c.relname = 'incident_embeddings' "
                "AND a.attname = 'embedding' "
                "AND NOT a.attisdropped"
            )
        )
    except SQLAlchemyError:
        return None

    if not column_type:
        return None

    match = re.search(r"\((\d+)\)", str(column_type))

    return int(match.group(1)) if match else None


def _vector_literal(values: list[float]) -> str:
    return "[" + ",".join(f"{value:.8f}" for value in values) + "]"


def ensure_semantic_schema(db: Session) -> bool:
    global _SCHEMA_READY, _SCHEMA_DIMENSION

    if _SCHEMA_READY:
        return True

    dimension = _embedding_dimension()

    try:
        db.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        db.execute(
            text(
                "CREATE TABLE IF NOT EXISTS incident_embeddings ("
                "incident_id UUID PRIMARY KEY "
                "REFERENCES incidents(id) ON DELETE CASCADE,"
                f"embedding vector({dimension}) NOT NULL,"
                "model_name VARCHAR(100) NOT NULL,"
                "updated_at TIMESTAMPTZ NOT NULL DEFAULT now()"
                ")"
            )
        )
        db.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_incident_embeddings_hnsw "
                "ON incident_embeddings USING hnsw "
                "(embedding vector_cosine_ops)"
            )
        )
        db.commit()

        stored_dimension = _stored_vector_dimension(db)

        if stored_dimension and stored_dimension != dimension:
            logger.warning(
                "incident_embeddings stores vector(%s) but "
                "GEMINI_EMBEDDING_DIMENSION is %s; using the stored "
                "dimension.",
                stored_dimension,
                dimension,
            )

        _SCHEMA_DIMENSION = stored_dimension or dimension
        _SCHEMA_READY = True
        return True
    except SQLAlchemyError as error:
        db.rollback()
        logger.info("pgvector semantic search unavailable: %s", error)
        return False


def _embed_texts(texts: list[str]) -> list[list[float]] | None:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()

    if not api_key or not texts:
        return None

    try:
        from google import genai
        from google.genai import types

        client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=EMBEDDING_TIMEOUT_MS,
            ),
        )
        response = client.models.embed_content(
            model=_embedding_model(),
            contents=texts,
            config=types.EmbedContentConfig(
                output_dimensionality=_embedding_dimension(),
            ),
        )
        dimension = _embedding_dimension()
        embeddings = [
            list(embedding.values)
            for embedding in response.embeddings
        ]

        if len(embeddings) != len(texts) or any(
            len(vector) != dimension for vector in embeddings
        ):
            logger.warning(
                "Gemini returned embeddings with an unexpected shape."
            )
            return None

        return embeddings
    except Exception as error:  # noqa: BLE001 - optional feature
        logger.warning("Embedding generation failed: %s", error)
        return None


def _store_embeddings(
    db: Session,
    incident_ids: list[object],
    vectors: list[list[float]],
    model_name: str,
) -> None:
    for incident_id, vector in zip(incident_ids, vectors):
        db.execute(
            text(
                "INSERT INTO incident_embeddings "
                "(incident_id, embedding, model_name, updated_at) "
                "VALUES (:incident_id, CAST(:embedding AS vector), "
                ":model_name, now()) "
                "ON CONFLICT (incident_id) DO UPDATE SET "
                "embedding = EXCLUDED.embedding, "
                "model_name = EXCLUDED.model_name, "
                "updated_at = now()"
            ),
            {
                "incident_id": incident_id,
                "embedding": _vector_literal(vector),
                "model_name": model_name,
            },
        )

    db.commit()


def store_incident_embeddings(
    db: Session,
    incidents: list[object],
) -> bool:
    """Embed and persist the supplied incidents. Returns ``False`` on fallback."""

    if not semantic_search_enabled() or not incidents:
        return False

    if not ensure_semantic_schema(db):
        return False

    try:
        vectors = _embed_texts(
            [
                f"{incident.title} {incident.description} "
                f"{incident.service_name}"
                for incident in incidents
            ]
        )

        if vectors is None:
            return False

        _store_embeddings(
            db,
            [incident.id for incident in incidents],
            vectors,
            _embedding_model(),
        )
        return True
    except SQLAlchemyError as error:
        db.rollback()
        logger.warning("Could not store incident embeddings: %s", error)
        return False


def find_semantic_similar_incidents(
    db: Session,
    incident: object,
    limit: int = 3,
) -> list[dict[str, object]] | None:
    """Return pgvector matches, or ``None`` when semantic search is unavailable."""

    if not semantic_search_enabled():
        return None

    if not ensure_semantic_schema(db):
        return None

    try:
        candidates = list(
            db.execute(
                text(
                    "SELECT i.id, i.title, i.description, "
                    "i.service_name, i.predicted_category, "
                    "i.predicted_severity, i.status, i.created_at "
                    "FROM incidents i "
                    "LEFT JOIN incident_embeddings e "
                    "ON e.incident_id = i.id "
                    "WHERE i.id != :incident_id "
                    "AND (e.incident_id IS NULL "
                    "OR e.model_name <> :model_name) "
                    "ORDER BY i.created_at DESC "
                    "LIMIT :candidate_limit"
                ),
                {
                    "incident_id": incident.id,
                    "candidate_limit": MAX_CANDIDATES,
                    "model_name": _embedding_model(),
                },
            ).mappings()
        )

        missing = candidates[:MAX_EMBEDDINGS_PER_SEARCH]
        missing = [
            candidate
            for candidate in missing
            if candidate["description"] is not None
        ]

        if missing:
            vectors = _embed_texts(
                [
                    f"{candidate['title']} {candidate['description']} "
                    f"{candidate['service_name']}"
                    for candidate in missing
                ]
            )

            if vectors is not None:
                _store_embeddings(
                    db,
                    [candidate["id"] for candidate in missing],
                    vectors,
                    _embedding_model(),
                )

        target_vector = _embed_texts(
            [
                f"{incident.title} {incident.description} "
                f"{incident.service_name}"
            ]
        )

        if target_vector is None:
            return None

        _store_embeddings(
            db,
            [incident.id],
            target_vector,
            _embedding_model(),
        )

        rows = db.execute(
            text(
                "SELECT i.id, i.title, i.service_name, i.status, "
                "i.predicted_category, i.predicted_severity, "
                "i.created_at, "
                "1 - (e.embedding <=> CAST(:embedding AS vector)) "
                "AS similarity "
                "FROM incident_embeddings e "
                "JOIN incidents i ON i.id = e.incident_id "
                "WHERE e.incident_id != :incident_id "
                "AND e.model_name = :model_name "
                "ORDER BY e.embedding <=> CAST(:embedding AS vector) "
                "LIMIT :limit"
            ),
            {
                "embedding": _vector_literal(target_vector[0]),
                "incident_id": incident.id,
                "limit": limit,
                "model_name": _embedding_model(),
            },
        ).mappings()

        return [
            {
                "id": row["id"],
                "title": row["title"],
                "service_name": row["service_name"],
                "status": row["status"],
                "predicted_category": row["predicted_category"],
                "predicted_severity": row["predicted_severity"],
                "created_at": row["created_at"],
                "similarity_score": max(0.0, float(row["similarity"])),
            }
            for row in rows
        ]
    except SQLAlchemyError as error:
        db.rollback()
        logger.warning("Semantic search failed, using TF-IDF: %s", error)
        return None


def semantic_search_status(db: Session) -> dict[str, object]:
    configured = bool(os.getenv("GEMINI_API_KEY", "").strip())
    available = semantic_search_enabled() and ensure_semantic_schema(db)
    count = 0

    if available:
        try:
            count = int(
                db.execute(
                    text(
                        "SELECT COUNT(*) FROM incident_embeddings "
                        "WHERE model_name = :model_name"
                    ),
                    {"model_name": _embedding_model()},
                ).scalar_one()
            )
        except SQLAlchemyError:
            db.rollback()

    return {
        "enabled": semantic_search_enabled(),
        "configured": configured,
        "available": available,
        "model": _embedding_model(),
        "dimension": _embedding_dimension(),
        "embedded_incidents": count,
    }
