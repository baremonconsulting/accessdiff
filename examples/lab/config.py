"""Validated, deployment-specific configuration for a disposable Snowflake lab."""

import json
import re
import tomllib
from dataclasses import asdict, dataclass
from hashlib import sha256

from baremon_access_regression.session import github_oidc_audience

READER_TYPES = {
    "a_service": "SERVICE",
    "a_agent": "SERVICE_AGENT",
    "b_service": "SERVICE",
}
IDENTITY_ROLES = {
    "owner": "owner",
    **dict.fromkeys(READER_TYPES, "reader"),
    "results_writer": "writer",
    "results_viewer": "viewer",
}
ENVIRONMENTS = {
    "owner": "snowflake-lab-owner",
    "a_service": "snowflake-lab-reader-a-service",
    "a_agent": "snowflake-lab-reader-a-agent",
    "b_service": "snowflake-lab-reader-b-service",
    "results_writer": "snowflake-lab-results-writer",
    "results_viewer": "snowflake-lab-results-viewer",
}
ISSUER = "https://token.actions.githubusercontent.com"
FOREIGN_TABLE = "FOREIGN_CONTROL"
FOREIGN_VALUE = "snowflake-lab-foreign-control"
OBJECT_TYPES = {"fixture", "results"}


class LabError(ValueError):
    """Report a fixed diagnostic suitable for public workflow logs."""


def require(condition, message):
    if not condition:
        raise LabError(message)


def digest(value):
    canonical = json.dumps(
        value, ensure_ascii=True, sort_keys=True, separators=(",", ":")
    )
    return sha256(canonical.encode("ascii")).hexdigest()


