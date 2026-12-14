"""Shared synthetic inputs for the report readers, schemas and result store."""

import json
from collections.abc import Iterator
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

DIRECTORY = Path(__file__).resolve().parent
REPORT_VERSIONS = (1, 2)
EXAMPLE_NAMES = ("pass", "fail", "error", "incomplete", "incomparable")
SYNTHETIC_QUERY_ID = "00000000-0000-0000-0000-000000000001"


@dataclass(frozen=True)
class Example:
    name: str
    version: int
    report: dict
    schema_valid: bool = True
    accepted: bool = True


def examples(version: int) -> Iterator[Example]:
    directory = DIRECTORY if version == 1 else DIRECTORY / "v2"
    reports = {
        name: json.loads((directory / f"{name}.json").read_text(encoding="utf-8"))
        for name in EXAMPLE_NAMES
    }
    for name, report in reports.items():
        yield Example(name, version, deepcopy(report))

    passing = reports["pass"]
    duplicate = deepcopy(passing)
    repeated = deepcopy(duplicate["results"][0])
    # A different outcome record can still have the same planned test identity.
    repeated["context"]["agent_activated"] = not repeated["context"]["agent_activated"]
    duplicate["results"].append(repeated)
    yield Example("duplicate-test", version, duplicate, accepted=False)

    missing = deepcopy(reports["incomplete"])
    missing["results"] = [
        row for row in missing["results"] if row["profile"] != "b_service"
    ]
    yield Example("missing-planned-profile", version, missing, accepted=False)

    yield Example(
        "unknown-version",
        version,
        {**passing, "schema_version": 99},
        schema_valid=False,
        accepted=False,
    )
    yield Example(
        "oversized-attempt",
        version,
        {**passing, "attempt": 10**38},
        schema_valid=False,
        accepted=False,
    )
    yield Example(
        "non-integer-attempt", version, {**passing, "attempt": 2.0}, accepted=False
    )

    raw = deepcopy(passing)
    raw["results"][0]["source_value"] = "synthetic-only"
    yield Example(
        "unexpected-source-field", version, raw, schema_valid=False, accepted=False
    )

    raw_context = deepcopy(passing)
    raw_context["results"][0]["context"]["source_value"] = "synthetic-only"
    yield Example(
        "unexpected-context-field",
        version,
        raw_context,
        schema_valid=False,
        accepted=False,
    )

    has_query_id = deepcopy(passing)
    has_query_id["results"][0]["query_id"] = SYNTHETIC_QUERY_ID
    yield Example(
        "query-id-in-sanitized-report",
        version,
        has_query_id,
        schema_valid=False,
        accepted=False,
    )
    yield Example(
        "internal-report",
        version,
        {**has_query_id, "visibility": "internal"},
        accepted=False,
    )

    wrong_tool = {**passing, "tool": {**passing["tool"], "version": "synthetic value"}}
    yield Example(
        "invalid-tool-version", version, wrong_tool, schema_valid=False, accepted=False
    )
    yield Example(
        "tests-outside-selection",
        version,
        {**passing, "selected_profile": "a_agent"},
        accepted=False,
    )

    if version == 2:
        reversed_times = {
            **passing,
            "started_at": passing["finished_at"],
            "finished_at": passing["started_at"],
        }
        yield Example("reversed-attempt-times", version, reversed_times, accepted=False)

        unattested = deepcopy(reports["incomplete"])
        unattested["results"][0]["runtime"] = deepcopy(passing["results"][0]["runtime"])
        yield Example(
            "runtime-without-context",
            version,
            unattested,
            schema_valid=False,
            accepted=False,
        )


def scoped_examples(run_id: str) -> Iterator[Example]:
    """Use a separate, predictable storage identity for each contract case."""
    for version in REPORT_VERSIONS:
        for case in examples(version):
            case.report["run_id"] = f"{run_id}-contract-v{version}-{case.name}"
            yield case
