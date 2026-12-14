"""Verify one synthetic ticket in an approved Snowflake pilot session."""

import json
import logging
import os
import re
import sys
import tomllib
from contextlib import closing
from http.client import HTTPSConnection
from importlib.metadata import version as package_version
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from accessdiff.cli import validate_profiles

USER_TYPES = {"service": "SERVICE", "service_agent": "SERVICE_AGENT"}
TICKET_ID = "ACD3-001"
REFERENCE_VALUE = "synthetic-acd3-reference"
MASKED_VALUE = "***MASKED***"
TICKET_TABLE = "PILOT_TICKETS"

CONTEXT_SQL = """
    SELECT UPPER(CURRENT_ORGANIZATION_NAME() || '-' || CURRENT_ACCOUNT_NAME()),
           CURRENT_USER(), CURRENT_ROLE(), CURRENT_SECONDARY_ROLES(),
           CURRENT_WAREHOUSE(), CURRENT_DATABASE(), CURRENT_SCHEMA(),
           SYS_CONTEXT('SNOWFLAKE$CURRENT', 'IS_AGENT_ACTIVATED')::BOOLEAN,
           CURRENT_VERSION()
"""
TICKET_SQL = """
    SELECT TICKET_ID, CONTACT_VALUE
      FROM IDENTIFIER(%s)
     WHERE TICKET_ID = %s
     LIMIT 2
"""


class ContextError(ValueError):
    """The selected profile or Snowflake session is outside the pilot contract."""


class TicketMismatch(ValueError):
    """The verified session returned a different synthetic result."""


def select_profile(document: str, name: str) -> dict[str, str]:
    profiles = validate_profiles(tomllib.loads(document))
    if name not in USER_TYPES or profiles.keys() != {name}:
        raise ContextError("expected exactly the selected CI profile")
    profile = profiles[name]
    if profile["user_type"] != USER_TYPES[name]:
        raise ContextError("the profile has the wrong user type")
    if not re.fullmatch(r"[A-Z0-9_]+-[A-Z0-9_]+", profile["account"]):
        raise ContextError(
            "the profile requires an uppercase organization-account identifier"
        )
    for field in ("user", "role", "warehouse", "database", "schema"):
        if not re.fullmatch(r"[A-Z_][A-Z0-9_]*", profile[field]):
            raise ContextError("the profile contains an invalid Snowflake identifier")
    return profile


def github_oidc_audience(account: str) -> str:
    return f"https://{account.lower().replace('_', '-')}.snowflakecomputing.com"


def github_id_token(account: str) -> str:
    """Request a short-lived token scoped to the configured Snowflake account."""
    parts = urlsplit(os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"])
    host = parts.hostname
    if (
        parts.scheme != "https"
        or not host
        or not host.endswith(".actions.githubusercontent.com")
        or parts.username
        or parts.port not in (443, None)
        or parts.fragment
    ):
        raise ContextError("invalid GitHub OIDC request URL")
    query = [(key, value) for key, value in parse_qsl(parts.query) if key != "audience"]
    query.append(("audience", github_oidc_audience(account)))
    request_target = urlunsplit(("", "", parts.path, urlencode(query), ""))
    headers = {
        "Authorization": "Bearer " + os.environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"],
        "Accept": "application/json",
    }
    with closing(HTTPSConnection(host, timeout=10)) as connection:
        connection.request("GET", request_target, headers=headers)
        with connection.getresponse() as response:
            if response.status != 200:
                raise ContextError("GitHub rejected the OIDC request")
            token = json.load(response)["value"]
    if not isinstance(token, str) or not token:
        raise ContextError("GitHub omitted the OIDC token")
    return token


def secondary_roles_disabled(raw: str | None) -> bool:
    if raw is None:
        return False
    try:
        roles = json.loads(raw)
    except (TypeError, ValueError):
        return False
    return (
        isinstance(roles, dict)
        and roles.get("roles") in ("", [])
        and roles.get("value") in ("", "NONE", [])
    )


def verify_context(cursor, profile: dict[str, str]) -> str:
    """Disable secondary roles and verify the actual context on this cursor."""
    cursor.execute("USE SECONDARY ROLES NONE")
    context = cursor.execute(CONTEXT_SQL).fetchone()
    if context is None:
        raise ContextError("Snowflake returned no session context")
    account, user, role, secondary, warehouse, database, schema, agent, version = (
        context
    )
    if (account, user, role, warehouse, database, schema) != (
        profile["account"],
        profile["user"],
        profile["role"],
        profile["warehouse"],
        profile["database"],
        profile["schema"],
    ):
        raise ContextError(
            "Snowflake session identifiers or primary role differ from the profile"
        )
    if not secondary_roles_disabled(secondary):
        raise ContextError("secondary roles are active or unknown")

    expected_agent = profile["user_type"] == "SERVICE_AGENT"
    if agent is not expected_agent:
        raise ContextError("IS_AGENT_ACTIVATED differs from the profile")
    if not isinstance(version, str) or not re.fullmatch(
        r"[0-9]+(?:\.[0-9]+){1,3}", version
    ):
        raise ContextError("missing or unexpected Snowflake server version")

    return version


def verify_session(cursor, profile: dict[str, str]) -> str:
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
        name = os.environ["ACCESSDIFF_PILOT_PROFILE"]
        profile = select_profile(os.environ["ACCESSDIFF_PROFILE_TOML"], name)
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
                "QUERY_TAG": f"ACD3:{run_id}:{attempt}:{name}",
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
