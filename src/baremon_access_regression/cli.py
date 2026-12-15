"""Command-line entry points for Baremon Access Regression."""

import argparse
import json
import sys
import tomllib
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

import yaml

from baremon_access_regression.compare import (
    RUN_ERRORS,
    Change,
    Comparison,
    ComparisonReport,
    compare_runs,
    read_report,
)
from baremon_access_regression.profiles import count_profiles
from baremon_access_regression.report import (
    LABEL,
    MAX_ATTEMPT,
    TOOL_REVISION,
    RunReport,
    tool_version,
)
from baremon_access_regression.runner import run, validate_run
from baremon_access_regression.suite import SuiteError, load_suite


def prepare_report(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> RunReport | None:
    options = (
        args.run_id,
        args.attempt,
        args.tool_revision,
        args.policy_revision,
        args.context_revision,
        args.report_version,
    )
    if args.report is None:
        if any(value is not None for value in options) or args.include_query_ids:
            parser.error("report metadata options require --report")
        return None
    if args.run_id is not None and not LABEL.fullmatch(args.run_id):
        parser.error("--run-id must be an identifier")
    if args.attempt is not None and not 1 <= args.attempt <= MAX_ATTEMPT:
        parser.error("--attempt must be a positive integer with at most 38 digits")
    if args.tool_revision is not None and not TOOL_REVISION.fullmatch(
        args.tool_revision
    ):
        parser.error("--tool-revision must be a full lowercase Git commit ID")
    for label, option in (
        (args.policy_revision, "--policy-revision"),
        (args.context_revision, "--context-revision"),
    ):
        if label is not None and not LABEL.fullmatch(label):
            parser.error(f"{option} must be a revision label")
    return RunReport(
        args.report,
        run_id=args.run_id or str(uuid4()),
        attempt=args.attempt or 1,
        tool_revision=args.tool_revision,
        policy_revision=args.policy_revision,
        context_revision=args.context_revision,
        include_query_ids=args.include_query_ids,
        report_version=args.report_version if args.report_version is not None else 1,
    )


def add_run_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("suite", type=Path, help="path to a versioned YAML suite")
    parser.add_argument(
        "--profiles", type=Path, required=True, help="path to a TOML profile file"
    )
    parser.add_argument("--profile", help="select one profile, for isolated CI jobs")
    parser.add_argument(
        "--connections",
        type=Path,
        help="use separately configured Snowflake connections",
    )
    parser.add_argument(
        "--query-tag", help="prefix for the Snowflake session query tag"
    )


def check_profiles(path: Path) -> int:
    try:
        count = count_profiles(path)
    except OSError:
        print("Could not read the profile file.", file=sys.stderr)
        return 2
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        print("The profile file is not valid TOML.", file=sys.stderr)
        return 2
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2

    print(f"Profile definitions checked locally: {count}")
    return 0


def validate_configuration(args: argparse.Namespace) -> int:
    try:
        suite = load_suite(args.suite)
        plan = validate_run(
            suite, args.profiles, args.profile, args.connections, args.query_tag
        )
    except SuiteError as error:
        print(f"ERROR configuration — {error}", file=sys.stderr)
        return 2
    except (OSError, RuntimeError, ValueError, yaml.YAMLError):
        print(
            "ERROR configuration — could not read or validate the suite or profiles",
            file=sys.stderr,
        )
        return 2
    except KeyboardInterrupt:
        print("ERROR validation interrupted", file=sys.stderr)
        return 2
    count = len({case.profile for case in plan.cases})
    print(f"Suite configuration validated (tests={len(plan.cases)}, profiles={count}).")
    return 0


def _attempt_details(report: ComparisonReport) -> dict[str, object]:
    return {
        "run_id": report.run_id,
        "attempt": report.attempt,
        "schema_version": report.schema_version,
        "status": report.status,
        "run_error": report.run_error,
        "started_at": report.started_at,
        "finished_at": report.finished_at,
        "data_revision": report.data_revision,
        "expectations_revision": report.expectations_revision,
        "context_revision": report.context_revision,
        "policy_revision": report.policy_revision,
        "missing_profiles": report.missing_profiles,
    }


def _print_comparison(
    baseline: ComparisonReport, candidate: ComparisonReport, result: Comparison
) -> None:
    for label, report in (("Baseline", baseline), ("Candidate", candidate)):
        print(f"{label} {report.run_id} · attempt {report.attempt} · {report.status}")
        print(
            f"  Policy {report.policy_revision or 'unknown'}"
            f" · UTC start {report.started_at or 'unknown'}"
        )
        if report.missing_profiles:
            print("  Missing profiles: " + ", ".join(report.missing_profiles))
        if report.run_error:
            print(f"  {RUN_ERRORS[report.run_error]}")
    for reason in result.differences:
        print(f"Incomparable — {reason}")
    if not result.rows:
        print("Neither attempt has a planned test to compare.")
    for row in result.rows:
        outcomes = []
        for outcome in (row.baseline, row.candidate):
            text: str = outcome.status if outcome is not None else "MISSING"
            if outcome is not None and outcome.diagnostic:
                text += f" ({outcome.diagnostic})"
            outcomes.append(text)
        print(f"{row.profile} / {row.test_id} · {row.change} · {' -> '.join(outcomes)}")
        print(f"  {row.reason}")


def diff_reports(args: argparse.Namespace) -> int:
    reports = []
    for label, path in (("baseline", args.baseline), ("candidate", args.candidate)):
        try:
            reports.append(read_report(path))
        except OSError:
            print(f"Could not read the {label} report.", file=sys.stderr)
            return 2
        except ValueError as error:
            print(f"Invalid {label} report. {error}", file=sys.stderr)
            return 2

    baseline, candidate = reports
    result = compare_runs(baseline, candidate)
    if args.format == "json":
        print(
            json.dumps(
                {
                    "baseline": _attempt_details(baseline),
                    "candidate": _attempt_details(candidate),
                    "differences": result.differences,
                    "rows": [asdict(row) for row in result.rows],
                },
                indent=2,
            )
        )
    else:
        _print_comparison(baseline, candidate, result)
    if (
        result.differences
        or any(report.status not in ("PASS", "FAIL") for report in reports)
        or any(row.change is Change.INCOMPARABLE for row in result.rows)
    ):
        return 2
    return int(any(row.change is Change.REGRESSION for row in result.rows))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="baremon-access-regression")
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {tool_version() or 'unknown'}"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser(
        "check-profiles", help="check the shape of a profile file locally"
    )
    check.add_argument("path", type=Path, help="path to a TOML profile file")
    validate = commands.add_parser(
        "validate", help="validate a suite and its run configuration locally"
    )
    add_run_arguments(validate)
    test = commands.add_parser("test", help="run a versioned suite in Snowflake")
    add_run_arguments(test)
    test.add_argument("--report", type=Path, help="write JSON to a new report file")
    test.add_argument(
        "--report-version",
        type=int,
        choices=(1, 2),
        help="JSON schema version (default: 1)",
    )
    test.add_argument(
        "--run-id", help="shared run identifier (default: a generated UUID)"
    )
    test.add_argument(
        "--attempt", type=int, help="positive run attempt number (default: 1)"
    )
    test.add_argument("--tool-revision", help="full Git commit ID of the tool in use")
    test.add_argument("--policy-revision", help="revision label of the applied policy")
    test.add_argument(
        "--context-revision",
        help="non-sensitive revision label of the profile configuration",
    )
    test.add_argument(
        "--include-query-ids",
        action="store_true",
        help="include query IDs in an internal report",
    )
    diff = commands.add_parser("diff", help="compare two sanitized run reports locally")
    diff.add_argument("baseline", type=Path, help="baseline JSON report")
    diff.add_argument("candidate", type=Path, help="candidate JSON report")
    diff.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)

    if args.command == "test":
        report = prepare_report(test, args)
        if report is not None and not report.write():
            return 2
        return run(
            args.suite,
            args.profiles,
            args.profile,
            args.connections,
            args.query_tag,
            report=report,
        )
    if args.command == "validate":
        return validate_configuration(args)
    if args.command == "diff":
        return diff_reports(args)
    return check_profiles(args.path)
