"""Manage only marked objects inside the disposable Snowflake lab."""

import json
import re
from contextlib import closing, contextmanager
from dataclasses import dataclass
from io import StringIO
from pathlib import Path

from accessdiff.profiles import CONNECTION_FIELDS
from accessdiff.report import valid_timestamp
from accessdiff.session import github_id_token, verify_context

from examples.lab.config import (
    FOREIGN_TABLE,
    FOREIGN_VALUE,
    digest,
    require,
    sql_string,
)
from examples.reference import check_phase
from examples.results import report_v2
from examples.results.check_storage import denied

REFERENCE_SQL = check_phase.FIXTURE / "sql"
RESULTS_SQL = Path(__file__).resolve().parents[1] / "results" / "sql"
BASELINE_ROW = "team-visibility-v1"
ROW_LOSS = "omit-a-002-v1"
MASK_LOSS = "unmask-a-002-v1"
ROWS = "TEAM_VISIBILITY"
MASK = "CONTACT_VISIBILITY"
FIXTURE_TABLE = "TICKETS"
IMPORT = "INGEST_RUN_REPORT_V1"
RESULTS = "RESULTS_V1"
IMPORT_V2 = "INGEST_RUN_REPORT_V2"
RESULTS_V2 = "RESULTS_V2"
UTC_FORMAT = 'YYYY-MM-DD"T"HH24:MI:SS.FF6"Z"'
PHASES = ("baseline", "row-loss", "row-restored", "mask-loss", "restored")
POLICIES = dict(
    zip(PHASES, (BASELINE_ROW, ROW_LOSS, BASELINE_ROW, MASK_LOSS, BASELINE_ROW))
)
BEFORE = dict(
    zip(PHASES, (BASELINE_ROW, BASELINE_ROW, ROW_LOSS, BASELINE_ROW, MASK_LOSS))
)


@dataclass(frozen=True)
class Object:
    area: str
    kind: str
    name: str

    def path(self, config):
        return f"{config.scope(self.area)}.{self.name}"

    def argument_list(self):
        return "(VARCHAR)" if self.kind == "PROCEDURE" else ""

    def drop(self, config):
        restrict = " RESTRICT" if self.kind == "TABLE" else ""
        return f"DROP {self.kind} {self.path(config)}{self.argument_list()}{restrict}"


# Drop the report store after its dependents and policies after the protected table.
OBJECTS = (
    Object("results", "VIEW", RESULTS_V2),
    Object("results", "VIEW", RESULTS),
    Object("results", "VIEW", "RUN_REPORT_TEST_FIELDS_V1"),
    Object("results", "VIEW", "RUN_REPORT_FIELDS_V1"),
    Object("results", "PROCEDURE", IMPORT_V2),
    Object("results", "PROCEDURE", IMPORT),
    Object("results", "TABLE", "RUN_REPORT_ARTIFACTS_V1"),
    Object("fixture", "TABLE", FIXTURE_TABLE),
    Object("fixture", "MASKING POLICY", MASK),
    Object("fixture", "ROW ACCESS POLICY", ROWS),
    Object("fixture", "TABLE", "TEAM_MEMBERS"),
)
OBJECT_BY_NAME = {obj.name: obj for obj in OBJECTS}
ROW_POLICY = OBJECT_BY_NAME[ROWS]
MASK_POLICY = OBJECT_BY_NAME[MASK]


@contextmanager
def session(config, identity, query_tag):
    import snowflake.connector

    profile = config.profile(identity)
    settings = {key: profile[key] for key in CONNECTION_FIELDS}
    token = github_id_token(config.account)
    with (
        closing(
            snowflake.connector.connect(
                **settings,
                connection_name=None,
                authenticator="WORKLOAD_IDENTITY",
                workload_identity_provider="OIDC",
                token=token,
                paramstyle="qmark",
                login_timeout=25,
                connect_timeout=15,
                request_timeout=40,
                query_timeout=65,
                retry_timeout=30,
                session_parameters={
                    "QUERY_TAG": f"{query_tag}:{identity}",
                    "STATEMENT_TIMEOUT_IN_SECONDS": 60,
                    "USE_CACHED_RESULT": False,
                },
            )
        ) as connection,
        closing(connection.cursor()) as cursor,
    ):
        server = verify_context(cursor, profile)
        yield cursor, server


