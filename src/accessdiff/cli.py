"""Command-line entry points for AccessDiff."""

import argparse
import sys
import tomllib
from pathlib import Path
from uuid import uuid4

from accessdiff.report import LABEL, TOOL_REVISION, RunReport

PROFILE_FIELDS = {
    "account",
    "user",
    "user_type",
    "role",
    "warehouse",
    "database",
    "schema",
}
USER_TYPES = {"SERVICE", "SERVICE_AGENT"}


def validate_profiles(document: dict) -> dict[str, dict[str, str]]:
    profiles = document.get("profiles")
    if (
        document.keys() != {"profiles"}
        or not isinstance(profiles, dict)
        or not profiles
    ):
        raise ValueError("Expected a non-empty profiles table.")

    for profile in profiles.values():
        if not isinstance(profile, dict) or profile.keys() != PROFILE_FIELDS:
            raise ValueError(
                "Each profile must supply exactly the documented connection fields."
            )
        if any(
            not isinstance(value, str) or not value.strip()
            for value in profile.values()
        ):
            raise ValueError("Profile fields must contain non-empty strings.")
        if profile["user_type"] not in USER_TYPES:
            raise ValueError("Profile user_type must be SERVICE or SERVICE_AGENT.")

    return profiles


def count_profiles(path: Path) -> int:
    with path.open("rb") as stream:
        return len(validate_profiles(tomllib.load(stream)))


def prepare_report(parser, args) -> RunReport | None:
    options = (
        args.run_id,
        args.attempt,
        args.tool_revision,
        args.policy_revision,
        args.context_revision,
    )
    if args.report is None:
        if any(value is not None for value in options) or args.include_query_ids:
            parser.error("report metadata options require --report")
        return None
    if args.run_id is not None and not LABEL.fullmatch(args.run_id):
        parser.error("--run-id must be an identifier")
    if args.attempt is not None and args.attempt < 1:
        parser.error("--attempt must be a positive integer")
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
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="accessdiff")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser(
        "check-profiles", help="check the shape of a profile file locally"
    )
    check.add_argument("path", type=Path, help="path to a TOML profile file")
    test = commands.add_parser("test", help="run a versioned suite in Snowflake")
    test.add_argument("suite", type=Path, help="path to a versioned YAML suite")
    test.add_argument(
        "--profiles", type=Path, required=True, help="path to a TOML profile file"
    )
    test.add_argument("--profile", help="run one profile's tests, for isolated CI jobs")
    test.add_argument(
        "--connections",
        type=Path,
        help="use separately configured Snowflake connections",
    )
    test.add_argument(
        "--query-tag", help="tag the Snowflake session for internal evidence"
    )
    test.add_argument("--report", type=Path, help="write JSON to a new report file")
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
    args = parser.parse_args(argv)

    if args.command == "test":
        report = prepare_report(test, args)
        if report is not None and not report.write():
            return 2
        try:
            from accessdiff.suite import run
        except ModuleNotFoundError as error:
            if error.name != "yaml":
                raise
            print(
                "ERROR configuration — install accessdiff[test] to run a suite",
                file=sys.stderr,
            )
            if report is not None:
                report.run_error = "CONFIGURATION_ERROR"
                report.write()
            return 2

        return run(
            args.suite,
            args.profiles,
            args.profile,
            args.connections,
            args.query_tag,
            report=report,
        )

    try:
        count = count_profiles(args.path)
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
