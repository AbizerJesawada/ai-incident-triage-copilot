"""Shared test setup.

Creating the schema here keeps tests independent of whether a developer ran
the SQL migrations or is using a throwaway SQLite database.
"""

import os

# Tests create users and log in rapidly from a single client address. Rate
# limiting is an operational guard, not part of these assertions.
os.environ.setdefault("RATE_LIMIT_ENABLED", "false")

# Semantic search calls a live embedding API when a key is present. Tests use
# deterministic TF-IDF unless PGVECTOR_TEST_ENABLED=1 is set explicitly.
os.environ.setdefault("SEMANTIC_SEARCH_ENABLED", "false")

# The background worker drains the queue on a thread. Tests drive the queue
# deterministically by calling the drain functions directly.
os.environ.setdefault("BACKGROUND_WORKER_ENABLED", "false")

from app import models  # noqa: E402,F401
from app.database import Base, engine  # noqa: E402


Base.metadata.create_all(bind=engine)
