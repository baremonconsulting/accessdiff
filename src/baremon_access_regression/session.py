"""Open Snowflake connections and verify their session context."""

import json
import os
import re
from collections.abc import Sequence
from contextlib import closing
from http.client import HTTPSConnection
from pathlib import Path
from typing import Literal, Protocol, Self, cast
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from baremon_access_regression.profiles import CONNECTION_FIELDS, Profile


class Cursor(Protocol):
    """Cursor operations used by Baremon Access Regression without importing the connector."""

    @property
    def description(self) -> Sequence[object] | None: ...

    def execute(
        self,
        command: str,
        parameters: tuple[object, ...] | None = None,
        /,
        *,
        num_statements: int = 1,
    ) -> Self: ...

    def fetchone(self) -> Sequence[object] | None: ...

    def fetchmany(self, size: int) -> Sequence[Sequence[object]]: ...

    def fetchall(self) -> Sequence[Sequence[object]]: ...

    def close(self) -> object: ...


class Connection(Protocol):
    """Connection operations used by the suite runner."""

    def cursor(self) -> Cursor: ...

    def close(self) -> object: ...


class ContextError(ValueError):
    """The selected profile or Snowflake session differs from the expected context."""


CONTEXT_SQL = """
    SELECT UPPER(CURRENT_ORGANIZATION_NAME() || '-' || CURRENT_ACCOUNT_NAME()),
           CURRENT_USER(), CURRENT_ROLE(), CURRENT_SECONDARY_ROLES(),
           CURRENT_WAREHOUSE(), CURRENT_DATABASE(), CURRENT_SCHEMA(),
           SYS_CONTEXT('SNOWFLAKE$CURRENT', 'IS_AGENT_ACTIVATED')::BOOLEAN,
           CURRENT_VERSION()
"""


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


def secondary_roles_disabled(raw: object) -> bool:
    if not isinstance(raw, (str, bytes, bytearray)):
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


def verify_context(cursor: Cursor, profile: Profile) -> str:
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


def connect_profile(
    name: str,
    profile: Profile,
    connections_file: Path | None,
    tag_prefix: str,
    *,
    paramstyle: Literal["qmark"] | None = None,
    autocommit: bool | None = None,
) -> Connection:
    """Open a named or workload-identity Snowflake connection for the profile."""
    import snowflake.connector

    session = {
        "STATEMENT_TIMEOUT_IN_SECONDS": 45,
        "USE_CACHED_RESULT": False,
        "QUERY_TAG": f"{tag_prefix}:{name}",
    }
    settings: dict[str, object] = {
        key: value for key, value in profile.items() if key in CONNECTION_FIELDS
    }
    if paramstyle is not None:
        settings["paramstyle"] = paramstyle
    if autocommit is not None:
        settings["autocommit"] = autocommit
    if connections_file is None:
        settings.update(
            connection_name=None,
            authenticator="WORKLOAD_IDENTITY",
            workload_identity_provider="OIDC",
            token=github_id_token(profile["account"]),
        )
    else:
        settings.update(
            connection_name=name, connections_file_path=str(connections_file)
        )

    # The optional connector implements the connection protocol used by the runner.
    return cast(
        Connection,
        snowflake.connector.connect(
            **settings,
            login_timeout=25,
            connect_timeout=15,
            request_timeout=40,
            query_timeout=50,
            retry_timeout=30,
            chunk_download_read_timeout=30,
            session_parameters=session,
        ),
    )
