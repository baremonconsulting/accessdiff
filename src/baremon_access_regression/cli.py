"""Command-line entry points for Baremon Access Regression."""

import argparse
import json
import logging
import re
import sys
import tomllib
from contextlib import closing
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
from baremon_access_regression.junit import write_junit
from baremon_access_regression.profiles import (
    ACCOUNT,
    USER_TYPES,
    count_profiles,
    load_profiles,
)
from baremon_access_regression.report import (
    LABEL,
    MAX_ATTEMPT,
    TOOL_REVISION,
    TOOL_VERSION,
    RunReport,
    tool_version,
)
from baremon_access_regression.report_assembly import assemble_profiles
from baremon_access_regression.report_assembly import (
    read_report as read_archived_report,
)
from baremon_access_regression.report_storage import RESULT_SCOPE, store_report
from baremon_access_regression.runner import (
    ADMIN_ROLES,
    EXIT_CODES,
    MAX_QUERY_TAG_LENGTH,
    QUERY_TAG,
    run,
    validate_named_connections,
    validate_run,
)
from baremon_access_regression.session import connect_profile, verify_context
from baremon_access_regression.starter import create_examples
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


def init_examples(path: Path) -> int:
    try:
        create_examples(path)
    except FileExistsError:
        print("ERROR init — destination already exists", file=sys.stderr)
        return 2
    except OSError:
        print("ERROR init — could not create the example directory", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("ERROR init interrupted", file=sys.stderr)
        return 2
    print("Created synthetic starter examples.")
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


def junit_report(args: argparse.Namespace) -> int:
    try:
        status = write_junit(args.report, args.output)
    except (OSError, ValueError, RuntimeError):
        print(
            "ERROR junit — could not convert the sanitized report or write a new output file",
            file=sys.stderr,
        )
        return 2
    except KeyboardInterrupt:
        print("ERROR junit interrupted", file=sys.stderr)
        return 2
    return EXIT_CODES.get(status, 2)


def add_pipeline_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("suite", type=Path, help="trusted versioned YAML suite")
    parser.add_argument(
        "--report", type=Path, required=True, help="assembled report path"
    )
    parser.add_argument(
        "--run-id", required=True, help="expected shared run identifier"
    )
    parser.add_argument(
        "--attempt", type=int, default=1, help="expected attempt number"
    )
    parser.add_argument(
        "--tool-revision", required=True, help="expected producer Git commit ID"
    )
    parser.add_argument(
        "--tool-version", help="expected producer version (default: installed version)"
    )
    parser.add_argument("--policy-revision", help="expected applied policy revision")
    parser.add_argument(
        "--context-revision", help="expected profile configuration revision"
    )
    parser.add_argument(
        "--report-version",
        type=int,
        choices=(1, 2),
        help="expected JSON schema version (default: 1)",
    )
    parser.add_argument(
        "--profile-type",
        action="append",
        required=True,
        metavar="PROFILE=TYPE",
        help="expected SERVICE or SERVICE_AGENT type for each planned profile (repeatable)",
    )
    parser.set_defaults(include_query_ids=False)


def prepare_pipeline(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> tuple[RunReport, dict[str, bool]]:
    planned = prepare_report(parser, args)
    # Pipeline arguments require a report path.
    assert planned is not None  # noqa: S101
    if args.tool_version is not None:
        if not TOOL_VERSION.fullmatch(args.tool_version):
            raise SuiteError("invalid expected producer version")
        planned.tool_version = args.tool_version
    planned.plan(load_suite(args.suite), None)
    flags: dict[str, bool] = {}
    for assignment in args.profile_type:
        name, separator, kind = assignment.partition("=")
        if not separator or name in flags or kind not in USER_TYPES:
            raise SuiteError("profile types must be unique PROFILE=TYPE assignments")
        flags[name] = kind == "SERVICE_AGENT"
    if flags.keys() != {profile for _, profile in planned.results}:
        raise SuiteError("profile types must exactly cover the trusted suite manifest")
    return planned, flags


def merge_reports(parser: argparse.ArgumentParser, args: argparse.Namespace) -> int:
    try:
        planned, flags = prepare_pipeline(parser, args)
        artifacts: dict[str, Path] = {}
        for assignment in args.artifact:
            name, separator, directory = assignment.partition("=")
            if not separator or not directory or name not in flags or name in artifacts:
                raise SuiteError("artifacts must map each planned profile at most once")
            artifacts[name] = Path(directory)
        assembly = assemble_profiles(planned, artifacts, flags)
        if not assembly.report.write():
            return 2
        verified, digest = read_archived_report(planned, flags)
        summary = assembly.report.summary()
        if verified.summary() != summary:
            raise ValueError("assembled report changed")
        print(
            json.dumps(
                {
                    "run_id": summary["run_id"],
                    "attempt": summary["attempt"],
                    "status": summary["status"],
                    "report_sha256": digest,
                    "profile_states": assembly.profile_states,
                    "profile_sha256": assembly.profile_digests,
                },
                sort_keys=True,
            )
        )
        return EXIT_CODES.get(summary["status"], 2)
    except SuiteError as error:
        print(f"ERROR merge — {error}", file=sys.stderr)
    except (OSError, RuntimeError, ValueError, yaml.YAMLError):
        print("ERROR merge — could not assemble or verify the report", file=sys.stderr)
    except KeyboardInterrupt:
        print("ERROR merge interrupted", file=sys.stderr)
    return 2


def store_assembled_report(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> int:
    if not re.fullmatch(r"[0-9a-f]{64}", args.sha256):
        parser.error("--sha256 must be a lowercase SHA-256 digest")
    try:
        planned, flags = prepare_pipeline(parser, args)
        verified, digest = read_archived_report(
            planned, flags, expected_sha256=args.sha256
        )
        summary = verified.summary()
        profiles = load_profiles(args.writer_profiles)
        if len(profiles) != 1:
            raise SuiteError("expected exactly one dedicated writer profile")
        name, profile = next(iter(profiles.items()))
        scope = f"{profile['database']}.{profile['schema']}"
        if (
            name in flags
            or not LABEL.fullmatch(name)
            or profile["user_type"] != "SERVICE"
            or not ACCOUNT.fullmatch(profile["account"])
            or profile["role"].strip().upper() in ADMIN_ROLES
            or not RESULT_SCOPE.fullmatch(scope)
        ):
            raise SuiteError("invalid dedicated writer profile or results schema")
        tag = (
            args.query_tag
            if args.query_tag is not None
            else f"baremon-access-regression-store:{planned.run_id}:{planned.attempt}"
        )
        if (
            not QUERY_TAG.fullmatch(tag)
            or len(tag) + len(name) + 1 > MAX_QUERY_TAG_LENGTH
        ):
            raise SuiteError("invalid writer query tag prefix")
        connections = validate_named_connections(profiles, {name}, args.connections)
    except SuiteError as error:
        print(f"ERROR store — {error}", file=sys.stderr)
        return 2
    except (OSError, RuntimeError, ValueError, yaml.YAMLError):
        print(
            "ERROR store — could not validate the report or writer configuration",
            file=sys.stderr,
        )
        return 2
    except KeyboardInterrupt:
        print("ERROR store interrupted", file=sys.stderr)
        return 2

    previous_logging = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    phase = "writer connection"
    try:
        with closing(
            connect_profile(
                name, profile, connections, tag, paramstyle="qmark", autocommit=True
            )
        ) as connection:
            phase = "writer session context"
            with closing(connection.cursor()) as cursor:
                verify_context(cursor, profile)
                phase = "report import"
                store_report(cursor, scope, summary)
                phase = "writer cleanup"
    except (Exception, KeyboardInterrupt):
        print(f"ERROR store — {phase}", file=sys.stderr)
        return 2
    finally:
        logging.disable(previous_logging)
    print(
        json.dumps(
            {
                "run_id": summary["run_id"],
                "attempt": summary["attempt"],
                "status": summary["status"],
                "report_sha256": digest,
                "stored": True,
            },
            sort_keys=True,
        )
    )
    return EXIT_CODES.get(summary["status"], 2)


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
    initialize = commands.add_parser(
        "init", help="create a new directory with bundled synthetic examples"
    )
    initialize.add_argument("path", type=Path, help="new example directory")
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
    test.add_argument(
        "--local-details",
        choices=("keys", "values"),
        help="private local mismatch details (keys, or keys and explicit compared values)",
    )
    diff = commands.add_parser("diff", help="compare two sanitized run reports locally")
    diff.add_argument("baseline", type=Path, help="baseline JSON report")
    diff.add_argument("candidate", type=Path, help="candidate JSON report")
    diff.add_argument("--format", choices=("text", "json"), default="text")
    junit = commands.add_parser(
        "junit", help="convert a sanitized run report to JUnit XML"
    )
    junit.add_argument("report", type=Path, help="sanitized JSON report")
    junit.add_argument("--output", type=Path, required=True, help="new JUnit XML file")
    merge = commands.add_parser(
        "merge", help="assemble sanitized profile reports locally"
    )
    add_pipeline_arguments(merge)
    merge.add_argument(
        "--artifact",
        action="append",
        default=[],
        metavar="PROFILE=DIRECTORY",
        help="profile report and exit-status directory (repeatable)",
    )
    store = commands.add_parser(
        "store", help="validate and import an assembled sanitized report"
    )
    add_pipeline_arguments(store)
    store.add_argument(
        "--sha256", required=True, help="SHA-256 emitted by the trusted merge job"
    )
    store.add_argument(
        "--writer-profiles",
        type=Path,
        required=True,
        help="TOML file with exactly one dedicated writer profile",
    )
    store.add_argument(
        "--connections",
        type=Path,
        help="separately configured named Snowflake connection file",
    )
    store.add_argument(
        "--query-tag", help="prefix for the verified writer session query tag"
    )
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
            detail_mode=args.local_details,
        )
    if args.command == "validate":
        return validate_configuration(args)
    if args.command == "diff":
        return diff_reports(args)
    if args.command == "junit":
        return junit_report(args)
    if args.command == "merge":
        return merge_reports(merge, args)
    if args.command == "store":
        return store_assembled_report(store, args)
    if args.command == "init":
        return init_examples(args.path)
    return check_profiles(args.path)