def render_reference(config, text):
    replacements = {
        "ACCESSDIFF_ACD4.REFERENCE": config.scope("fixture"),
        "'ACCESSDIFF_ACD4'": sql_string(config.namespace),
        "'REFERENCE'": sql_string(config.schemas["fixture"]),
        "'ACCESSDIFF_ACD4_OWNER'": sql_string(config.roles["owner"]),
        **{
            sql_string(name): sql_string(config.users[profile])
            for profile, (name, _) in check_phase.IDENTITIES.items()
        },
    }
    pattern = "|".join(re.escape(token) for token in replacements)
    return re.sub(pattern, lambda match: replacements[match[0]], text)


def row_body(config, revision):
    source = (REFERENCE_SQL / "policies" / f"{revision}.sql").read_text(
        encoding="utf-8"
    )
    return render_reference(
        config, source.split("SET BODY ->", 1)[1].strip().removesuffix(";")
    )


def mask_body():
    source = (REFERENCE_SQL / "10-prepare.sql").read_text(encoding="utf-8")
    pattern = r"AS \(VAL VARCHAR\) RETURNS VARCHAR ->\s*(CASE.*?END);"
    return re.search(pattern, source, flags=re.DOTALL)[1]


def policy_bodies(config, revision):
    row = row_body(config, ROW_LOSS if revision == ROW_LOSS else BASELINE_ROW)
    mask = mask_body()
    if revision == MASK_LOSS:
        # Change only the second synthetic contact.
        mask = mask.replace("CASE", "CASE WHEN VAL = 'synthetic-a-two' THEN VAL", 1)
    return row, mask


def sql_tokens(sql):
    token = r"'(?:[^']|'')*'|[A-Za-z_][A-Za-z_0-9$]*|\d+|::|<>|!=|<=|>=|[^\s]"
    return [
        part if part.startswith("'") else part.upper()
        for part in re.findall(token, sql)
    ]


def marked_result_ddl(config, comment):
    from snowflake.connector.util_text import split_statements

    marker = sql_string(comment)
    table = (RESULTS_SQL / "10-report-artifacts-v1.sql").read_text(encoding="utf-8")
    original_comment = "'AccessDiff v1 sanitized report artifacts'"
    require(
        table.count(original_comment) == 1,
        "The versioned storage table definition changed",
    )
    table = table.replace(original_comment, marker)

    procedures = (
        (RESULTS_SQL / "20-ingest-report-v1.sql").read_text(encoding="utf-8"),
        report_v2.ingest_ddl(),
    )
    signature = "EXECUTE AS OWNER\nAS\n$$"
    require(
        all(procedure.count(signature) == 1 for procedure in procedures),
        "The versioned storage procedure definition changed",
    )
    procedures = [
        procedure.replace(signature, f"COMMENT = {marker}\n{signature}")
        for procedure in procedures
    ]

    views = (
        (RESULTS_SQL / "30-results-v1.sql").read_text(encoding="utf-8")
        + "\n"
        + report_v2.view_ddl()
    )
    views, count = re.subn(
        r"^(CREATE (?:SECURE )?VIEW \w+) AS$",
        rf"\1 COMMENT = {marker} AS",
        views,
        flags=re.MULTILINE,
    )
    require(count == 4, "The versioned result view definitions changed")

    for source in (table, *procedures, views):
        for statement, is_put_or_get in split_statements(
            StringIO(source), remove_comments=True
        ):
            match = re.match(
                r"\s*CREATE (?:SECURE )?(TABLE|PROCEDURE|VIEW) ([A-Z_0-9]+)\b",
                statement,
            )
            require(
                not is_put_or_get and match is not None,
                "Unexpected result store statement",
            )
            kind, name = match.groups()
            obj = OBJECT_BY_NAME.get(name)
            require(
                obj is not None and obj.area == "results" and obj.kind == kind,
                "Unexpected result store object",
            )
            yield (
                statement[: match.start(2)]
                + obj.path(config)
                + statement[match.end(2) :]
            )


def table_info(cursor, config, area, name):
    return cursor.execute(
        f"SELECT TABLE_TYPE, TABLE_OWNER, COMMENT, CREATED FROM {config.namespace}.INFORMATION_SCHEMA.TABLES "
        "WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ?",
        (config.schemas[area], name),
    ).fetchall()


