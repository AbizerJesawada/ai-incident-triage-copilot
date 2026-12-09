"""Environment validation and readiness reporting.

Development falls back to safe demo defaults. Production (``APP_ENV`` set to
``production``) refuses to start with an insecure JWT secret or a missing
classifier artifact, which catches the two mistakes that are hardest to notice
after a deploy.
"""

from __future__ import annotations

import logging
import os

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.ml_classifier import get_artifact_dir, get_model_path
from app.rate_limit import rate_limit_health
from app.task_queue import queue_health

logger = logging.getLogger("app.config")

INSECURE_JWT_VALUES = {
    "",
    "change-me",
    "changeme",
    "replace-with-a-secure-random-value",
    "secret",
    "test-secret",
}


def app_environment() -> str:
    return os.getenv("APP_ENV", "development").strip().lower() or "development"


def validate_environment() -> dict[str, list[str]]:
    """Return warnings and fatal errors for the current configuration."""

    environment = app_environment()
    warnings: list[str] = []
    errors: list[str] = []

    jwt_secret = os.getenv("JWT_SECRET_KEY", "").strip()

    if jwt_secret in INSECURE_JWT_VALUES or len(jwt_secret) < 32:
        message = (
            "JWT_SECRET_KEY must be a unique value of at least 32 characters."
        )

        if environment == "production":
            errors.append(message)
        else:
            warnings.append(message)

    if not get_model_path().exists():
        errors.append(
            f"Classifier artifact is missing at {get_model_path()}."
        )

    if not os.getenv("GEMINI_API_KEY", "").strip():
        warnings.append(
            "GEMINI_API_KEY is not set; briefings and PIR generation are disabled."
        )

    if not os.getenv("SLACK_BOT_TOKEN", "").strip():
        warnings.append(
            "SLACK_BOT_TOKEN is not set; Slack review alerts are disabled."
        )

    if (
        environment == "production"
        and not os.getenv("RATE_LIMIT_REDIS_URL", "").strip()
    ):
        warnings.append(
            "RATE_LIMIT_REDIS_URL is not set; rate limiting is process-local."
        )

    if (
        os.getenv("TRUST_PROXY_HEADERS", "").strip().lower()
        in {"1", "true", "yes", "on"}
        and environment == "production"
        and not os.getenv("RATE_LIMIT_REDIS_URL", "").strip()
    ):
        warnings.append(
            "TRUST_PROXY_HEADERS is enabled without a shared rate-limit store."
        )

    return {
        "environment": environment,
        "warnings": warnings,
        "errors": errors,
    }


def log_environment_validation() -> None:
    result = validate_environment()

    for message in result["warnings"]:
        logger.warning("%s", message)

    for message in result["errors"]:
        logger.error("%s", message)

    logger.info(
        "Starting in %s mode; %s warning(s), %s error(s).",
        result["environment"],
        len(result["warnings"]),
        len(result["errors"]),
    )

    if result["errors"] and result["environment"] == "production":
        raise RuntimeError(
            "Refusing to start in production: "
            + "; ".join(result["errors"])
        )


def build_readiness_report(db: Session) -> dict[str, object]:
    checks: dict[str, object] = {}

    try:
        db.execute(text("SELECT 1"))
        checks["database"] = {"ok": True}
    except SQLAlchemyError as error:
        checks["database"] = {"ok": False, "error": str(error)}

    model_path = get_model_path()
    checks["model_artifact"] = {
        "ok": model_path.exists(),
        "path": str(model_path),
        "directory": str(get_artifact_dir()),
    }
    checks["rate_limiter"] = rate_limit_health()
    checks["briefings"] = {
        "configured": bool(os.getenv("GEMINI_API_KEY", "").strip()),
    }
    checks["slack"] = {
        "configured": bool(os.getenv("SLACK_BOT_TOKEN", "").strip()),
    }
    checks["background_jobs"] = queue_health()

    required_ok = bool(checks["database"]["ok"]) and bool(  # type: ignore[index]
        checks["model_artifact"]["ok"]  # type: ignore[index]
    )

    return {
        "status": "ok" if required_ok else "degraded",
        "environment": app_environment(),
        "checks": checks,
    }


def main() -> None:
    """CLI preflight used by deployment pipelines."""

    import json

    result = validate_environment()
    print(json.dumps(result, indent=2))

    if result["errors"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
