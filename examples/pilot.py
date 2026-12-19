"""Verify one synthetic ticket in an approved Snowflake pilot session."""

import logging
import os
import re
import sys
import tomllib
from importlib.metadata import version as package_version

from baremon_access_regression.profiles import ACCOUNT, Profile, validate_profiles
from baremon_access_regression.session import (
    ContextError,
    Cursor,
    github_id_token,
    verify_context,
)

USER_TYPES = {"service": "SERVICE", "service_agent": "SERVICE_AGENT"}
TICKET_ID = "PILOT-001"
REFERENCE_VALUE = "synthetic-pilot-reference"
MASKED_VALUE = "***MASKED***"
TICKET_TABLE = "PILOT_TICKETS"

TICKET_SQL = """
    SELECT TICKET_ID, CONTACT_VALUE
      FROM IDENTIFIER(%s)
     WHERE TICKET_ID = %s
     LIMIT 2
"""


class TicketMismatch(ValueError):
    """The verified session returned a different synthetic result."""


def select_profile(document: str, name: str) -> Profile:
    profiles = validate_profiles(tomllib.loads(document))
    if name not in USER_TYPES or profiles.keys() != {name}:
        raise ContextError("expected exactly the selected CI profile")
    profile = profiles[name]
    if profile["user_type"] != USER_TYPES[name]:
        raise ContextError("the profile has the wrong user type")
    if not ACCOUNT.fullmatch(profile["account"]):
        raise ContextError(
            "the profile requires an uppercase organization-account identifier"
        )
    for field in ("user", "role", "warehouse", "database", "schema"):
        if not re.fullmatch(r"[A-Z_][A-Z0-9_]*", profile[field]):
            raise ContextError("the profile contains an invalid Snowflake identifier")
    return profile


def verify_session(cursor: Cursor, profile: Profile) -> str:
    """Check the context and the pilot ticket using the same Snowflake cursor."""
    version = verify_context(cursor, profile)
    table = f"{profile['database']}.{profile['schema']}.{TICKET_TABLE}"
    rows = cursor.execute(TICKET_SQL, (table, TICKET_ID)).fetchall()
    expected_value = (
        MASKED_VALUE if profile["user_type"] == "SERVICE_AGENT" else REFERENCE_VALUE
    )
    if rows != [(TICKET_ID, expected_value)]:
        raise TicketMismatch(
            "the ticket row or visible contact value differs from the exact expectation"
        )
    return version


def main() -> int:
    # Hosted job logs are public. Keep connector diagnostics and credentials out of them.
    logging.disable(logging.CRITICAL)
    phase = "profile configuration"
    try:
        name = os.environ["SNOWFLAKE_PILOT_PROFILE"]
        profile = select_profile(os.environ["SNOWFLAKE_REFERENCE_PROFILE_TOML"], name)
        run_id = os.environ["GITHUB_RUN_ID"]
        attempt = os.environ["GITHUB_RUN_ATTEMPT"]
        if not re.fullmatch(r"[0-9]+:[0-9]+", f"{run_id}:{attempt}"):
            raise ContextError("missing GitHub run or attempt number")

        phase = "GitHub OIDC"
        token = github_id_token(profile["account"])

        phase = "Snowflake WIF login"
        import snowflake.connector

        connector_version = package_version("snowflake-connector-python")

        with snowflake.connector.connect(
            account=profile["account"],
            user=profile["user"],
            role=profile["role"],
            warehouse=profile["warehouse"],
            database=profile["database"],
            schema=profile["schema"],
            authenticator="WORKLOAD_IDENTITY",
            workload_identity_provider="OIDC",
            token=token,
            login_timeout=25,
            request_timeout=40,
            query_timeout=50,
            connect_timeout=15,
            retry_timeout=30,
            session_parameters={
                "QUERY_TAG": f"snowflake-identity-pilot:{run_id}:{attempt}:{name}",
                "STATEMENT_TIMEOUT_IN_SECONDS": 45,
            },
        ) as connection:
            phase = "Snowflake context and synthetic ticket"
            with connection.cursor() as cursor:
                version = verify_session(cursor, profile)
    except TicketMismatch as error:
        print(f"FAIL {phase} — {error}", file=sys.stderr)
        return 1
    except ContextError as error:
        print(f"ERROR {phase} — {error}", file=sys.stderr)
        return 2
    except Exception as error:
        errno = getattr(error, "errno", None)
        code = f" ({errno})" if type(errno) is int else ""
        print(f"ERROR {phase}{code}", file=sys.stderr)
        return 2

    print(f"PASS {name} — Snowflake {version}, connector {connector_version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
