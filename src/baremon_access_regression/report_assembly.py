"""Validate archived reports and assemble a planned run from profile artifacts."""

import json
from collections.abc import Mapping
from copy import copy
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any, cast

from baremon_access_regression.report import (
    DEVIATION_MESSAGES,
    MAX_ATTEMPT,
    CaseResult,
    RunReport,
    RuntimeVersions,
    valid_runtime,
    valid_timestamp,
)
from baremon_access_regression.runner import EXIT_CODES

REPORT_NAME = "report.json"
EXIT_NAME = "exit-code.txt"
MAX_REPORT_BYTES = 1024 * 1024


@dataclass(frozen=True)
class Assembly:
    report: RunReport
    profile_states: dict[str, str]
    profile_digests: dict[str, str]


def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Repeated report field")
    return result


def _read_bytes(path: Path) -> bytes:
    with path.open("rb") as source:
        payload = source.read(MAX_REPORT_BYTES + 1)
    if len(payload) > MAX_REPORT_BYTES:
        raise ValueError("Report exceeds the size limit")
    return payload


def report_digest(path: Path) -> str:
    return sha256(_read_bytes(path)).hexdigest()


def _read_case(item: dict[str, Any], report_version: int) -> CaseResult:
    status, diagnostic, context = item["status"], item["diagnostic"], item["context"]
    agent = None
    if context is not None:
        agent = context["agent_activated"]
        if (
            type(agent) is not bool
            or context["verified"] is not True
            or context["secondary_roles_disabled"] is not True
        ):
            raise ValueError("Invalid verified context")
    if status == "PASS":
        valid = diagnostic is None and agent is not None
    elif status == "NOT_RUN":
        valid = diagnostic is None and agent is None
    elif status == "FAIL":
        valid = diagnostic in DEVIATION_MESSAGES and agent is not None
    elif status == "ERROR":
        valid = (
            (diagnostic in ("CONNECTION_ERROR", "CONTEXT_ERROR") and agent is None)
            or (diagnostic == "QUERY_ERROR" and agent is not None)
            or diagnostic == "INTERRUPTED"
        )
    else:
        valid = False
    runtime = None
    if report_version == 2:
        value = item.get("runtime")
        if (value is None) != (context is None) or (
            value is not None and not valid_runtime(value)
        ):
            raise ValueError("Invalid verified runtime")
        runtime = cast(RuntimeVersions | None, value)
    result = CaseResult(status, diagnostic, agent, runtime=runtime)
    summary = result.summary_v2 if report_version == 2 else result.summary
    if not valid or item != summary(
        item["test_id"], item["profile"], include_query_ids=False
    ):
        raise ValueError("Unexpected report fields or outcome")
    return result


def read_report(
    expected: RunReport,
    agent_flags: Mapping[str, bool],
    *,
    expected_sha256: str | None = None,
) -> tuple[RunReport, str]:
    """Check a sanitized archive against its authorized manifest and file hash."""
    payload = _read_bytes(expected.path)
    digest = sha256(payload).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256:
        raise ValueError("The archived report differs from the assembled report")
    report = json.loads(payload.decode("utf-8"), object_pairs_hook=unique_object)
    validated = copy(expected)
    try:
        if (
            type(report["schema_version"]) is not int
            or report["schema_version"] != expected.report_version
            or type(report["attempt"]) is not int
            or not 1 <= report["attempt"] <= MAX_ATTEMPT
        ):
            raise ValueError("Invalid report version or attempt")
        if type(report["complete"]) is not bool or report["run_error"] not in (
            None,
            "INTERRUPTED",
            "CONFIGURATION_ERROR",
        ):
            raise ValueError("Invalid report completion or error")
        results = {}
        for case in report["results"]:
            key = (case["test_id"], case["profile"])
            if key not in expected.results or key in results:
                raise ValueError("Unknown or repeated test identity")
            result = _read_case(case, expected.report_version)
            if (
                result.agent_activated is not None
                and result.agent_activated is not agent_flags.get(key[1])
            ):
                raise ValueError("Report context does not match the authorized profile")
            if (
                expected.selected_profile not in (None, key[1])
                and result.status != "NOT_RUN"
            ):
                raise ValueError("Report includes tests from an unselected profile")
            if (
                result.diagnostic == "INTERRUPTED"
                and report["run_error"] != "INTERRUPTED"
            ):
                raise ValueError("Missing interruption status")
            results[key] = result
        if results.keys() != expected.results.keys():
            raise ValueError("Incomplete test manifest")
        if expected.report_version == 2:
            started, finished = report["started_at"], report["finished_at"]
            if (
                (started is not None and not valid_timestamp(started))
                or (
                    finished is not None
                    and (
                        not valid_timestamp(finished)
                        or started is None
                        or finished < started
                    )
                )
                or (
                    started is None
                    and any(result.status != "NOT_RUN" for result in results.values())
                )
            ):
                raise ValueError("Invalid attempt timestamps")
            validated.started_at, validated.finished_at = started, finished
        validated.results = {key: results[key] for key in expected.results}
        validated.run_error = report["run_error"]
        # Compare closed provenance and manifest fields as well as derived outcomes.
        report["results"].sort(key=lambda case: (case["profile"], case["test_id"]))
        profiles = report["required_profiles"]
        if not isinstance(profiles, list):
            raise ValueError("Malformed profile manifest")
        report["required_profiles"] = sorted(profiles)
        canonical = validated.summary()
        canonical["results"].sort(key=lambda case: (case["profile"], case["test_id"]))
        if report != canonical:
            raise ValueError("Report does not match the authorized run")
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError("Malformed report") from error
    return validated, digest