def match(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def require_fields(document, keys):
    require(
        isinstance(document, dict) and document.keys() == set(keys),
        "Lab configuration fields do not match the documented format",
    )


def sql_string(value):
    return "'" + value.replace("'", "''") + "'"


@dataclass(frozen=True)
class Config:
    account: str
    namespace: str
    schemas: dict[str, str]
    roles: dict[str, str]
    users: dict[str, str]
    repository: str
    owner_id: str
    repository_id: str

    @classmethod
    def load(cls, content):
        try:
            values = tomllib.loads(content)
        except ValueError:
            raise LabError("Invalid lab configuration TOML") from None
        require_fields(
            values, ("account", "namespace", "schemas", "roles", "users", "oidc")
        )
        require_fields(values["schemas"], OBJECT_TYPES)
        require_fields(values["roles"], set(IDENTITY_ROLES.values()))
        require_fields(values["users"], IDENTITY_ROLES)
        require_fields(values["oidc"], ("repository", "owner_id", "repository_id"))
        require(
            match(r"[A-Z0-9_]{1,63}-[A-Z0-9_]{1,63}", values["account"]),
            "Use the uppercase organization-account identifier",
        )
        prefix = values["namespace"]
        require(
            match(r"BAREMON_ACCESS_LAB_[A-Z][A-Z0-9_]{0,30}", prefix),
            "Use a fresh namespace beginning with BAREMON_ACCESS_LAB_",
        )
        schemas = list(values["schemas"].values())
        require(
            all(match(r"[A-Z][A-Z0-9_]{0,62}", name) for name in schemas)
            and len(set(schemas)) == len(schemas)
            and not (set(schemas) & {"PUBLIC", "INFORMATION_SCHEMA"}),
            "Use two distinct, dedicated schema names",
        )
        names = [*values["roles"].values(), *values["users"].values()]
        require(
            all(match(rf"{prefix}_[A-Z][A-Z0-9_]{{0,30}}", name) for name in names)
            and len(set(names)) == len(names),
            "Role and user names must be distinct and belong to the namespace",
        )
        oidc = values.pop("oidc")
        require(
            match(
                r"[a-z0-9][a-z0-9-]{0,38}/[a-z0-9][a-z0-9._-]{0,99}", oidc["repository"]
            )
            and all(
                match(r"[1-9][0-9]{0,19}", oidc[key])
                for key in ("owner_id", "repository_id")
            ),
            "Use a canonical GitHub repository and immutable numeric IDs",
        )
        return cls(**values, **oidc)

    @property
    def warehouse(self):
        return f"{self.namespace}_WH"

    @property
    def fingerprint(self):
        return digest(asdict(self))

    def scope(self, area):
        return f"{self.namespace}.{self.schemas[area]}"

    def profile(self, identity):
        area = (
            "results" if identity in {"results_writer", "results_viewer"} else "fixture"
        )
        return dict(
            account=self.account,
            user=self.users[identity],
            user_type=READER_TYPES.get(identity, "SERVICE"),
            role=self.roles[IDENTITY_ROLES[identity]],
            warehouse=self.warehouse,
            database=self.namespace,
            schema=self.schemas[area],
        )

    def subject(self, identity):
        owner, repository = self.repository.split("/")
        return (
            f"repo:{owner}@{self.owner_id}/{repository}@{self.repository_id}:"
            f"environment:{ENVIRONMENTS[identity]}"
        )

    def schema_marker(self, area):
        return f"Baremon Access Regression synthetic lab {area} {self.fingerprint}"

    @property
    def foreign_marker(self):
        return f"Baremon Access Regression foreign control {self.fingerprint}"


def bootstrap_sql(config):
    """Generate the one-time administrator setup for explicit review and execution."""
    db = config.namespace
    wh = config.warehouse
    owner = config.roles["owner"]
    role_names = ", ".join(map(sql_string, config.roles.values()))
    user_names = ", ".join(map(sql_string, config.users.values()))
    checks = [
        (f"SHOW DATABASES LIKE {sql_string(db)}", sql_string(db)),
        (f"SHOW WAREHOUSES LIKE {sql_string(wh)}", sql_string(wh)),
        (f"SHOW ROLES LIKE {sql_string(db + '_%')}", role_names),
        (f"SHOW USERS LIKE {sql_string(db + '_%')}", user_names),
    ]
    lines = [
        "USE SECONDARY ROLES NONE;",
        "",
        "EXECUTE IMMEDIATE $$",
        "DECLARE",
        "  wrong_context EXCEPTION (-20001, 'Select the approved lab account as ACCOUNTADMIN.');",
        "  name_collision EXCEPTION (-20002, 'A configured lab name already exists.');",
        "  scanned VARCHAR;",
        "  collisions INTEGER;",
        "BEGIN",
        f"  IF (COALESCE(UPPER(CURRENT_ORGANIZATION_NAME() || '-' || CURRENT_ACCOUNT_NAME()), '') <> '{config.account}'",
        "      OR COALESCE(CURRENT_ROLE(), '') <> 'ACCOUNTADMIN') THEN",
        "    RAISE wrong_context;",
        "  END IF;",
        "",
    ]
    for show, names in checks:
        lines.extend(
            (
                f"  {show};",
                "  scanned := SQLID;",
                "  SELECT COUNT(*) INTO :collisions FROM TABLE(RESULT_SCAN(:scanned))",
                f'    WHERE UPPER("name") IN ({names});',
                "  IF (collisions <> 0) THEN",
                "    RAISE name_collision;",
                "  END IF;",
                "",
            )
        )
    ddl = [
        *(f"CREATE ROLE {role}" for role in config.roles.values()),
        f"GRANT ROLE {owner} TO ROLE ACCOUNTADMIN",
        f"CREATE TRANSIENT DATABASE {db} DATA_RETENTION_TIME_IN_DAYS = 0",
        (
            f"CREATE WAREHOUSE {wh} WAREHOUSE_SIZE = XSMALL "
            "AUTO_SUSPEND = 60 AUTO_RESUME = TRUE INITIALLY_SUSPENDED = TRUE"
        ),
    ]
    for role in config.roles.values():
        ddl.extend(
            (
                f"GRANT USAGE ON DATABASE {db} TO ROLE {role}",
                f"GRANT USAGE ON WAREHOUSE {wh} TO ROLE {role}",
            )
        )
    for area, role_keys in (
        ("fixture", ("reader",)),
        ("results", ("writer", "viewer")),
    ):
        schema = config.scope(area)
        ddl.append(
            f"CREATE TRANSIENT SCHEMA {schema} DATA_RETENTION_TIME_IN_DAYS = 0"
            f" COMMENT = {sql_string(config.schema_marker(area))}"
        )
        ddl.extend(
            f"GRANT USAGE ON SCHEMA {schema} TO ROLE {config.roles[key]}"
            for key in role_keys
        )
    foreign = f"{config.scope('fixture')}.{FOREIGN_TABLE}"
    ddl.extend(
        (
            f"CREATE TABLE {foreign} (SENTINEL VARCHAR NOT NULL) COMMENT = {sql_string(config.foreign_marker)}",
            f"INSERT INTO {foreign} VALUES ({sql_string(FOREIGN_VALUE)})",
            f"GRANT SELECT ON TABLE {foreign} TO ROLE {owner}",
            *(
                f"GRANT OWNERSHIP ON SCHEMA {config.scope(area)} TO ROLE {owner} COPY CURRENT GRANTS"
                for area in ("fixture", "results")
            ),
        )
    )
    for identity in IDENTITY_ROLES:
        profile = config.profile(identity)
        ddl.extend(
            (
                f"CREATE USER {profile['user']} TYPE = {profile['user_type']}\n"
                f"    WORKLOAD_IDENTITY = (TYPE = OIDC ISSUER = '{ISSUER}'\n"
                f"      SUBJECT = '{config.subject(identity)}'\n"
                f"      OIDC_AUDIENCE_LIST = ('{github_oidc_audience(config.account)}'))\n"
                f"    DEFAULT_ROLE = '{profile['role']}' DEFAULT_WAREHOUSE = '{wh}'\n"
                f"    DEFAULT_NAMESPACE = '{db}.{profile['schema']}' DEFAULT_SECONDARY_ROLES = ()",
                f"GRANT ROLE {profile['role']} TO USER {profile['user']}",
            )
        )
    lines.extend(f"  {statement};" for statement in ddl)
    lines.extend(("END;", "$$;", ""))
    return "\n".join(lines)