def object_exists(cursor, config, obj, comment):
    """Distinguish a missing object from an object with the reserved name and wrong ownership."""
    owner = config.roles["owner"]
    if obj.kind in {"TABLE", "VIEW"}:
        rows = table_info(cursor, config, obj.area, obj.name)
        expected_type = "BASE TABLE" if obj.kind == "TABLE" else "VIEW"
        valid = len(rows) == 1 and rows[0][:3] == (expected_type, owner, comment)
    elif obj.kind == "PROCEDURE":
        rows = cursor.execute(
            f"SELECT PROCEDURE_OWNER, COMMENT, ARGUMENT_SIGNATURE FROM {config.namespace}.INFORMATION_SCHEMA.PROCEDURES "
            "WHERE PROCEDURE_SCHEMA = ? AND PROCEDURE_NAME = ?",
            (config.schemas[obj.area], obj.name),
        ).fetchall()
        # INFORMATION_SCHEMA includes the argument name on some account versions.
        argument = r"\(\s*(?:REPORT_JSON\s+)?(?:VARCHAR|TEXT|STRING)(?:\(\d+\))?\s*\)"
        valid = (
            len(rows) == 1
            and rows[0][:2] == (owner, comment)
            and bool(re.fullmatch(argument, rows[0][2] or ""))
        )
    else:
        command = (
            "ROW ACCESS POLICIES"
            if obj.kind == "ROW ACCESS POLICY"
            else "MASKING POLICIES"
        )
        show = cursor.execute(
            f"SHOW {command} LIKE '{obj.name}' IN SCHEMA {config.scope(obj.area)}"
        )
        columns = [column.name.lower() for column in show.description]
        records = [dict(zip(columns, row)) for row in show.fetchall()]
        rows = [record for record in records if record["name"] == obj.name]
        valid = len(rows) == 1 and (rows[0]["owner"], rows[0]["comment"]) == (
            owner,
            comment,
        )
    require(not rows or valid, f"Reserved object collision on {obj.name}")
    return bool(rows)


def inventory(cursor, config, comment):
    return tuple(obj for obj in OBJECTS if object_exists(cursor, config, obj, comment))


def check_scope(cursor, config):
    """Check both schema boundaries and the unrelated control object on the verified session."""
    for area in ("fixture", "results"):
        rows = cursor.execute(
            f"SELECT SCHEMA_OWNER, COMMENT, IS_TRANSIENT FROM {config.namespace}.INFORMATION_SCHEMA.SCHEMATA "
            "WHERE CATALOG_NAME = ? AND SCHEMA_NAME = ?",
            (config.namespace, config.schemas[area]),
        ).fetchall()
        require(
            rows == [(config.roles["owner"], config.schema_marker(area), "YES")],
            "Schema owner or deployment marker differs",
        )
    foreign = table_info(cursor, config, "fixture", FOREIGN_TABLE)
    require(
        len(foreign) == 1
        and foreign[0][:3] == ("BASE TABLE", "ACCOUNTADMIN", config.foreign_marker),
        "Foreign control ownership or marker differs",
    )
    value = cursor.execute(
        f"SELECT SENTINEL FROM {config.scope('fixture')}.{FOREIGN_TABLE} LIMIT 2"
    ).fetchall()
    require(value == [(FOREIGN_VALUE,)], "Foreign control contents differ")
    return digest([str(foreign[0][3]), FOREIGN_VALUE])


def reference_policy_records(cursor, config, arguments):
    return cursor.execute(
        "SELECT POLICY_DB, POLICY_SCHEMA, POLICY_NAME, REF_DATABASE_NAME, REF_SCHEMA_NAME, REF_ENTITY_NAME, "
        "REF_ENTITY_DOMAIN, REF_COLUMN_NAME, REF_ARG_COLUMN_NAMES, TAG_NAME, POLICY_STATUS "
        f"FROM TABLE({config.namespace}.INFORMATION_SCHEMA.POLICY_REFERENCES({arguments}))"
    ).fetchall()


def read_attachments(cursor, config):
    db, schema = config.namespace, config.schemas["fixture"]
    ticket = f"{db}.{schema}.{FIXTURE_TABLE}"
    records = reference_policy_records(
        cursor, config, f"REF_ENTITY_NAME => '{ticket}', REF_ENTITY_DOMAIN => 'TABLE'"
    )
    require(
        len(records) == 2,
        "Fixture must have exactly the two expected policy attachments",
    )
    checked = {}
    for record in records:
        (
            policy_db,
            policy_schema,
            name,
            ref_db,
            ref_schema,
            relation,
            domain,
            column,
            args,
            tag,
            status,
        ) = record
        require(
            (policy_db, policy_schema, ref_db, ref_schema, relation, domain, tag)
            == (db, schema, db, schema, FIXTURE_TABLE, "TABLE", None),
            "A policy attachment is outside the fixture",
        )
        valid = (
            name == ROWS
            and column is None
            and status in (None, "ACTIVE")
            and re.findall(r"[A-Z_]+", (args or "").upper()) == ["TEAM_ID", "TICKET_ID"]
        ) or (
            name == MASK
            and column == "CONTACT_VALUE"
            and args is None
            and status == "ACTIVE"
        )
        require(valid and name not in checked, "Unexpected fixture policy binding")
        by_policy = reference_policy_records(
            cursor, config, f"POLICY_NAME => '{db}.{schema}.{name}'"
        )
        require(
            by_policy == [record], "Policy references another object in the owner role"
        )
        checked[name] = record
    return checked


