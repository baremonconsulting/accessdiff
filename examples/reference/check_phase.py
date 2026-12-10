"""Verify one ACD-4 fixture phase in an approved read-only Snowflake session."""

import json
import logging
import os
import re
import sys
import tomllib
from hashlib import sha256
from importlib.metadata import version as package_version
from pathlib import Path

import yaml

from accessdiff.cli import validate_profiles
from accessdiff.pilot import CONTEXT_SQL, ContextError, github_id_token, secondary_roles_disabled

FIXTURE = Path(__file__).resolve().parent
SCOPE = {
    "role": "ACCESSDIFF_ACD4_READER",
    "warehouse": "ACCESSDIFF_ACD4_WH",
    "database": "ACCESSDIFF_ACD4",
    "schema": "REFERENCE",
}
IDENTITIES = {
    "a_service": ("ACCESSDIFF_ACD4_A_SERVICE", "SERVICE"),
    "a_agent": ("ACCESSDIFF_ACD4_A_AGENT", "SERVICE_AGENT"),
    "b_service": ("ACCESSDIFF_ACD4_B_SERVICE", "SERVICE"),
}
PHASES = {"baseline", "regression", "restored"}


def load_suite(path: Path) -> dict:
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or type(document.get("schema_version")) is not int:
        raise ValueError("invalid fixture suite format")
    if document["schema_version"] != 1:
        raise ValueError("unsupported fixture suite version")

    revisions = document["revisions"]
    if set(revisions) != {"data", "expectations", "baseline_policy"}:
        raise ValueError("incomplete fixture revisions")
    if any(not isinstance(value, str) or not re.fullmatch(r"[a-z0-9-]+", value)
           for value in revisions.values()):
        raise ValueError("invalid fixture revision")

    tests = {}
    test_ids = set()
    for test in document["tests"]:
        name = test["profile"]
        test_id = test["id"]
        expected = test["expect"]
        ticket_ids = expected["ticket_ids"]
        contacts = expected["contacts"]
        if name not in IDENTITIES or name in tests:
            raise ValueError("unknown or repeated fixture profile")
        if not re.fullmatch(r"[a-z0-9_]+", test_id) or test_id in test_ids:
            raise ValueError("invalid or repeated fixture test ID")
        # This proof script has one trusted query. The general CLI can add more in ACD-5.
        if test["query"] != "queries/visible-tickets.sql":
            raise ValueError("unexpected fixture query")
        if not ticket_ids or len(ticket_ids) != len(set(ticket_ids)):
            raise ValueError("empty or duplicate expected ticket IDs")
        if type(expected["count"]) is not int or expected["count"] != len(ticket_ids):
            raise ValueError("count and expected ticket IDs differ")
        if set(contacts) != set(ticket_ids) or any(
            not isinstance(value, str) or not value for value in contacts.values()
        ):
            raise ValueError("each expected ticket must have an exact contact value")
        tests[name] = test
        test_ids.add(test_id)
    if set(tests) != IDENTITIES.keys():
        raise ValueError("missing required fixture profile")

    regression = document["controlled_regression"]
    affected = regression["affected_profiles"]
    missing_ticket = regression["missing_ticket"]
    if (set(affected) != {"a_service", "a_agent"} or len(affected) != 2
            or not re.fullmatch(r"[a-z0-9-]+", regression["policy"])
            or regression["policy"] == revisions["baseline_policy"]):
        raise ValueError("invalid controlled regression")
    for name, test in tests.items():
        has_ticket = missing_ticket in test["expect"]["ticket_ids"]
        if has_ticket != (name in affected):
            raise ValueError("controlled regression does not match the baseline fixture")
    return {"revisions": revisions, "regression": regression, "tests": tests}


def select_profile(document: str, name: str) -> dict[str, str]:
    profiles = validate_profiles(tomllib.loads(document))
    if name not in IDENTITIES or profiles.keys() != {name}:
        raise ContextError("expected exactly the selected CI profile")

    profile = profiles[name]
    if (profile["user"], profile["user_type"]) != IDENTITIES[name]:
        raise ContextError("the profile identity differs from the fixture")
    if any(profile[key] != expected for key, expected in SCOPE.items()):
        raise ContextError("the profile is outside the reference fixture")
    if not re.fullmatch(r"[A-Z0-9_]+-[A-Z0-9_]+", profile["account"]):
        raise ContextError("the profile requires an uppercase organization-account identifier")
    return profile


