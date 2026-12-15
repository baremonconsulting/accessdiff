"""Submit report evidence through a versioned importer on a verified session."""

import json
import re
from collections.abc import Mapping, Sequence

from baremon_access_regression.report import RunSummary, RunSummaryV2
from baremon_access_regression.session import Cursor

IMPORT_PROCEDURES = {1: "INGEST_RUN_REPORT_V1", 2: "INGEST_RUN_REPORT_V2"}
RESULT_SCOPE = re.compile(r"[A-Z][A-Z0-9_]{0,62}\.[A-Z][A-Z0-9_]{0,62}")


def import_report(
    cursor: Cursor,
    scope: str,
    report: Mapping[str, object],
    *,
    version: int,
) -> Sequence[object] | None:
    """Use a bound JSON argument and return the importer's response."""
    if not RESULT_SCOPE.fullmatch(scope):
        raise ValueError("Invalid results schema")
    if type(version) is not int or version not in IMPORT_PROCEDURES:
        raise ValueError("Unsupported report importer version")
    procedure = IMPORT_PROCEDURES[version]
    payload = json.dumps(dict(report), ensure_ascii=True, separators=(",", ":"))
    return cursor.execute(f"CALL {scope}.{procedure}(?)", (payload,)).fetchone()


def store_report(cursor: Cursor, scope: str, report: RunSummary | RunSummaryV2) -> None:
    """Require acceptance of an already checked, sanitized report."""
    if report["visibility"] != "sanitized" or any(
        row["query_id"] is not None for row in report["results"]
    ):
        raise ValueError("The result store requires a sanitized report")
    response = import_report(cursor, scope, report, version=report["schema_version"])
    if response != ("ACCEPTED",):
        raise ValueError("Result store rejected the report")