def read_policy_body(cursor, config, policy):
    result = cursor.execute(f"DESCRIBE {policy.kind} {policy.path(config)}")
    fields = [column.name.lower() for column in result.description]
    rows = result.fetchall()
    require(len(rows) == 1, "Policy readback is missing or ambiguous")
    row = dict(zip(fields, rows[0]))
    require(
        row["name"] == policy.name and isinstance(row["body"], str),
        "Unexpected policy metadata",
    )
    return sql_tokens(row["body"])


def read_policy_revision(cursor, config):
    read_attachments(cursor, config)
    actual = (
        read_policy_body(cursor, config, ROW_POLICY),
        read_policy_body(cursor, config, MASK_POLICY),
    )
    for revision in (BASELINE_ROW, ROW_LOSS, MASK_LOSS):
        if actual == tuple(
            sql_tokens(body) for body in policy_bodies(config, revision)
        ):
            return revision
    require(False, "Unrecognized deployed policy bodies")


def prepare(cursor, config, comment):
    foreign = check_scope(cursor, config)
    require(
        not inventory(cursor, config, comment),
        "Reserved objects already exist in the lab",
    )
    result_ddl = tuple(marked_result_ddl(config, comment))
    require(
        len(result_ddl) == sum(obj.area == "results" for obj in OBJECTS),
        "Result installation plan is incomplete",
    )
    marker = sql_string(comment)
    fixture = config.scope("fixture")
    cursor.execute(
        f"CREATE TABLE {fixture}.TEAM_MEMBERS (LOGIN_NAME VARCHAR NOT NULL, TEAM_ID VARCHAR NOT NULL) "
        f"DATA_RETENTION_TIME_IN_DAYS = 0 COMMENT = {marker}"
    )
    cursor.execute(
        f"CREATE TABLE {fixture}.{FIXTURE_TABLE} "
        "(TICKET_ID VARCHAR NOT NULL, TEAM_ID VARCHAR NOT NULL, CONTACT_VALUE VARCHAR NOT NULL) "
        f"DATA_RETENTION_TIME_IN_DAYS = 0 COMMENT = {marker}"
    )
    row, mask = policy_bodies(config, BASELINE_ROW)
    cursor.execute(
        f"CREATE ROW ACCESS POLICY {fixture}.{ROWS} AS "
        f"(TICKET_TEAM VARCHAR, POLICY_TICKET_ID VARCHAR) RETURNS BOOLEAN -> {row} COMMENT = {marker}"
    )
    cursor.execute(
        f"CREATE MASKING POLICY {fixture}.{MASK} AS (VAL VARCHAR) RETURNS VARCHAR -> {mask} COMMENT = {marker}"
    )
    seed = (REFERENCE_SQL / "data-v1.sql").read_text(encoding="utf-8")
    cursor.execute(render_reference(config, seed), num_statements=1)
    cursor.execute(
        f"ALTER TABLE {fixture}.{FIXTURE_TABLE} "
        f"ADD ROW ACCESS POLICY {fixture}.{ROWS} ON (TEAM_ID, TICKET_ID)"
    )
    cursor.execute(
        f"ALTER TABLE {fixture}.{FIXTURE_TABLE} "
        f"MODIFY COLUMN CONTACT_VALUE SET MASKING POLICY {fixture}.{MASK}"
    )
    require(
        read_policy_revision(cursor, config) == BASELINE_ROW,
        "Baseline policy installation differs",
    )
    cursor.execute(
        f"GRANT SELECT ON TABLE {fixture}.{FIXTURE_TABLE} TO ROLE {config.roles['reader']}"
    )

    results = config.scope("results")
    cursor.execute(f"USE SCHEMA {results}")
    try:
        for statement in result_ddl:
            cursor.execute(statement, num_statements=1)
        for procedure in (IMPORT, IMPORT_V2):
            cursor.execute(
                f"GRANT USAGE ON PROCEDURE {results}.{procedure}(VARCHAR) TO ROLE {config.roles['writer']}"
            )
        for view in (RESULTS, RESULTS_V2):
            cursor.execute(
                f"GRANT SELECT ON VIEW {results}.{view} TO ROLE {config.roles['viewer']}"
            )
    finally:
        cursor.execute(f"USE SCHEMA {fixture}")

    require(
        inventory(cursor, config, comment) == OBJECTS,
        "Lab creation did not produce the reserved objects",
    )
    require(
        check_scope(cursor, config) == foreign,
        "Foreign control changed during preparation",
    )
    return foreign