def observe(cursor, profile: dict[str, str], query: str) -> tuple[str, list]:
    cursor.execute("USE SECONDARY ROLES NONE")
    context = cursor.execute(CONTEXT_SQL).fetchone()
    if context is None:
        raise ContextError("Snowflake returned no session context")
    account, user, role, secondary, warehouse, database, schema, agent, version = context
    if (account, user, role, warehouse, database, schema) != (
        profile["account"], profile["user"], profile["role"], profile["warehouse"],
        profile["database"], profile["schema"],
    ):
        raise ContextError("unexpected Snowflake session context")
    if not secondary_roles_disabled(secondary) or agent is not (profile["user_type"] == "SERVICE_AGENT"):
        raise ContextError("unexpected secondary roles or agent flag")
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}", version):
        raise ContextError("missing or unexpected Snowflake server version")
    return version, cursor.execute(query).fetchall()


def check_rows(suite: dict, name: str, phase: str, rows: list) -> tuple[str, bool]:
    """Report the baseline result and whether the observed proof phase matches."""
    baseline = sorted(suite["tests"][name]["expect"]["contacts"].items())
    if phase == "regression" and name in suite["regression"]["affected_profiles"]:
        missing = suite["regression"]["missing_ticket"]
        expected = [row for row in baseline if row[0] != missing]
        return ("PASS" if rows == baseline else "FAIL"), rows == expected
    return ("PASS" if rows == baseline else "FAIL"), rows == baseline


def main() -> int:
    logging.disable(logging.CRITICAL)
    step = "fixture configuration"
    try:
        name = os.environ["ACCESSDIFF_REFERENCE_PROFILE"]
        phase = os.environ["ACCESSDIFF_REFERENCE_PHASE"]
        run = os.environ["GITHUB_RUN_ID"]
        attempt = os.environ["GITHUB_RUN_ATTEMPT"]
        if phase not in PHASES or not re.fullmatch(r"[1-9][0-9]*:[1-9][0-9]*", f"{run}:{attempt}"):
            raise ContextError("invalid CI phase or run identifier")
        suite = load_suite(FIXTURE / "expectations-v1.yaml")
        profile = select_profile(os.environ.pop("ACCESSDIFF_PROFILE_TOML"), name)
        query = (FIXTURE / suite["tests"][name]["query"]).read_text(encoding="utf-8")

        step = "GitHub OIDC"
        token = github_id_token(profile["account"])

        step = "Snowflake WIF login"
        import snowflake.connector

        connector = package_version("snowflake-connector-python")
        with snowflake.connector.connect(
            account=profile["account"], user=profile["user"], role=profile["role"],
            warehouse=profile["warehouse"], database=profile["database"], schema=profile["schema"],
            authenticator="WORKLOAD_IDENTITY", workload_identity_provider="OIDC", token=token,
            login_timeout=25, request_timeout=40, query_timeout=50,
            connect_timeout=15, retry_timeout=30,
            session_parameters={
                "QUERY_TAG": f"ACD4:{run}:{attempt}:{phase}:{name}",
                "STATEMENT_TIMEOUT_IN_SECONDS": 45,
                "USE_CACHED_RESULT": False,
            },
        ) as connection:
            step = "Snowflake context and fixture query"
            with connection.cursor() as cursor:
                version, rows = observe(cursor, profile, query)
        status, matched = check_rows(suite, name, phase, rows)
    except Exception as error:
        errno = getattr(error, "errno", None)
        code = f" ({errno})" if type(errno) is int else ""
        print(f"ERROR {step}{code}", file=sys.stderr)
        return 2

    if not matched:
        print(f"{status} {name} {phase} — unexpected result for the proof phase", file=sys.stderr)
        return 1
    details = " (expected missing A-002)" if status == "FAIL" else ""
    # Emit a proof only after every row matches the approved synthetic fixture.
    serialized = json.dumps(rows, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    print(f"{status}{details} {name} {phase} — Snowflake {version}, connector {connector}")
    print(f"Verified rows: {len(rows)}, SHA256: {sha256(serialized).hexdigest()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
