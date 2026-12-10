"""Run a versioned suite against verified Snowflake sessions."""

import logging
import re
import sys
import tomllib
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import yaml

from accessdiff import pilot
from accessdiff.cli import validate_profiles

IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9_-]*")
REVISION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
ACCOUNT = re.compile(r"[A-Z0-9_]+-[A-Z0-9_]+")
QUERY_TAG = re.compile(r"[A-Za-z0-9_:.!-]+")
QUERY_START = re.compile(r"(?:\s+|--[^\n]*|/\*.*?\*/)*+(?:SELECT|WITH)\b", re.IGNORECASE | re.DOTALL)
ADMIN_ROLES = {
    "ACCOUNTADMIN", "GLOBALORGADMIN", "ORGADMIN", "SECURITYADMIN", "SYSADMIN", "USERADMIN",
}
MAX_QUERY_TAG_LENGTH = 2000
CONNECTION_FIELDS = ("account", "user", "role", "warehouse", "database", "schema")


class SuiteError(ValueError):
    """Report a configuration failure without echoing configuration data."""


class SuiteLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        self.flatten_mapping(node)
        mapping = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in mapping:
                raise SuiteError("YAML mapping keys must be unique strings")
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


@dataclass(frozen=True)
class Case:
    id: str
    profile: str
    query: str
    contacts: dict[str, str]


def matches(pattern, value) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def exact_mapping(value, keys) -> bool:
    return isinstance(value, dict) and value.keys() == keys


def unique_strings(values) -> bool:
    return (
        isinstance(values, list)
        and all(isinstance(value, str) and value.strip() for value in values)
        and len(set(values)) == len(values)
    )


def load_query(root: Path, name, queries: dict[Path, str]) -> str:
    if not isinstance(name, str) or not name.strip() or Path(name).is_absolute():
        raise SuiteError("queries must point to relative SQL files")
    path = (root / name).resolve()
    if not path.is_relative_to(root) or path.suffix.lower() != ".sql" or not path.is_file():
        raise SuiteError("a query is missing or outside the suite directory")
    if path not in queries:
        query = path.read_text(encoding="utf-8-sig")
        if not QUERY_START.match(query):
            raise SuiteError("each query must start with a read statement")
        queries[path] = query
    return queries[path]


def load_suite(path: Path) -> list[Case]:
    path = path.resolve()
    document = yaml.load(path.read_text(encoding="utf-8-sig"), Loader=SuiteLoader)
    required = {"schema_version", "revisions", "tests"}
    if (
        not isinstance(document, dict)
        or not required <= document.keys() <= required | {"controlled_regression", "required_profiles"}
        or type(document["schema_version"]) is not int
        or document["schema_version"] != 1
    ):
        raise SuiteError("expected a schema version 1 YAML suite")
    revisions = document["revisions"]
    if not exact_mapping(revisions, {"data", "expectations", "baseline_policy"}) or not all(
        matches(REVISION, value) for value in revisions.values()
    ):
        raise SuiteError("the suite needs valid data, expectations and policy revisions")
    if not isinstance(document["tests"], list) or not document["tests"]:
        raise SuiteError("the suite needs at least one test")

    cases = []
    identifiers = set()
    queries = {}
    for test in document["tests"]:
        if not exact_mapping(test, {"id", "profile", "query", "expect"}):
            raise SuiteError("each test needs an ID, profile, query and expectation")
        name, profile = test["id"], test["profile"]
        if not matches(IDENTIFIER, name) or name in identifiers:
            raise SuiteError("test IDs must be valid and unique")
        if not matches(IDENTIFIER, profile):
            raise SuiteError("each test needs a valid profile alias")
        expected = test["expect"]
        if not exact_mapping(expected, {"count", "ticket_ids", "contacts"}):
            raise SuiteError("each expectation needs a count, ticket IDs and contacts")
        count, tickets, contacts = expected["count"], expected["ticket_ids"], expected["contacts"]
        if type(count) is not int or not unique_strings(tickets) or count != len(tickets):
            raise SuiteError("expected count and unique ticket IDs must agree")
        if not exact_mapping(contacts, set(tickets)) or not all(
            isinstance(value, str) and value for value in contacts.values()
        ):
            raise SuiteError("each expected ticket needs an exact contact value")
        cases.append(Case(name, profile, load_query(path.parent, test["query"], queries), contacts))
        identifiers.add(name)

    profiles = {case.profile for case in cases}
    if "required_profiles" in document:
        named = document["required_profiles"]
        if not unique_strings(named) or set(named) != profiles:
            raise SuiteError("required profiles and profiles covered by tests must agree")
    if "controlled_regression" in document:
        regression = document["controlled_regression"]
        if not exact_mapping(regression, {"policy", "missing_ticket", "affected_profiles"}):
            raise SuiteError("invalid controlled regression metadata")
        policy, ticket, affected = regression["policy"], regression["missing_ticket"], regression["affected_profiles"]
        if (
            not matches(REVISION, policy) or policy == revisions["baseline_policy"]
            or not isinstance(ticket, str) or not ticket.strip()
            or not unique_strings(affected) or not affected
            or set(affected) != {case.profile for case in cases if ticket in case.contacts}
        ):
            raise SuiteError("controlled regression metadata differs from suite expectations")
    return cases