def set_policy_revision(cursor, config, old_revision, new_revision):
    old = policy_bodies(config, old_revision)
    new = policy_bodies(config, new_revision)
    for policy, old_body, new_body in zip((ROW_POLICY, MASK_POLICY), old, new):
        if new_body != old_body:
            cursor.execute(
                f"ALTER {policy.kind} {policy.path(config)} SET BODY -> {new_body}"
            )
    require(
        read_policy_revision(cursor, config) == new_revision,
        "Deployed policy does not match the requested phase",
    )


def apply_phase(cursor, config, comment, phase, foreign):
    require(
        check_scope(cursor, config) == foreign,
        "Foreign control changed before policy verification",
    )
    require(inventory(cursor, config, comment) == OBJECTS, "Lab objects are missing")
    previous = read_policy_revision(cursor, config)
    require(
        previous == BEFORE[phase], "Current policy does not match the preceding phase"
    )
    set_policy_revision(cursor, config, previous, POLICIES[phase])
    return POLICIES[phase]


def restore(cursor, config, comment):
    check_scope(cursor, config)
    present = inventory(cursor, config, comment)
    require(
        all(obj in present for obj in OBJECTS if obj.area == "fixture"),
        "Run fixture is incomplete",
    )
    current = read_policy_revision(cursor, config)
    set_policy_revision(cursor, config, current, BASELINE_ROW)


def remove(cursor, config, comment, foreign, *, require_empty_store=False):
    """Preflight every reserved name before deleting any object."""
    require(
        check_scope(cursor, config) == foreign, "Foreign control changed before cleanup"
    )
    present = inventory(cursor, config, comment)
    report_table = OBJECT_BY_NAME["RUN_REPORT_ARTIFACTS_V1"]
    if require_empty_store and report_table in present:
        found = cursor.execute(
            f"SELECT 1 FROM {report_table.path(config)} LIMIT 1"
        ).fetchone()
        require(
            found is None,
            "A stored report requires verified result readback before cleanup",
        )
    fixture_complete = all(obj in present for obj in OBJECTS if obj.area == "fixture")
    if fixture_complete:
        require(
            read_policy_revision(cursor, config) == BASELINE_ROW,
            "Restore the baseline before cleanup",
        )
    for obj in present:
        require(
            object_exists(cursor, config, obj, comment),
            f"Object changed during cleanup: {obj.name}",
        )
        cursor.execute(obj.drop(config))
        require(
            not object_exists(cursor, config, obj, comment),
            f"Object survived cleanup: {obj.name}",
        )
    require(
        not inventory(cursor, config, comment), "Reserved objects remain after cleanup"
    )
    require(
        check_scope(cursor, config) == foreign, "Foreign control changed during cleanup"
    )
    return len(present)


