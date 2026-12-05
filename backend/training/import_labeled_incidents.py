"""Validate, normalize, and deduplicate operator-supplied labeled incidents.

This is the entry point for real anonymized training data. It intentionally
does not invent or synthesize rows: it only accepts an operator-provided CSV,
checks the schema and label values, removes duplicates, and writes a clean
dataset that the training and calibration scripts can consume.

Example:

    python training/import_labeled_incidents.py \
        --source /data/anonymized_incidents.csv \
        --output artifacts/incidents_training_imported.csv

Then train against the imported file:

    TRAINING_DATASET_PATH=/app/artifacts/incidents_training_imported.csv \
        python training/train_incident_classifier.py
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

REQUIRED_FIELDS = [
    "title",
    "description",
    "service_name",
    "category",
    "severity",
]

ALLOWED_CATEGORIES = {
    "application_error",
    "authentication",
    "database",
    "network",
}

ALLOWED_SEVERITIES = {
    "low",
    "medium",
    "high",
    "critical",
}

MIN_TITLE_LENGTH = 5
MIN_DESCRIPTION_LENGTH = 10
DEFAULT_MIN_ROWS = 20


class DatasetError(ValueError):
    """Raised when the supplied dataset cannot be used safely."""


def normalize_text(value: object) -> str:
    return " ".join(str(value or "").split())


def validate_row(row: dict[str, str], line_number: int) -> dict[str, str]:
    normalized = {
        field: normalize_text(row.get(field, ""))
        for field in REQUIRED_FIELDS
    }
    errors: list[str] = []

    if len(normalized["title"]) < MIN_TITLE_LENGTH:
        errors.append(f"title must be at least {MIN_TITLE_LENGTH} chars")
    if len(normalized["description"]) < MIN_DESCRIPTION_LENGTH:
        errors.append(
            f"description must be at least {MIN_DESCRIPTION_LENGTH} chars"
        )
    if not normalized["service_name"]:
        errors.append("service_name is required")
    if normalized["category"] not in ALLOWED_CATEGORIES:
        errors.append(
            "category must be one of "
            + ", ".join(sorted(ALLOWED_CATEGORIES))
        )
    if normalized["severity"] not in ALLOWED_SEVERITIES:
        errors.append(
            "severity must be one of "
            + ", ".join(sorted(ALLOWED_SEVERITIES))
        )

    if errors:
        raise DatasetError(
            f"line {line_number}: " + "; ".join(errors)
        )

    return normalized


def dedupe_key(row: dict[str, str]) -> str:
    fingerprint = "\x1f".join(
        [
            row["title"].casefold(),
            row["description"].casefold(),
            row["service_name"].casefold(),
        ]
    )
    return hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()


def load_rows(source: Path) -> list[dict[str, str]]:
    if not source.exists():
        raise DatasetError(f"Dataset not found: {source}")

    with source.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        header = reader.fieldnames or []
        missing = [
            field for field in REQUIRED_FIELDS
            if field not in header
        ]

        if missing:
            raise DatasetError(
                "Missing required columns: " + ", ".join(missing)
            )

        return [dict(row) for row in reader]


def normalize_rows(
    rows: list[dict[str, str]],
) -> tuple[list[dict[str, str]], dict[str, int]]:
    seen: set[str] = set()
    normalized_rows: list[dict[str, str]] = []
    duplicates = 0

    for index, row in enumerate(rows, start=2):
        normalized = validate_row(row, index)
        key = dedupe_key(normalized)

        if key in seen:
            duplicates += 1
            continue

        seen.add(key)
        normalized_rows.append(normalized)

    return normalized_rows, {"duplicates_removed": duplicates}


def summarize(rows: list[dict[str, str]]) -> dict[str, object]:
    return {
        "rows": len(rows),
        "categories": dict(
            sorted(Counter(row["category"] for row in rows).items())
        ),
        "severities": dict(
            sorted(Counter(row["severity"] for row in rows).items())
        ),
    }


def write_rows(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=REQUIRED_FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Import an operator-supplied labeled incident dataset."
    )
    parser.add_argument(
        "--source",
        required=True,
        help="CSV with title,description,service_name,category,severity.",
    )
    parser.add_argument(
        "--output",
        default="artifacts/incidents_training_imported.csv",
        help="Clean dataset to write (default: artifacts/...).",
    )
    parser.add_argument(
        "--min-rows",
        type=int,
        default=DEFAULT_MIN_ROWS,
        help=f"Refuse to write fewer than this many rows (default: {DEFAULT_MIN_ROWS}).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and summarize without writing the output file.",
    )

    return parser.parse_args()


def main() -> None:
    arguments = parse_arguments()
    source = Path(arguments.source)
    output = Path(arguments.output)

    try:
        raw_rows = load_rows(source)
        rows, stats = normalize_rows(raw_rows)
    except DatasetError as error:
        raise SystemExit(f"Dataset rejected: {error}") from error

    summary = summarize(rows)
    summary.update(stats)
    summary["source"] = str(source)

    print(json.dumps(summary, indent=2))

    if len(rows) < arguments.min_rows:
        raise SystemExit(
            f"Dataset rejected: {len(rows)} usable rows is below the "
            f"minimum of {arguments.min_rows}."
        )

    if arguments.dry_run:
        print("dry_run=true; no file written")
        return

    write_rows(output, rows)
    print(f"Wrote {len(rows)} rows to {output}")


if __name__ == "__main__":
    main()
