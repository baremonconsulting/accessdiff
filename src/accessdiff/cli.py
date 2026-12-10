"""Command-line entry points for AccessDiff."""

import argparse
import sys
import tomllib
from pathlib import Path

PROFILE_FIELDS = {"account", "user", "user_type", "role", "warehouse", "database", "schema"}
USER_TYPES = {"SERVICE", "SERVICE_AGENT"}


def validate_profiles(document: dict) -> dict[str, dict[str, str]]:
    profiles = document.get("profiles")
    if document.keys() != {"profiles"} or not isinstance(profiles, dict) or not profiles:
        raise ValueError("Expected a non-empty profiles table.")

    for profile in profiles.values():
        if not isinstance(profile, dict) or profile.keys() != PROFILE_FIELDS:
            raise ValueError("Each profile must supply exactly the documented connection fields.")
        if any(not isinstance(value, str) or not value.strip() for value in profile.values()):
            raise ValueError("Profile fields must contain non-empty strings.")
        if profile["user_type"] not in USER_TYPES:
            raise ValueError("Profile user_type must be SERVICE or SERVICE_AGENT.")

    return profiles


def count_profiles(path: Path) -> int:
    with path.open("rb") as stream:
        return len(validate_profiles(tomllib.load(stream)))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="accessdiff")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check-profiles", help="check the shape of a profile file locally")
    check.add_argument("path", type=Path, help="path to a TOML profile file")
    test = commands.add_parser("test", help="run a versioned suite in Snowflake")
    test.add_argument("suite", type=Path, help="path to a versioned YAML suite")
    test.add_argument("--profiles", type=Path, required=True, help="path to a TOML profile file")
    test.add_argument("--profile", help="run one profile's tests, for isolated CI jobs")
    test.add_argument("--connections", type=Path, help="use separately configured Snowflake connections")
    test.add_argument("--query-tag", help="tag the Snowflake session for internal evidence")
    args = parser.parse_args(argv)

    if args.command == "test":
        try:
            from accessdiff.suite import run
        except ModuleNotFoundError as error:
            if error.name != "yaml":
                raise
            print("ERROR configuration — install accessdiff[test] to run a suite", file=sys.stderr)
            return 2

        return run(args.suite, args.profiles, args.profile, args.connections, args.query_tag)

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
