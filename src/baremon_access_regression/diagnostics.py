"""Describe already-fetched mismatches for an explicitly local operator."""

import os
import sys
from collections import Counter
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from baremon_access_regression.evaluation import (
    Cell,
    Row,
    RowExpectation,
    column_name,
    typed_cell,
)
from baremon_access_regression.suite import Case, SuiteCase, SuiteError

type LocalDetailMode = Literal["keys", "values"]


def _display(value: object) -> str:
    # Keep even connector-provided string values on one escaped, printable line.
    return "".join(
        char if " " <= char <= "~" else f"\\x{ord(char):02x}" for char in ascii(value)
    )


def validate_local_details(
    mode: LocalDetailMode | None, connections_file: Path | None
) -> None:
    """Require an explicit local connection and exclude CI diagnostics."""
    if mode is None:
        return
    if mode not in ("keys", "values"):
        raise SuiteError("invalid local detail mode")
    if (
        connections_file is None
        or os.environ.get("GITHUB_ACTIONS", "").lower() == "true"
        or os.environ.get("CI", "").lower() in ("1", "true")
    ):
        raise SuiteError("local details require a named local connection outside CI")


def _column_details(names: list[str], expected: RowExpectation) -> list[str]:
    counts = Counter(names)
    return [
        f"{label}: {_display(sorted(values))}"
        for label, values in (
            ("Missing columns", expected.columns.keys() - counts.keys()),
            ("Unexpected columns", counts.keys() - expected.columns.keys()),
            (
                "Duplicate columns",
                {name for name, count in counts.items() if count > 1},
            ),
        )
        if values
    ]


def _index_rows(
    rows: Sequence[Sequence[object]],
    positions: dict[str, int],
    expected: RowExpectation,
) -> tuple[dict[Row, list[Sequence[object]]], int]:
    observed: dict[Row, list[Sequence[object]]] = {}
    invalid = 0
    for row in rows:
        if len(row) != len(positions):
            invalid += 1
            continue
        try:
            identity = tuple(
                typed_cell(expected.columns[name], row[positions[name]])
                for name in expected.key
            )
        except ValueError:
            invalid += 1
            continue
        observed.setdefault(identity, []).append(row)
    return observed, invalid


@dataclass(frozen=True)
class ColumnDifference:
    name: str
    expected: Cell
    observed: Cell
    valid_type: bool = True


def _cell_differences(
    row: Sequence[object],
    positions: dict[str, int],
    expected: RowExpectation,
    identity: Row,
) -> list[ColumnDifference]:
    differences = []
    for index, (name, kind) in enumerate(expected.columns.items()):
        if name in expected.key:
            continue
        wanted = expected.rows[identity][index]
        try:
            actual = typed_cell(kind, row[positions[name]])
        except ValueError:
            differences.append(ColumnDifference(name, wanted, None, False))
        else:
            if actual != wanted:
                differences.append(ColumnDifference(name, wanted, actual))
    return differences


def _matched_details(
    observed: dict[Row, list[Sequence[object]]],
    positions: dict[str, int],
    expected: RowExpectation,
    mode: LocalDetailMode,
) -> list[str]:
    lines = []
    for identity in sorted(expected.rows.keys() & observed.keys(), key=_display):
        if len(observed[identity]) != 1:
            continue
        changes = _cell_differences(
            observed[identity][0], positions, expected, identity
        )
        if not changes:
            continue
        lines.append(
            f"Key {_display(identity)} — differing columns: {_display([change.name for change in changes])}"
        )
        if mode == "values":
            for change in changes:
                actual = (
                    _display(change.observed)
                    if change.valid_type
                    else "<unexpected type>"
                )
                lines.append(
                    f"  {_display(change.name)} — expected {_display(change.expected)}, observed {actual}"
                )
    return lines


def _row_details(
    description: Sequence[object],
    rows: Sequence[Sequence[object]],
    expected: RowExpectation,
    mode: LocalDetailMode,
) -> list[str]:
    names = [column_name(column) for column in description]
    positions = {name: index for index, name in enumerate(names)}
    if len(positions) != len(names) or positions.keys() != expected.columns.keys():
        return _column_details(names, expected)
    observed, invalid = _index_rows(rows, positions, expected)
    lines = [
        f"{label}: {_display(sorted(identities, key=_display))}"
        for label, identities in (
            ("Missing keys in returned sample", expected.rows.keys() - observed.keys()),
            ("Unexpected keys observed", observed.keys() - expected.rows.keys()),
            (
                "Duplicate keys observed",
                {key for key, group in observed.items() if len(group) > 1},
            ),
        )
        if identities
    ]
    if len(rows) > len(expected.rows):
        lines.append(
            "Result exceeded the expected count; only the bounded returned sample is described."
        )
    if invalid:
        lines.append(f"Rows with an invalid shape or key type: {invalid}")
    lines.extend(_matched_details(observed, positions, expected, mode))
    return lines


def _describe(
    case: SuiteCase,
    description: Sequence[object],
    rows: Sequence[Sequence[object]],
    mode: LocalDetailMode,
) -> list[str]:
    if isinstance(case, Case):
        # Legacy expectations compare the two positional columns.
        expected_rows: dict[Row, Row] = {
            (ticket,): (ticket, contact) for ticket, contact in case.contacts.items()
        }
        expected = RowExpectation(
            {"TICKET_ID": "string", "CONTACT_VALUE": "string"},
            ("TICKET_ID",),
            expected_rows,
        )
        return _row_details(tuple(expected.columns), rows, expected, mode)
    if isinstance(case.expectation, RowExpectation):
        return _row_details(description, rows, case.expectation, mode)
    return []


def print_local_details(
    case: SuiteCase,
    description: Sequence[object],
    rows: Sequence[Sequence[object]],
    mode: LocalDetailMode,
) -> None:
    """Print best-effort details without affecting the measured case outcome."""
    stream = sys.stderr
    if stream is None:
        return
    try:
        lines = _describe(case, description, rows, mode)
        if lines:
            print(
                f"LOCAL DETAILS {case.id}:\n"
                + "\n".join("  " + line for line in lines),
                file=stream,
            )
    except Exception:
        # Display errors must not replace a measured deviation or expose raw
        # connector exceptions. The sanitized case result remains authoritative.
        with suppress(Exception):
            print(f"LOCAL DETAILS {case.id} — unavailable", file=stream)
