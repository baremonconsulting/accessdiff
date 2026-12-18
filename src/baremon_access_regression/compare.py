"""Compare sanitized Baremon Access Regression reports in either a CLI or a viewer."""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from baremon_access_regression.report import (
    DEVIATION_MESSAGES,
    LABEL,
    MAX_ATTEMPT,
    TOOL_REVISION,
    TOOL_VERSION,
    CaseSummary,
    CaseSummaryV2,
    RunSummary,
    RunSummaryV2,
    complete_status,
    valid_runtime,
    valid_timestamp,
)

CaseStatus = Literal["PASS", "FAIL", "ERROR", "NOT_RUN"]
RunStatus = Literal["PASS", "FAIL", "ERROR", "INCOMPLETE"]
IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9_-]*")
RUN_ERRORS = {
    "CONFIGURATION_ERROR": "The run could not complete its configuration.",
    "INTERRUPTED": "The run was interrupted before completion.",
}


@dataclass(frozen=True)
class CaseOutcome:
    status: CaseStatus
    diagnostic: str | None
    agent_activated: bool | None


@dataclass(frozen=True)
class ComparisonReport:
    run_id: str
    attempt: int
    status: RunStatus
    run_error: str | None
    data_revision: str | None
    expectations_revision: str | None
    policy_revision: str | None
    context_revision: str | None
    required_profiles: frozenset[str]
    outcomes: Mapping[tuple[str, str], CaseOutcome]
    schema_version: int | None = 1
    started_at: str | None = None
    finished_at: str | None = None
    reported_profiles: frozenset[str] | None = None

    @property
    def missing_profiles(self) -> tuple[str, ...]:
        """Required profiles without evidence of a submission."""
        reported = self.reported_profiles
        if reported is None:
            reported = frozenset(
                key[0]
                for key, result in self.outcomes.items()
                if result.status != "NOT_RUN"
            )
        return tuple(sorted(self.required_profiles - reported))


# Keep the original name available to callers of read_report_v1.
ReportV1 = ComparisonReport


class Change(StrEnum):
    REGRESSION = "Regression"
    FIXED = "Fixed"
    UNCHANGED = "Unchanged"
    STILL_FAILING = "Still failing"
    ERROR = "Execution error"
    INCOMPLETE = "Incomplete"
    COVERAGE = "Coverage change"
    INCOMPARABLE = "Incomparable"


@dataclass(frozen=True)
class TestComparison:
    profile: str
    test_id: str
    baseline: CaseOutcome | None
    candidate: CaseOutcome | None
    change: Change
    reason: str


@dataclass(frozen=True)
class Comparison:
    rows: tuple[TestComparison, ...]
    differences: tuple[str, ...]


# JSON fields are validated here before constructing typed summaries.
def _read_outcome(item: dict[str, Any], version: int) -> CaseOutcome:
    expected = (
        CaseSummary.__required_keys__
        if version == 1
        else CaseSummaryV2.__required_keys__
    )
    if item.keys() != expected:
        raise ValueError("Unexpected test outcome fields.")
    context = item["context"]
    agent = None
    if context is not None:
        if (
            not isinstance(context, dict)
            or context.keys()
            != {"verified", "secondary_roles_disabled", "agent_activated"}
            or context["verified"] is not True
            or context["secondary_roles_disabled"] is not True
            or type(context["agent_activated"]) is not bool
        ):
            raise ValueError("Invalid verified session context.")
        agent = context["agent_activated"]
    if version == 2:
        runtime = item["runtime"]
        if (runtime is None) != (context is None) or (
            runtime is not None and not valid_runtime(runtime)
        ):
            raise ValueError("Invalid verified runtime.")

    status, diagnostic = item["status"], item["diagnostic"]
    match status:
        case "PASS":
            valid = agent is not None and diagnostic is None
        case "FAIL":
            valid = agent is not None and diagnostic in DEVIATION_MESSAGES
        case "ERROR":
            valid = (
                diagnostic == "INTERRUPTED"
                or (agent is not None and diagnostic == "QUERY_ERROR")
                or (
                    agent is None
                    and diagnostic in ("CONNECTION_ERROR", "CONTEXT_ERROR")
                )
            )
        case "NOT_RUN":
            valid = agent is None and diagnostic is None
        case _:
            valid = False
    if not valid or item["query_id"] is not None:
        raise ValueError("Invalid test outcome in a sanitized report.")
    return CaseOutcome(status, diagnostic, agent)


