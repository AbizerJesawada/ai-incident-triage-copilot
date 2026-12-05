"""Tests for the operator-supplied training data importer."""

import csv
from pathlib import Path

import pytest

from training.import_labeled_incidents import (
    DatasetError,
    dedupe_key,
    load_rows,
    normalize_rows,
    summarize,
    validate_row,
    write_rows,
)

VALID_ROW = {
    "title": "Checkout failures after deploy",
    "description": "Customers cannot complete payment after the rollout.",
    "service_name": "checkout-api",
    "category": "application_error",
    "severity": "high",
}


def test_valid_row_is_normalized() -> None:
    row = dict(VALID_ROW)
    row["title"] = "  Checkout   failures  "
    row["description"] = "Customers\ncannot complete payment."

    normalized = validate_row(row, 2)

    assert normalized["title"] == "Checkout failures"
    assert normalized["description"] == "Customers cannot complete payment."


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("category", "unknown"),
        ("severity", "urgent"),
        ("service_name", ""),
        ("title", "no"),
        ("description", "short"),
    ],
)
def test_invalid_rows_are_rejected(field: str, value: str) -> None:
    row = dict(VALID_ROW)
    row[field] = value

    with pytest.raises(DatasetError):
        validate_row(row, 2)


def test_duplicate_rows_are_removed() -> None:
    duplicate = dict(VALID_ROW)
    duplicate["title"] = VALID_ROW["title"].upper()

    rows, stats = normalize_rows([VALID_ROW, duplicate])

    assert len(rows) == 1
    assert stats["duplicates_removed"] == 1


def test_dedupe_key_is_case_insensitive() -> None:
    upper = {key: value.upper() for key, value in VALID_ROW.items()}
    upper["service_name"] = VALID_ROW["service_name"]

    assert dedupe_key(VALID_ROW) == dedupe_key(upper)


def test_summary_reports_class_distribution() -> None:
    second = dict(VALID_ROW)
    second["severity"] = "critical"
    second["category"] = "database"
    second["title"] = "Database connection pool exhausted"

    summary = summarize([VALID_ROW, second])

    assert summary["rows"] == 2
    assert summary["severities"] == {"critical": 1, "high": 1}
    assert summary["categories"] == {
        "application_error": 1,
        "database": 1,
    }


def test_load_and_write_round_trip(tmp_path: Path) -> None:
    source = tmp_path / "input.csv"

    with source.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(VALID_ROW))
        writer.writeheader()
        writer.writerow(VALID_ROW)

    rows = load_rows(source)
    output = tmp_path / "clean.csv"
    write_rows(output, rows)

    reloaded = load_rows(output)

    assert reloaded[0]["title"] == VALID_ROW["title"]
    assert reloaded[0]["severity"] == "high"


def test_missing_columns_are_rejected(tmp_path: Path) -> None:
    source = tmp_path / "input.csv"
    source.write_text("title,description\nShort,row\n", encoding="utf-8")

    with pytest.raises(DatasetError):
        load_rows(source)
