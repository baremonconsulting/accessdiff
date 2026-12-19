"""Validate run settings and execute a suite against verified sessions."""

import logging
import re
import sys
import tomllib
from collections.abc import Callable, Sequence
from contextlib import closing, suppress
from dataclasses import dataclass
from pathlib import Path

import yaml

from baremon_access_regression.diagnostics import (
    LocalDetailMode,
    print_local_details,
    validate_local_details,
)
from baremon_access_regression.evaluation import (
    RowExpectation,
    deviation,
    row_deviation,
)
from baremon_access_regression.profiles import (
    ACCOUNT,
    CONNECTION_FIELDS,
    Profile,
    Profiles,
    load_profiles,
)
from baremon_access_regression.report import (
    DEVIATION_MESSAGES,
    CaseResult,
    RunReport,
    query_id,
    runtime_versions,
)
from baremon_access_regression.session import (
    Connection,
    Cursor,
    connect_profile,
    verify_context,
)
from baremon_access_regression.suite import (
    Case,
    ExpectationCase,
    Suite,
    SuiteCase,
    SuiteError,
    load_suite,
    matches,
)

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
    cases: list[SuiteCase]
    profiles: Profiles
    connections_file: Path | None
    tag_prefix: str


def compatible_control(subject: Profile, control: Profile) -> bool:
    """Keep SQL name resolution comparable while changing session identity."""
    return (subject["account"], subject["database"], subject["schema"]) == (
        control["account"],
        control["database"],
        control["schema"],
    ) and (subject["user"], subject["role"], subject["user_type"]) != (
        control["user"],
        control["role"],
        control["user_type"],
    )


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
    controls = [
        (case.profile, case.control_profile)
        for case in cases
        if isinstance(case, ExpectationCase) and case.control_profile is not None
    ]
    names = {case.profile for case in cases} | {control for _, control in controls}
    tag_prefix = "snowflake-access-check" if query_tag is None else query_tag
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
    for subject, control in controls:
        if not compatible_control(profiles[subject], profiles[control]):
            raise SuiteError(
                "a control needs the same account, database and schema and a distinct identity"
            )

    connections_file = validate_named_connections(profiles, names, connections_file)
    return RunPlan(cases, profiles, connections_file, tag_prefix)


def validate_named_connections(
    profiles: Profiles, names: set[str], connections_file: Path | None
) -> Path | None:
    """Check that named connection overrides match their selected profiles."""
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
    return connections_file


ERROR_MESSAGES = {
    "CONNECTION_ERROR": "connection",
    "CONTEXT_ERROR": "session context",
    "QUERY_ERROR": "query",
}
EXIT_CODES = {"PASS": 0, "FAIL": 1, "ERROR": 2}


class ProfileConnections:
    """Own only the connections opened for one suite run."""

    def __init__(self, connections_file: Path | None, tag_prefix: str) -> None:
        self.connections_file = connections_file
        self.tag_prefix = tag_prefix
        self.connections: dict[str, Connection] = {}

    def get(self, name: str, profile: Profile) -> Connection:
        connection = self.connections.get(name)
        if connection is None:
            connection = connect_profile(
                name, profile, self.connections_file, self.tag_prefix
            )
            self.connections[name] = connection
        return connection

    def discard(self, name: str) -> None:
        connection = self.connections.pop(name, None)
        if connection is not None:
            # Preserve the case outcome if connector cleanup fails.
            with suppress(Exception):
                connection.close()

    def close(self) -> None:
        for name in tuple(self.connections):
            self.discard(name)


def confirmed_denial(
    error: Exception,
    case: SuiteCase,
    profile: Profile,
    control: Profile | None,
    connections: ProfileConnections,
) -> bool:
    errno = getattr(error, "errno", None)
    state = getattr(error, "sqlstate", None)
    if errno == 3001 and state == "42501":
        return True

    # Snowflake also uses 2003 for redacted errors inside secure objects.
    message = getattr(error, "raw_msg", None)
    if (
        not isinstance(case, ExpectationCase)
        or errno != 2003
        or state not in ("02000", "42S02")
        or not isinstance(message, str)
        or "does not exist or not authorized" not in message.casefold()
        or control is None
        or case.control_profile is None
        or not compatible_control(profile, control)
    ):
        return False
    try:
        connection = connections.get(case.control_profile, control)
        with closing(connection.cursor()) as cursor:
            verify_context(cursor, control)
            return bool(cursor.execute(case.query, num_statements=1).description)
    except (Exception, KeyboardInterrupt):
        connections.discard(case.control_profile)
        raise