def _read_summary(
    report: dict[str, Any], expected_version: int | None
) -> ComparisonReport:
    version = report["schema_version"]
    if (
        type(version) is not int
        or version not in (1, 2)
        or expected_version not in (None, version)
        or report["visibility"] != "sanitized"
    ):
        versions = "V1" if expected_version == 1 else "V1 or V2"
        raise ValueError(
            f"Expected a sanitized Baremon Access Regression {versions} report."
        )
    expected = (
        RunSummary.__required_keys__ if version == 1 else RunSummaryV2.__required_keys__
    )
    if report.keys() != expected:
        raise ValueError("Unexpected report fields.")
    run_id, attempt = report["run_id"], report["attempt"]
    if (
        not LABEL.fullmatch(run_id)
        or type(attempt) is not int
        or not 1 <= attempt <= MAX_ATTEMPT
    ):
        raise ValueError("Invalid run identity.")

    tool = report["tool"]
    if not isinstance(tool, dict) or tool.keys() != {"version", "revision"}:
        raise ValueError("Unexpected tool fields.")
    for field, pattern in (("version", TOOL_VERSION), ("revision", TOOL_REVISION)):
        if tool[field] is not None and not pattern.fullmatch(tool[field]):
            raise ValueError("Invalid tool version or revision.")

    revisions = report["revisions"]
    if not isinstance(revisions, dict) or revisions.keys() != {
        "data",
        "expectations",
        "baseline_policy",
        "policy",
        "context",
    }:
        raise ValueError("Unexpected revision fields.")
    if any(
        value is not None and not LABEL.fullmatch(value) for value in revisions.values()
    ):
        raise ValueError("Invalid revision label.")

    profiles = report["required_profiles"]
    if not isinstance(profiles, list) or not all(
        IDENTIFIER.fullmatch(profile) for profile in profiles
    ):
        raise ValueError("Invalid required profiles.")
    required_profiles = frozenset(profiles)
    if len(required_profiles) != len(profiles):
        raise ValueError("Repeated required profile.")
    selected = report["selected_profile"]
    if selected is not None and selected not in required_profiles:
        raise ValueError("Selected profile is absent from the test manifest.")

    results = report["results"]
    if not isinstance(results, list):
        raise ValueError("Expected a list of test outcomes.")
    outcomes = {}
    for item in results:
        profile, test_id = item["profile"], item["test_id"]
        key = (profile, test_id)
        if (
            not IDENTIFIER.fullmatch(profile)
            or profile not in required_profiles
            or not IDENTIFIER.fullmatch(test_id)
            or key in outcomes
        ):
            raise ValueError("Invalid or repeated test identity.")
        outcome = _read_outcome(item, version)
        if selected not in (None, profile) and outcome.status != "NOT_RUN":
            raise ValueError("Test ran outside the selected profile.")
        outcomes[key] = outcome

    status, run_error = report["status"], report["run_error"]
    states = {outcome.status for outcome in outcomes.values()}
    if {key[0] for key in outcomes} != required_profiles:
        raise ValueError("Required profiles disagree with the test manifest.")
    complete = bool(outcomes) and "NOT_RUN" not in states and run_error is None
    expected_status = complete_status(states) if complete else "INCOMPLETE"
    if outcomes and any(
        revisions[field] is None
        for field in ("data", "expectations", "baseline_policy")
    ):
        raise ValueError(
            "Planned tests require data, expectations and baseline policy revisions."
        )
    if run_error is not None and run_error not in RUN_ERRORS:
        raise ValueError("Unknown run error.")
    if report["complete"] is not complete or status != expected_status:
        raise ValueError("Run status disagrees with the available results.")
    if (
        any(outcome.diagnostic == "INTERRUPTED" for outcome in outcomes.values())
        and run_error != "INTERRUPTED"
    ):
        raise ValueError("Interrupted test requires an interrupted run.")

    started_at, finished_at = report.get("started_at"), report.get("finished_at")
    if (
        (started_at is not None and not valid_timestamp(started_at))
        or (
            finished_at is not None
            and (
                not valid_timestamp(finished_at)
                or started_at is None
                or finished_at < started_at
            )
        )
        or (version == 2 and started_at is None and states - {"NOT_RUN"})
    ):
        raise ValueError("Invalid attempt timestamps.")

    return ComparisonReport(
        run_id,
        attempt,
        status,
        run_error,
        revisions["data"],
        revisions["expectations"],
        revisions["policy"],
        revisions["context"],
        required_profiles,
        outcomes,
        schema_version=version,
        started_at=started_at,
        finished_at=finished_at,
    )


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Repeated report field.")
    return result


