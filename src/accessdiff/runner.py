"""Validate run settings and execute a suite against verified sessions."""

import logging
import re
import sys
import tomllib
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import yaml

from accessdiff.evaluation import deviation
from accessdiff.profiles import (
    ACCOUNT,
    CONNECTION_FIELDS,
    Profile,
    Profiles,
    load_profiles,
)
from accessdiff.report import DEVIATION_MESSAGES, CaseResult, RunReport, query_id
from accessdiff.session import connect_profile, verify_context
from accessdiff.suite import Case, Suite, SuiteError, load_suite, matches

QUERY_TAG = re.compile(r"[A-Za-z0-9_:.!-]+")
MAX_QUERY_TAG_LENGTH = 2000
ADMIN_ROLES = {
    "ACCOUNTADMIN",
    "GLOBALORGADMIN",
    "ORGADMIN",
    "SECURITYADMIN",
    "SYSADMIN",
    "USERADMIN",
}

type CaseObserver = Callable[[Sequence[Sequence[object]], str], None]


@dataclass(frozen=True)
class RunPlan:
    cases: list[Case]
    profiles: Profiles
    connections_file: Path | None
    tag_prefix: str


def validate_run(
    suite: Suite,
    profiles_path: Path,
    selected: str | None = None,
    connections_file: Path | None = None,
    query_tag: str | None = None,
) -> RunPlan:
    """Validate the selected cases and local configuration before connecting."""
    cases = suite.cases
    if selected is not None:
        cases = [case for case in cases if case.profile == selected]
        if not cases:
            raise SuiteError("no tests use the selected profile")
    names = {case.profile for case in cases}
    tag_prefix = "ACD5" if query_tag is None else query_tag
    if not matches(QUERY_TAG, tag_prefix) or any(
        len(tag_prefix) + len(name) + 1 > MAX_QUERY_TAG_LENGTH for name in names
    ):
        raise SuiteError("invalid query tag prefix")
    profiles = load_profiles(profiles_path)
    if not names <= profiles.keys():
        raise SuiteError("one or more required profiles are missing")
    for name in names:
        profile = profiles[name]
        if not matches(ACCOUNT, profile["account"]):
            raise SuiteError(
                "profiles need canonical uppercase organization-account identifiers"
            )
        if profile["role"].strip().upper() in ADMIN_ROLES:
            raise SuiteError("an administrative role cannot be used for a test")

    if connections_file is not None:
        connections_file = connections_file.resolve()
        connections = tomllib.loads(connections_file.read_text(encoding="utf-8"))
        for name in names:
            connection = connections.get(name)
            if not isinstance(connection, dict):
                raise SuiteError("one or more named Snowflake connections are missing")
            if any(
                connection[field] != value
                for field, value in profiles[name].items()
                if field in CONNECTION_FIELDS and field in connection
            ):
                raise SuiteError(
                    "named Snowflake connection fields must match the test profile"
                )

    return RunPlan(cases, profiles, connections_file, tag_prefix)


ERROR_MESSAGES = {
    "CONNECTION_ERROR": "connection",
    "CONTEXT_ERROR": "session context",
    "QUERY_ERROR": "query",
}
EXIT_CODES = {"PASS": 0, "FAIL": 1, "ERROR": 2}


def run_case(
    case: Case,
    profile: Profile,
    connections_file: Path | None,
    tag_prefix: str,
    include_query_ids: bool,
    *,
    observe: CaseObserver | None = None,
) -> CaseResult:
    """Verify context and evaluate one case on the same cursor."""
    failure = "CONNECTION_ERROR"
    agent = None
    sfqid = None
    try:
        with closing(
            connect_profile(case.profile, profile, connections_file, tag_prefix)
        ) as connection:
            failure = "CONTEXT_ERROR"
            with closing(connection.cursor()) as cursor:
                server = verify_context(cursor, profile)
                agent = profile["user_type"] == "SERVICE_AGENT"
                failure = "QUERY_ERROR"
                try:
                    result = cursor.execute(case.query, num_statements=1)
                except Exception as error:
                    if include_query_ids:
                        # The cursor may still point to the earlier context query.
                        sfqid = query_id(getattr(error, "sfqid", None))
                    raise
                if include_query_ids:
                    sfqid = query_id(getattr(result, "sfqid", None))
                if result.description is None or len(result.description) != 2:
                    raise ValueError("expected a ticket ID and contact result")
                rows = result.fetchall()
                difference = deviation(rows, case.contacts)
                if observe is not None:
                    observe(rows, server)
    except KeyboardInterrupt:
        return CaseResult("ERROR", "INTERRUPTED", agent, sfqid)
    except Exception:
        print(f"ERROR {case.id} — {ERROR_MESSAGES[failure]}", file=sys.stderr)
        return CaseResult("ERROR", failure, agent, sfqid)
    if difference is not None:
        print(f"FAIL {case.id} — {DEVIATION_MESSAGES[difference]}")
        return CaseResult("FAIL", difference, agent, sfqid)
    print(f"PASS {case.id}")
    return CaseResult("PASS", agent_activated=agent, query_id=sfqid)


def run(
    suite_path: Path,
    profiles_path: Path,
    selected: str | None = None,
    connections_file: Path | None = None,
    query_tag: str | None = None,
    *,
    report: RunReport | None = None,
) -> int:
    """Run the selected cases and return the suite command exit status."""
    previous_logging = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        suite = load_suite(suite_path)
        if report is not None:
            report.plan(suite, selected)
        plan = validate_run(suite, profiles_path, selected, connections_file, query_tag)

        if report is not None and not report.write():
            return 2
        if selected is not None:
            print(f"Selected profile: {selected}")
        status = 0
        for case in plan.cases:
            result = run_case(
                case,
                plan.profiles[case.profile],
                plan.connections_file,
                plan.tag_prefix,
                report is not None and report.include_query_ids,
            )
            if report is not None:
                report.results[case.id, case.profile] = result
            if result.diagnostic == "INTERRUPTED":
                raise KeyboardInterrupt
            if report is not None and not report.write():
                return 2
            status = max(status, EXIT_CODES[result.status])
        return status
    except SuiteError as error:
        print(f"ERROR configuration — {error}", file=sys.stderr)
    except (OSError, RuntimeError, ValueError, yaml.YAMLError):
        print(
            "ERROR configuration — could not read or validate the suite or profiles",
            file=sys.stderr,
        )
    except KeyboardInterrupt:
        print("ERROR run interrupted", file=sys.stderr)
        if report is not None:
            report.run_error = "INTERRUPTED"
            report.write()
        return 2
    finally:
        logging.disable(previous_logging)
    if report is not None:
        report.run_error = "CONFIGURATION_ERROR"
        report.write()
    return 2