def evaluate_result(
    case: SuiteCase,
    result: Cursor,
    server: str,
    observe: CaseObserver | None,
    *,
    detail_mode: LocalDetailMode | None = None,
) -> str | None:
    description = result.description
    if not description or (isinstance(case, Case) and len(description) != 2):
        raise ValueError("Unexpected query result metadata")
    if isinstance(case, ExpectationCase) and case.expectation == "denied":
        return "UNEXPECTED_ACCESS"
    if isinstance(case, Case):
        rows = result.fetchmany(len(case.contacts) + 1)
        difference = deviation(rows, case.contacts)
    else:
        # The denial case has already returned above.
        assert isinstance(case.expectation, RowExpectation)  # noqa: S101
        rows = result.fetchmany(len(case.expectation.rows) + 1)
        difference = row_deviation(description, rows, case.expectation)
    if observe is not None:
        observe(rows, server)
    if difference is not None and detail_mode is not None:
        print_local_details(case, description, rows, detail_mode)
    return difference


def run_case(
    case: SuiteCase,
    profile: Profile,
    connections_file: Path | None,
    tag_prefix: str,
    include_query_ids: bool,
    *,
    observe: CaseObserver | None = None,
    control: Profile | None = None,
    include_runtime: bool = False,
    connections: ProfileConnections | None = None,
    detail_mode: LocalDetailMode | None = None,
) -> CaseResult:
    """Verify context and evaluate one case on the same cursor."""
    failure = "CONNECTION_ERROR"
    agent = None
    sfqid = None
    runtime = None
    active = connections or ProfileConnections(connections_file, tag_prefix)
    validate_local_details(detail_mode, active.connections_file)
    try:
        connection = active.get(case.profile, profile)
        failure = "CONTEXT_ERROR"
        with closing(connection.cursor()) as cursor:
            server = verify_context(cursor, profile)
            agent = profile["user_type"] == "SERVICE_AGENT"
            failure = "QUERY_ERROR"
            if include_runtime:
                runtime = runtime_versions(server)
            try:
                result = cursor.execute(case.query, num_statements=1)
            except Exception as error:
                if include_query_ids:
                    # The cursor may still point to the earlier context query.
                    sfqid = query_id(getattr(error, "sfqid", None))
                if not confirmed_denial(error, case, profile, control, active):
                    raise
                difference = (
                    None
                    if isinstance(case, ExpectationCase)
                    and case.expectation == "denied"
                    else "ACCESS_DENIED"
                )
            else:
                if include_query_ids:
                    sfqid = query_id(getattr(result, "sfqid", None))
                difference = evaluate_result(
                    case, result, server, observe, detail_mode=detail_mode
                )
    except KeyboardInterrupt:
        active.discard(case.profile)
        return CaseResult("ERROR", "INTERRUPTED", agent, sfqid, runtime)
    except Exception:
        active.discard(case.profile)
        print(f"ERROR {case.id} — {ERROR_MESSAGES[failure]}", file=sys.stderr)
        return CaseResult("ERROR", failure, agent, sfqid, runtime)
    finally:
        if connections is None:
            active.close()
    if difference is not None:
        print(f"FAIL {case.id} — {DEVIATION_MESSAGES[difference]}")
        return CaseResult("FAIL", difference, agent, sfqid, runtime)
    print(f"PASS {case.id}")
    return CaseResult("PASS", agent_activated=agent, query_id=sfqid, runtime=runtime)


def run(
    suite_path: Path,
    profiles_path: Path,
    selected: str | None = None,
    connections_file: Path | None = None,
    query_tag: str | None = None,
    *,
    report: RunReport | None = None,
    detail_mode: LocalDetailMode | None = None,
) -> int:
    """Run the selected cases and return the suite command exit status."""
    previous_logging = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        validate_local_details(detail_mode, connections_file)
        suite = load_suite(suite_path)
        if report is not None:
            report.plan(suite, selected)
        plan = validate_run(suite, profiles_path, selected, connections_file, query_tag)

        if report is not None and not report.write():
            return 2
        if selected is not None:
            print(f"Selected profile: {selected}")
        status = 0
        with closing(
            ProfileConnections(plan.connections_file, plan.tag_prefix)
        ) as connections:
            for case in plan.cases:
                alias = (
                    case.control_profile if isinstance(case, ExpectationCase) else None
                )
                result = run_case(
                    case,
                    plan.profiles[case.profile],
                    plan.connections_file,
                    plan.tag_prefix,
                    report is not None and report.include_query_ids,
                    control=plan.profiles[alias] if alias is not None else None,
                    include_runtime=report is not None and report.report_version == 2,
                    connections=connections,
                    detail_mode=detail_mode,
                )
                if report is not None:
                    report.results[case.id, case.profile] = result
                if result.diagnostic == "INTERRUPTED":
                    raise KeyboardInterrupt
                if report is not None and not report.write():
                    return 2
                status = max(status, EXIT_CODES[result.status])
        if report is not None and report.report_version == 2 and not report.finish():
            return 2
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
            report.finish()
        return 2
    finally:
        logging.disable(previous_logging)
    if report is not None:
        report.run_error = "CONFIGURATION_ERROR"
        report.finish()
    return 2