def _read_file(path: Path, expected_version: int | None) -> ComparisonReport:
    try:
        with path.open(encoding="utf-8") as source:
            text = source.read(1024 * 1024 + 1)
        if len(text) > 1024 * 1024:
            raise ValueError("Report exceeds the size limit.")
        return _read_summary(
            json.loads(text, object_pairs_hook=_unique_object), expected_version
        )
    except (
        KeyError,
        TypeError,
        RecursionError,
        UnicodeError,
        json.JSONDecodeError,
    ) as error:
        raise ValueError("Malformed Baremon Access Regression report.") from error


def read_report(path: Path) -> ComparisonReport:
    """Load the comparison fields of a sanitized V1 or V2 report."""
    return _read_file(path, None)


def read_report_v1(path: Path) -> ReportV1:
    """Load the comparison fields of a sanitized V1 report."""
    return _read_file(path, 1)


def _differences(
    baseline: ComparisonReport, candidate: ComparisonReport
) -> tuple[str, ...]:
    reasons = []
    for field, before, after in (
        ("Data", baseline.data_revision, candidate.data_revision),
        (
            "Expectations",
            baseline.expectations_revision,
            candidate.expectations_revision,
        ),
        ("Profile context", baseline.context_revision, candidate.context_revision),
    ):
        if before is None or after is None:
            reasons.append(f"{field} revision is unknown.")
        elif before != after:
            reasons.append(f"{field} revision differs.")
    if baseline.required_profiles != candidate.required_profiles:
        reasons.append("Required profiles differ.")
    if baseline.outcomes.keys() != candidate.outcomes.keys():
        reasons.append("The planned test sets differ.")
    return tuple(reasons)


def _describe(
    before: CaseOutcome | None,
    after: CaseOutcome | None,
    differences: tuple[str, ...],
) -> tuple[Change, str]:
    if before is None:
        return Change.COVERAGE, "This test is absent from the baseline manifest."
    if after is None:
        return Change.COVERAGE, "This test is absent from the candidate manifest."
    if "ERROR" in (before.status, after.status):
        return Change.ERROR, "At least one execution did not produce a measured result."
    if "NOT_RUN" in (before.status, after.status):
        return Change.INCOMPLETE, "At least one attempt has no result for this test."
    if before.agent_activated is None or after.agent_activated is None:
        return (
            Change.INCOMPARABLE,
            "At least one session context could not be verified.",
        )
    if before.agent_activated != after.agent_activated:
        return Change.INCOMPARABLE, "The verified agent flag differs."
    if differences:
        return Change.INCOMPARABLE, "The runs do not share comparable inputs."
    if before.status == "PASS" and after.status == "FAIL":
        return (
            Change.REGRESSION,
            "The candidate missed an expectation met by the baseline.",
        )
    if before.status == "FAIL" and after.status == "PASS":
        return Change.FIXED, "The candidate met an expectation missed by the baseline."
    if before.status == after.status == "FAIL":
        return (
            Change.STILL_FAILING,
            "Both attempts missed an expectation. Review each diagnostic.",
        )
    return Change.UNCHANGED, "Both attempts met the expectation."


def compare_runs(baseline: ComparisonReport, candidate: ComparisonReport) -> Comparison:
    """Pair results by profile and test ID. Allow a policy revision change."""
    differences = _differences(baseline, candidate)
    rows = []
    for profile, test_id in sorted(
        baseline.outcomes.keys() | candidate.outcomes.keys()
    ):
        key = (profile, test_id)
        before, after = baseline.outcomes.get(key), candidate.outcomes.get(key)
        change, reason = _describe(before, after, differences)
        rows.append(TestComparison(profile, test_id, before, after, change, reason))
    return Comparison(tuple(rows), differences)