def verify_result_store(cursor, config, report):
    expected = []
    revisions = report["revisions"]
    results = report["results"]
    required_profiles = set(report["required_profiles"])
    attempted = [row for row in results if row["status"] != "NOT_RUN"]
    reported_profiles = {row["profile"] for row in attempted}
    if report["selected_profile"] is not None:
        reported_profiles.add(report["selected_profile"])
    for row in results:
        context = row["context"] or {}
        expected.append(
            (
                report["status"],
                report["complete"],
                report["tool"]["version"],
                report["tool"]["revision"],
                revisions["data"],
                revisions["expectations"],
                revisions["baseline_policy"],
                revisions["policy"],
                revisions["context"],
                row["profile"],
                row["test_id"],
                row["status"],
                row["diagnostic"],
                context.get("verified"),
                context.get("secondary_roles_disabled"),
                context.get("agent_activated"),
                len(required_profiles),
                len(required_profiles - reported_profiles),
                len(results),
                len(attempted),
                row["profile"] in reported_profiles,
            )
        )
    columns = (
        "SELECT RUN_STATUS, COMPLETE, TOOL_VERSION, TOOL_REVISION, DATA_REVISION, EXPECTATIONS_REVISION, "
        "BASELINE_POLICY_REVISION, POLICY_REVISION, CONTEXT_REVISION, PROFILE, TEST_ID, TEST_STATUS, DIAGNOSTIC, "
        "CONTEXT_VERIFIED, SECONDARY_ROLES_DISABLED, AGENT_ACTIVATED, REQUIRED_PROFILE_COUNT, "
        "MISSING_PROFILE_COUNT, REQUIRED_TEST_COUNT, FINISHED_TEST_COUNT, PROFILE_REPORTED"
    )
    timing_columns = (
        f", SCHEMA_VERSION, TO_CHAR(ATTEMPT_STARTED_AT, '{UTC_FORMAT}'), "
        f"TO_CHAR(ATTEMPT_FINISHED_AT, '{UTC_FORMAT}'), TO_CHAR(FIRST_IMPORTED_AT, '{UTC_FORMAT}'), "
        "PYTHON_VERSION, CONNECTOR_VERSION, SNOWFLAKE_VERSION"
    )
    condition = "WHERE RUN_ID = ? AND ATTEMPT = ? ORDER BY PROFILE, TEST_ID"
    scope = config.scope("results")
    identity = (report["run_id"], report["attempt"])
    expected.sort(key=lambda row: (row[9], row[10]))
    legacy = cursor.execute(
        f"{columns} FROM {scope}.{RESULTS} {condition}", identity
    ).fetchall()
    require(legacy == expected, "Legacy result readback differs")
    rows = cursor.execute(
        f"{columns}{timing_columns} FROM {scope}.{RESULTS_V2} {condition}", identity
    ).fetchall()
    require(
        [row[:-7] for row in rows] == expected,
        "Result readback differs from the archived report",
    )
    version = report["schema_version"]
    imported = rows[0][-4]
    require(
        valid_timestamp(imported) if version == 2 else imported is None,
        "The first import time does not match the stored report version",
    )
    finished_at = report.get("finished_at")
    if report["selected_profile"] is not None and not report["complete"]:
        finished_at = None
    for source, row in zip(
        sorted(results, key=lambda item: (item["profile"], item["test_id"])),
        rows,
        strict=True,
    ):
        runtime = source.get("runtime") or {}
        require(
            row[-7:]
            == (
                version,
                report.get("started_at"),
                finished_at,
                imported,
                runtime.get("python"),
                runtime.get("connector"),
                runtime.get("snowflake"),
            ),
            "Stored timestamps or runtime versions differ",
        )
    return len(rows), imported


def verify_no_results(cursor, config, run_ids):
    scope = config.scope("results")
    placeholders = ", ".join("?" for _ in run_ids)
    for view in (RESULTS, RESULTS_V2):
        count = cursor.execute(
            f"SELECT COUNT(*) FROM {scope}.{view} WHERE RUN_ID IN ({placeholders})",
            tuple(run_ids),
        ).fetchone()
        require(count == (0,), "A rejected report produced result rows")


def current_utc(cursor):
    (value,) = cursor.execute(f"SELECT TO_CHAR(SYSDATE(), '{UTC_FORMAT}')").fetchone()
    require(valid_timestamp(value), "Missing Snowflake UTC timestamp")
    return value


def verify_result_permissions(cursor, config, *, writer):
    from snowflake.connector.errors import Error

    scope = config.scope("results")
    denied(cursor, f"SELECT 1 FROM {scope}.RUN_REPORT_ARTIFACTS_V1 WHERE 1=0", Error)
    if writer:
        denied(cursor, f"SELECT 1 FROM {scope}.{RESULTS_V2} WHERE 1=0", Error)
    else:
        denied(cursor, f"CALL {scope}.{IMPORT_V2}(?)", Error, ("{}",))


def import_report(cursor, config, report, *, version):
    payload = json.dumps(report, ensure_ascii=True, separators=(",", ":"))
    procedure = IMPORT_V2 if version == 2 else IMPORT
    return cursor.execute(
        f"CALL {config.scope('results')}.{procedure}(?)", (payload,)
    ).fetchone()


def store_report(cursor, config, report):
    response = import_report(cursor, config, report, version=report["schema_version"])
    require(response == ("ACCEPTED",), "Result store rejected the report")
