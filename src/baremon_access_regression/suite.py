"""Load the versioned suite and its expected results."""

import re
from collections.abc import Hashable, Set
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

import yaml
from yaml.nodes import MappingNode

from baremon_access_regression.evaluation import (
    COLUMN_TYPES,
    Row,
    RowExpectation,
    typed_cell,
)
from baremon_access_regression.report import LABEL

IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9_-]*")
QUERY_START = re.compile(
    r"(?:\s+|--[^\n]*|/\*.*?\*/)*+(?:SELECT|WITH)\b", re.IGNORECASE | re.DOTALL
)


class SuiteError(ValueError):
    """Report a configuration failure without echoing configuration data."""


class SuiteLoader(yaml.SafeLoader):
    def construct_mapping(
        self, node: MappingNode, deep: bool = False
    ) -> dict[Hashable, object]:
        self.flatten_mapping(node)
        mapping: dict[Hashable, object] = {}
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
class ExpectationCase:
    id: str
    profile: str
    query: str
    expectation: RowExpectation | Literal["denied"]
    control_profile: str | None = None


type SuiteCase = Case | ExpectationCase


@dataclass(frozen=True)
class Suite:
    cases: list[SuiteCase]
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


def load_v1_contacts(expected: object) -> dict[str, str]:
    if not isinstance(expected, dict) or not exact_mapping(
        expected, {"count", "ticket_ids", "contacts"}
    ):
        raise SuiteError("each expectation needs a count, ticket IDs and contacts")
    count, tickets, contacts = (
        expected["count"],
        expected["ticket_ids"],
        expected["contacts"],
    )
    if type(count) is not int or not unique_strings(tickets) or count != len(tickets):
        raise SuiteError("expected count and unique ticket IDs must agree")
    if not exact_mapping(contacts, set(tickets)) or not all(
        isinstance(value, str) and value for value in contacts.values()
    ):
        raise SuiteError("each expected ticket needs an exact contact value")
    return cast(dict[str, str], contacts)


def _load_row_columns(columns: object) -> dict[str, str]:
    if (
        not isinstance(columns, dict)
        or not columns
        or any(
            not isinstance(name, str)
            or not name.strip()
            or not isinstance(kind, str)
            or kind not in COLUMN_TYPES
            for name, kind in columns.items()
        )
    ):
        raise SuiteError("expected columns need unique names and supported types")
    return cast(dict[str, str], columns)


def _index_expected_rows(
    columns: dict[str, str], key: list[str], rows: object
) -> dict[Row, Row]:
    if not isinstance(rows, list):
        raise SuiteError("expected rows must be a list")
    names = tuple(columns)
    key_positions = tuple(names.index(name) for name in key)
    indexed: dict[Row, Row] = {}
    for row in rows:
        if not exact_mapping(row, columns.keys()):
            raise SuiteError("each expected row needs exactly the declared columns")
        try:
            values = tuple(
                typed_cell(kind, row[name], literal=True)
                for name, kind in columns.items()
            )
        except (ArithmeticError, ValueError) as error:
            raise SuiteError("an expected row value has the wrong type") from error
        identity = tuple(values[index] for index in key_positions)
        if identity in indexed:
            raise SuiteError("expected row keys must be unique")
        indexed[identity] = values
    return indexed


def load_expectation(expected: object) -> RowExpectation | Literal["denied"]:
    if not isinstance(expected, dict):
        raise SuiteError("each test needs a row or denial expectation")
    if expected == {"kind": "denied"}:
        return "denied"
    if expected.get("kind") != "rows" or not exact_mapping(
        expected, {"kind", "columns", "key", "rows"}
    ):
        raise SuiteError("a row expectation needs columns, a key and rows")
    columns, key, rows = expected["columns"], expected["key"], expected["rows"]
    columns = _load_row_columns(columns)
    if not unique_strings(key) or not key or not set(key) <= columns.keys():
        raise SuiteError("the row key needs one or more distinct expected columns")
    validated_key = cast(list[str], key)
    indexed = _index_expected_rows(columns, validated_key, rows)
    return RowExpectation(columns, tuple(validated_key), indexed)


def load_suite(path: Path) -> Suite:
    """Load a versioned suite and validate its SQL and expectations."""
    path = path.resolve()
    # SuiteLoader extends SafeLoader with duplicate-key validation.
    document = yaml.load(path.read_text(encoding="utf-8-sig"), Loader=SuiteLoader)  # noqa: S506
    required = {"schema_version", "revisions", "tests"}
    if (
        not isinstance(document, dict)
        or not required <= document.keys()
        or type(document.get("schema_version")) is not int
        or document["schema_version"] not in (1, 2)
    ):
        raise SuiteError("expected a schema version 1 or 2 YAML suite")
    legacy = document["schema_version"] == 1
    allowed = required | {"required_profiles"}
    if legacy:
        # Older suites can still carry fixture metadata. The runner does not use it.
        allowed.add("controlled_regression")
    if not document.keys() <= allowed:
        raise SuiteError("unexpected suite fields")
    revisions = document["revisions"]
    if not exact_mapping(
        revisions, {"data", "expectations", "baseline_policy"}
    ) or not all(matches(LABEL, value) for value in revisions.values()):
        raise SuiteError(
            "the suite needs valid data, expectations and policy revisions"
        )
    if not isinstance(document["tests"], list) or not document["tests"]:
        raise SuiteError("the suite needs at least one test")

    cases: list[SuiteCase] = []
    identifiers = set()
    queries: dict[Path, str] = {}
    required_case = {"id", "profile", "query", "expect"}
    optional_case = set() if legacy else {"control_profile"}
    for test in document["tests"]:
        if (
            not isinstance(test, dict)
            or not required_case <= test.keys() <= required_case | optional_case
        ):
            raise SuiteError("each test needs an ID, profile, query and expectation")
        name, profile = test["id"], test["profile"]
        if not matches(IDENTIFIER, name) or name in identifiers:
            raise SuiteError("test IDs must be valid and unique")
        if not matches(IDENTIFIER, profile):
            raise SuiteError("each test needs a valid profile alias")
        query = load_query(path.parent, test["query"], queries)
        if legacy:
            cases.append(Case(name, profile, query, load_v1_contacts(test["expect"])))
        else:
            control = test.get("control_profile")
            if "control_profile" in test and (
                not matches(IDENTIFIER, control) or control == profile
            ):
                raise SuiteError("a control needs a distinct valid profile alias")
            cases.append(
                ExpectationCase(
                    name, profile, query, load_expectation(test["expect"]), control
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
    return Suite(cases, revisions)
