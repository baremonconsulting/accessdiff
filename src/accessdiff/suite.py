"""Load the versioned suite and its expected results."""

import re
from collections.abc import Set
from dataclasses import dataclass
from pathlib import Path

import yaml

from accessdiff.report import LABEL

IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9_-]*")
QUERY_START = re.compile(
    r"(?:\s+|--[^\n]*|/\*.*?\*/)*+(?:SELECT|WITH)\b", re.IGNORECASE | re.DOTALL
)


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


@dataclass(frozen=True)
class Suite:
    cases: list[Case]
    revisions: dict[str, str]


def matches(pattern: re.Pattern[str], value: object) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def exact_mapping(value: object, keys: Set[str]) -> bool:
    return isinstance(value, dict) and value.keys() == keys


def unique_strings(values: object) -> bool:
    return (
        isinstance(values, list)
        and all(isinstance(value, str) and value.strip() for value in values)
        and len(set(values)) == len(values)
    )


def load_query(root: Path, name: object, queries: dict[Path, str]) -> str:
    if not isinstance(name, str) or not name.strip() or Path(name).is_absolute():
        raise SuiteError("queries must point to relative SQL files")
    path = (root / name).resolve()
    if (
        not path.is_relative_to(root)
        or path.suffix.lower() != ".sql"
        or not path.is_file()
    ):
        raise SuiteError("a query is missing or outside the suite directory")
    if path not in queries:
        query = path.read_text(encoding="utf-8-sig")
        if not QUERY_START.match(query):
            raise SuiteError("each query must start with a read statement")
        queries[path] = query
    return queries[path]


def load_suite(path: Path) -> Suite:
    """Load a v1 suite and validate its referenced SQL and expectations."""
    path = path.resolve()
    document = yaml.load(path.read_text(encoding="utf-8-sig"), Loader=SuiteLoader)
    required = {"schema_version", "revisions", "tests"}
    if (
        not isinstance(document, dict)
        or not required
        <= document.keys()
        <= required | {"controlled_regression", "required_profiles"}
        or type(document["schema_version"]) is not int
        or document["schema_version"] != 1
    ):
        raise SuiteError("expected a schema version 1 YAML suite")
    revisions = document["revisions"]
    if not exact_mapping(
        revisions, {"data", "expectations", "baseline_policy"}
    ) or not all(matches(LABEL, value) for value in revisions.values()):
        raise SuiteError(
            "the suite needs valid data, expectations and policy revisions"
        )
    if not isinstance(document["tests"], list) or not document["tests"]:
        raise SuiteError("the suite needs at least one test")

    cases = []
    identifiers = set()
    queries: dict[Path, str] = {}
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
        count, tickets, contacts = (
            expected["count"],
            expected["ticket_ids"],
            expected["contacts"],
        )
        if (
            type(count) is not int
            or not unique_strings(tickets)
            or count != len(tickets)
        ):
            raise SuiteError("expected count and unique ticket IDs must agree")
        if not exact_mapping(contacts, set(tickets)) or not all(
            isinstance(value, str) and value for value in contacts.values()
        ):
            raise SuiteError("each expected ticket needs an exact contact value")
        cases.append(
            Case(
                name, profile, load_query(path.parent, test["query"], queries), contacts
            )
        )
        identifiers.add(name)

    profiles = {case.profile for case in cases}
    if "required_profiles" in document:
        named = document["required_profiles"]
        if not unique_strings(named) or set(named) != profiles:
            raise SuiteError(
                "required profiles and profiles covered by tests must agree"
            )
    if "controlled_regression" in document:
        regression = document["controlled_regression"]
        if not exact_mapping(
            regression, {"policy", "missing_ticket", "affected_profiles"}
        ):
            raise SuiteError("invalid controlled regression metadata")
        policy, ticket, affected = (
            regression["policy"],
            regression["missing_ticket"],
            regression["affected_profiles"],
        )
        if (
            not matches(LABEL, policy)
            or policy == revisions["baseline_policy"]
            or not isinstance(ticket, str)
            or not ticket.strip()
            or not unique_strings(affected)
            or not affected
            or set(affected)
            != {case.profile for case in cases if ticket in case.contacts}
        ):
            raise SuiteError(
                "controlled regression metadata differs from suite expectations"
            )
    return Suite(cases, revisions)
