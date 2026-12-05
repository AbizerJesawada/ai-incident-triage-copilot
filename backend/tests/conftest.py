"""Shared test setup.

Creating the schema here keeps tests independent of whether a developer ran
the SQL migrations or is using a throwaway SQLite database.
"""

import os

# Tests create users and log in rapidly from a single client address. Rate
# limiting is an operational guard, not part of these assertions.
os.environ.setdefault("RATE_LIMIT_ENABLED", "false")

from app import models  # noqa: E402,F401
from app.database import Base, engine  # noqa: E402


Base.metadata.create_all(bind=engine)