def load_profiles(path: Path, required: set[str]) -> dict[str, dict[str, str]]:
    profiles = validate_profiles(tomllib.loads(path.read_text(encoding="utf-8")))
    if not required <= profiles.keys():
        raise SuiteError("one or more required profiles are missing")
    for name in required:
        if not matches(ACCOUNT, profiles[name]["account"]):
            raise SuiteError("profiles need canonical uppercase organization-account identifiers")
        if profiles[name]["role"].strip().upper() in ADMIN_ROLES:
            raise SuiteError("an administrative role cannot be used for a test")
    return profiles


def connect_profile(name, profile, connections_file, tag_prefix):
    import snowflake.connector

    session = {
        "STATEMENT_TIMEOUT_IN_SECONDS": 45,
        "USE_CACHED_RESULT": False,
        "QUERY_TAG": f"{tag_prefix}:{name}",
    }
    settings = {field: profile[field] for field in CONNECTION_FIELDS}
    if connections_file is None:
        settings.update(
            connection_name=None, authenticator="WORKLOAD_IDENTITY", workload_identity_provider="OIDC",
            token=pilot.github_id_token(profile["account"]),
        )
    else:
        settings.update(connection_name=name, connections_file_path=str(connections_file))

    return snowflake.connector.connect(
        **settings, login_timeout=25, connect_timeout=15, request_timeout=40,
        query_timeout=50, retry_timeout=30, session_parameters=session,
    )


def deviation(rows, contacts) -> str | None:
    if len(rows) != len(contacts):
        return "row count differs"
    observed = {}
    for ticket, contact in rows:
        if not isinstance(ticket, str) or ticket not in contacts or ticket in observed:
            return "ticket IDs differ"
        observed[ticket] = contact
    if observed != contacts:
        return "contact values differ"
    return None


def run_case(case, profile, connections_file, tag_prefix) -> int:
    step = "connection"
    try:
        with closing(connect_profile(case.profile, profile, connections_file, tag_prefix)) as connection:
            step = "session context"
            with closing(connection.cursor()) as cursor:
                pilot.verify_context(cursor, profile)
                step = "query"
                result = cursor.execute(case.query, num_statements=1)
                if result.description is None or len(result.description) != 2:
                    raise ValueError("expected a ticket ID and contact result")
                difference = deviation(result.fetchall(), case.contacts)
    except Exception:
        print(f"ERROR {case.id} — {step}", file=sys.stderr)
        return 2
    if difference is not None:
        print(f"FAIL {case.id} — {difference}")
        return 1
    print(f"PASS {case.id}")
    return 0


def run(suite_path, profiles_path, selected=None, connections_file=None, query_tag=None) -> int:
    previous_logging = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        cases = load_suite(suite_path)
        if selected is not None:
            cases = [case for case in cases if case.profile == selected]
            if not cases:
                raise SuiteError("no tests use the selected profile")
        names = {case.profile for case in cases}
        tag_prefix = "ACD5" if query_tag is None else query_tag
        if (
            not matches(QUERY_TAG, tag_prefix)
            or any(len(tag_prefix) + len(name) + 1 > MAX_QUERY_TAG_LENGTH for name in names)
        ):
            raise SuiteError("invalid query tag prefix")
        profiles = load_profiles(profiles_path, names)
        if connections_file is not None:
            connections_file = connections_file.resolve()
            connections = tomllib.loads(connections_file.read_text(encoding="utf-8"))
            for name in names:
                connection = connections.get(name)
                if not isinstance(connection, dict):
                    raise SuiteError("one or more named Snowflake connections are missing")
                if any(connection[field] != profiles[name][field] for field in CONNECTION_FIELDS
                       if field in connection):
                    raise SuiteError("named Snowflake connection fields must match the test profile")

        if selected is not None:
            print(f"Selected profile: {selected}")
        status = 0
        for case in cases:
            status = max(status, run_case(case, profiles[case.profile], connections_file, tag_prefix))
        return status
    except SuiteError as error:
        print(f"ERROR configuration — {error}", file=sys.stderr)
    except (OSError, RuntimeError, ValueError, yaml.YAMLError):
        print("ERROR configuration — could not read or validate the suite or profiles", file=sys.stderr)
    except KeyboardInterrupt:
        print("ERROR run interrupted", file=sys.stderr)
    finally:
        logging.disable(previous_logging)
    return 2
