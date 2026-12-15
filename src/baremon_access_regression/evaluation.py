"""Compare returned rows with versioned expectations."""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from typing import cast

COLUMN_TYPES = {
    "string": str,
    "integer": int,
    "decimal": Decimal,
    "float": float,
    "boolean": bool,
    "date": date,
    "time": time,
    "timestamp": datetime,
    "binary": bytes,
}

type Cell = str | int | Decimal | float | bool | date | time | datetime | bytes | None
type Row = tuple[Cell, ...]


@dataclass(frozen=True)
class RowExpectation:
    columns: dict[str, str]
    key: tuple[str, ...]
    rows: dict[Row, Row]


def typed_cell(kind: str, value: object, *, literal: bool = False) -> Cell:
    """Decode a suite literal or check a value returned by the connector."""
    if value is None:
        return None
    if kind == "decimal" and type(value) is int:
        value = Decimal(value)
    if kind == "binary" and isinstance(value, bytearray):
        value = bytes(value)
    if literal and isinstance(value, str):
        if kind == "decimal":
            value = Decimal(value)
        elif kind == "date":
            value = date.fromisoformat(value)
        elif kind == "time":
            value = time.fromisoformat(value)
        elif kind == "timestamp":
            value = datetime.fromisoformat(value)
        elif kind == "binary":
            value = bytes.fromhex(value)
    if (
        type(value) is not COLUMN_TYPES[kind]
        or (isinstance(value, float) and not math.isfinite(value))
        or (isinstance(value, Decimal) and not value.is_finite())
    ):
        raise ValueError("A row value does not match the declared column type")
    return cast(Cell, value)


def column_name(column: object) -> str:
    name: object
    if isinstance(column, str):
        name = column
    elif isinstance(column, (tuple, list)) and column:
        name = column[0]
    else:
        name = getattr(column, "name", None)
    if not isinstance(name, str) or not name:
        raise ValueError("Missing query result column name")
    return name


def row_deviation(
    description: Sequence[object],
    rows: Sequence[Sequence[object]],
    expected: RowExpectation,
) -> str | None:
    """Match names and keyed rows independently of projection and row order."""
    names = [column_name(column) for column in description]
    positions = {name: index for index, name in enumerate(names)}
    if len(positions) != len(names) or positions.keys() != expected.columns.keys():
        return "COLUMN_NAMES_MISMATCH"
    if len(rows) != len(expected.rows):
        return "ROW_COUNT_MISMATCH"
    columns = tuple(expected.columns)
    key = tuple(columns.index(name) for name in expected.key)
    observed = {}
    for row in rows:
        if len(row) != len(names):
            raise ValueError("Query result does not match its column metadata")
        try:
            values = tuple(
                typed_cell(kind, row[positions[name]])
                for name, kind in expected.columns.items()
            )
        except ValueError:
            return "ROW_VALUES_MISMATCH"
        identity = tuple(values[index] for index in key)
        if identity not in expected.rows or identity in observed:
            return "ROW_KEYS_MISMATCH"
        observed[identity] = values
    return "ROW_VALUES_MISMATCH" if observed != expected.rows else None


def deviation(
    rows: Sequence[Sequence[object]], contacts: Mapping[str, str]
) -> str | None:
    if len(rows) != len(contacts):
        return "ROW_COUNT_MISMATCH"
    observed = {}
    for ticket, contact in rows:
        if not isinstance(ticket, str) or ticket not in contacts or ticket in observed:
            return "TICKET_IDS_MISMATCH"
        observed[ticket] = contact
    if observed != contacts:
        return "CONTACT_VALUE_MISMATCH"
    return None