def _profile_completion(report: RunReport, profile: str, marker: Path) -> str | None:
    states = {
        result.status for key, result in report.results.items() if key[1] == profile
    }
    try:
        with marker.open(encoding="ascii") as stream:
            marker_text = stream.read(3)
    except FileNotFoundError:
        return "INTERRUPTED"
    error = report.run_error
    expected_exit = (
        2 if error or "NOT_RUN" in states else max(EXIT_CODES[s] for s in states)
    )
    if marker_text != f"{expected_exit}\n":
        return "CONFIGURATION_ERROR"
    if "NOT_RUN" in states and error is None:
        return "INTERRUPTED"
    return error


def assemble_profiles(
    planned: RunReport,
    artifacts: Mapping[str, Path],
    agent_flags: Mapping[str, bool],
) -> Assembly:
    """Combine the authorized profile directories and retain all planned tests."""
    profiles = {profile for _, profile in planned.results}
    if planned.selected_profile is not None or not artifacts.keys() <= profiles:
        raise ValueError(
            "Assembly requires an unselected plan and its profile artifacts"
        )
    if not profiles <= agent_flags.keys():
        raise ValueError("The expected context is missing for a planned profile")

    combined = copy(planned)
    combined.results = {key: CaseResult("NOT_RUN") for key in planned.results}
    profile_states = dict.fromkeys(sorted(profiles), "MISSING_REPORT")
    profile_digests = {}
    errors = set()
    start_times, finish_times = [], []
    for profile in profile_states:
        directory = artifacts.get(profile)
        if directory is None:
            continue
        expected = copy(planned)
        expected.path = directory / REPORT_NAME
        expected.selected_profile = profile
        try:
            shard, digest = read_report(expected, agent_flags)
        except FileNotFoundError:
            continue
        except (OSError, ValueError, RecursionError):
            profile_states[profile] = "INVALID_REPORT"
            errors.add("CONFIGURATION_ERROR")
            continue
        try:
            problem = _profile_completion(shard, profile, directory / EXIT_NAME)
        except (OSError, ValueError):
            problem = "CONFIGURATION_ERROR"
        if problem is not None:
            errors.add(problem)
        profile_states[profile] = problem or "RECEIVED"
        profile_digests[profile] = digest
        combined.results.update(
            (key, result) for key, result in shard.results.items() if key[1] == profile
        )
        if shard.started_at is not None:
            start_times.append(shard.started_at)
        if shard.finished_at is not None:
            finish_times.append(shard.finished_at)
    # A retained interrupted case must agree with the run-level diagnostic.
    # The profile states still record any independent configuration errors.
    if any(result.diagnostic == "INTERRUPTED" for result in combined.results.values()):
        combined.run_error = "INTERRUPTED"
    else:
        combined.run_error = next(
            (
                error
                for error in ("CONFIGURATION_ERROR", "INTERRUPTED")
                if error in errors
            ),
            None,
        )
    if combined.report_version == 2:
        combined.started_at = min(start_times, default=None)
        combined.finished_at = (
            max(finish_times, default=None)
            if len(finish_times) == len(profiles)
            else None
        )
    return Assembly(combined, profile_states, profile_digests)
