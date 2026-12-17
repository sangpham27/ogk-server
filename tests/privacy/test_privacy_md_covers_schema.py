"""PRIVACY.md lists every stored column (task T185; FR-083, FR-132, SC-036; research R-96).

Every ``(table, column)`` of the application's SQLAlchemy metadata (every module imported through
``bootstrap``; tests/integration/platform/test_schema_at_head.py proves the migrated schema equals
it) appears in the notice's field inventory, and every inventory row names a real table and real
columns, with a purpose, a retention and its viewers. **No exemptions**: technical tables are
listed with "no personal data" as their purpose.

The first cell of an inventory row is ``table.column, column, …`` with an optional note in
parentheses, or ``table (note)`` for a row that describes some of a table's records.

The notice also states (FR-132): the deletion-day usage rule (FR-127), the 90-day usage retention
with its one-day margin (R-95), that rule reasons stay in the policy history for the account's
life with the advice to keep them free of personal data (FR-076a), what the deletion journal
holds and for how long (FR-129), and the erased child row with its placeholders (R-92).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import ogk.bootstrap  # noqa: F401 - imports every module's tables into the metadata
from ogk.platform.db.base import Base

pytestmark = [pytest.mark.privacy, pytest.mark.req("FR-083", "FR-132", "SC-036")]

ROOT = Path(__file__).resolve().parents[2]
NOTICE = ROOT / "PRIVACY.md"
HEADER = "| Table.field | Purpose | Retention | Viewers |"
NAME = r"[a-z][a-z0-9_]*"
COLUMNS_ROW = re.compile(rf"^`?({NAME})\.({NAME}(?:, {NAME})*)`?(?: \(.+\))?$")
NOTE_ROW = re.compile(rf"^`?({NAME})`? \(.+\)$")


def text() -> str:
    return NOTICE.read_text(encoding="utf-8")


def inventory() -> list[list[str]]:
    """The field inventory's rows, each a list of its four cells."""
    lines = text().splitlines()
    start = lines.index(HEADER) + 2  # the header and its separator
    rows: list[list[str]] = []
    for line in lines[start:]:
        if not line.startswith("|"):
            break
        rows.append([cell.strip() for cell in line.strip().strip("|").split(" | ")])
    return rows


def schema() -> set[tuple[str, str]]:
    return {(t.name, c.name) for t in Base.metadata.tables.values() for c in t.columns}


def listed() -> tuple[set[tuple[str, str]], set[str], list[str]]:
    """The listed columns, the tables named by note rows, and the rows that do not parse."""
    columns: set[tuple[str, str]] = set()
    tables: set[str] = set()
    unparsed: list[str] = []
    for row in inventory():
        first = row[0]
        if match := COLUMNS_ROW.match(first):
            columns |= {(match[1], name) for name in match[2].split(", ")}
        elif match := NOTE_ROW.match(first):
            tables.add(match[1])
        else:
            unparsed.append(first)
    return columns, tables, unparsed


def test_the_notice_has_its_field_inventory() -> None:
    assert HEADER in text()
    assert inventory()


def test_every_stored_column_is_in_the_notice() -> None:
    columns, _, _ = listed()
    missing = sorted(f"{t}.{c}" for t, c in schema() - columns)
    assert missing == []


def test_every_notice_row_names_a_real_table_and_real_columns() -> None:
    columns, tables, unparsed = listed()
    assert unparsed == []
    known = schema()
    assert sorted(f"{t}.{c}" for t, c in columns - known) == []
    assert sorted(tables - {t for t, _ in known}) == []


def test_every_row_has_a_purpose_a_retention_and_viewers() -> None:
    incomplete = [row[0] for row in inventory() if len(row) != 4 or not all(row)]
    assert incomplete == []


@pytest.mark.parametrize(
    ("statement", "needles"),
    [
        ("the deletion-day usage rule (FR-127)", ["the deletion day", "today's usage"]),
        ("the usage margin (R-95)", ["more than 90 days ago in every time zone"]),
        ("rule reasons (FR-076a)", ["rule reasons", "personal data"]),
        ("the deletion journal (FR-129)", ["deletions.jsonl", "30 days", "backup"]),
        ("the erased child row (R-92)", ["AGE_6_11", "UTC", "erased"]),
    ],
)
def test_the_notice_states_what_fr_132_requires(statement: str, needles: list[str]) -> None:
    lowered = text().lower()
    absent = [n for n in needles if n.lower() not in lowered]
    assert absent == [], statement
