"""Verify the versioned result store in the disposable Snowflake lab."""

import argparse
import copy
import json
import logging
import sys
import tomllib
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Barrier

from baremon_access_regression.session import secondary_roles_disabled

SQL = Path(__file__).with_name("sql")
REPORTS = Path(__file__).resolve().parents[1] / "reports"
WAREHOUSE = "BAREMON_ACCESS_REFERENCE_WH"
OWNER = "BAREMON_ACCESS_RESULTS_OWNER"
WRITER = "BAREMON_ACCESS_RESULTS_WRITER"
VIEWER = "BAREMON_ACCESS_RESULTS_VIEWER"
LAB_READER = "BAREMON_ACCESS_REFERENCE_READER"
PROC = "BAREMON_ACCESS_RESULTS.REPORTING.INGEST_RUN_REPORT_V1"
RESULTS = "BAREMON_ACCESS_RESULTS.REPORTING.RESULTS_V1"
ARTIFACTS = "BAREMON_ACCESS_RESULTS.REPORTING.RUN_REPORT_ARTIFACTS_V1"
PRIVATE_FIELDS = "BAREMON_ACCESS_RESULTS.REPORTING.RUN_REPORT_FIELDS_V1"
TICKETS = "BAREMON_ACCESS_REFERENCE.REFERENCE.TICKETS"
COLUMNS = """RUN_ID, ATTEMPT, PREVIOUS_ATTEMPT, SCHEMA_VERSION, TOOL_VERSION,
TOOL_REVISION, DATA_REVISION, EXPECTATIONS_REVISION, BASELINE_POLICY_REVISION,
POLICY_REVISION, CONTEXT_REVISION, RUN_STATUS, COMPLETE, RUN_DIAGNOSTIC,
REQUIRED_PROFILE_COUNT, MISSING_PROFILE_COUNT, REQUIRED_TEST_COUNT,
FINISHED_TEST_COUNT, PROFILE, PROFILE_REPORTED, TEST_ID, TEST_STATUS,
DIAGNOSTIC, CONTEXT_VERIFIED, SECONDARY_ROLES_DISABLED, AGENT_ACTIVATED""".replace(
    "\n", " "
).split(", ")
BASE_SQL = f"SELECT * FROM {RESULTS} WHERE RUN_ID = ? AND ATTEMPT = ? ORDER BY PROFILE, TEST_ID"
REFERENCE_OUTCOMES = {
    "pass": ("PASS", 0, ("PASS", "PASS", "PASS")),
    "fail": ("FAIL", 0, ("FAIL", "FAIL", "PASS")),
    "error": ("ERROR", 0, ("ERROR", "PASS", "PASS")),
    "incomplete": ("INCOMPLETE", 2, ("NOT_RUN", "NOT_RUN", "PASS")),
}


class VerificationError(RuntimeError):
    pass


def require(condition):
    if not condition:
        raise VerificationError


def ad_hoc_report(name, run_id, attempt=1):
    report = json.loads((REPORTS / f"{name}.json").read_text(encoding="utf-8"))
    report.update(run_id=run_id, attempt=attempt)
    return report


def select_profile(report, alias):
    shard = copy.deepcopy(report)
    shard.update(selected_profile=alias, status="INCOMPLETE", complete=False)
    for result in shard["results"]:
        if result["profile"] != alias:
            result.update(
                status="NOT_RUN", diagnostic=None, context=None, query_id=None
            )
    return shard


@contextmanager
def session(connect, config, role, tag, account):
    with (
        closing(
            connect(
                **dict(config, role=role, warehouse=WAREHOUSE),
                application="BAREMON_ACCESS_RESULTS_PROOF",
                paramstyle="qmark",
                login_timeout=25,
                network_timeout=80,
                session_parameters={
                    "QUERY_TAG": tag,
                    "USE_CACHED_RESULT": False,
                    "STATEMENT_TIMEOUT_IN_SECONDS": 55,
                    "LOCK_TIMEOUT": 30,
                },
            )
        ) as conn,
        closing(conn.cursor()) as cursor,
    ):
        cursor.execute("USE SECONDARY ROLES NONE")
        active_account, active_role, secondary = cursor.execute(
            "SELECT CURRENT_ACCOUNT_NAME(), CURRENT_ROLE(), CURRENT_SECONDARY_ROLES()"
        ).fetchone()
        require(
            active_account == account
            and active_role == role
            and secondary_roles_disabled(secondary)
        )
        yield cursor


def post(cursor, report):
    payload = json.dumps(report, ensure_ascii=True, separators=(",", ":"))
    return cursor.execute(f"CALL {PROC}(?)", (payload,)).fetchone()[0]


def rows(cursor, run_id, attempt=1):
    reply = cursor.execute(BASE_SQL, (run_id, attempt))
    require([d.name for d in reply.description] == COLUMNS)
    return reply.fetchall()


def verify_outcome(rows, status, missing, statuses):
    require(sorted(row[21] for row in rows) == sorted(statuses))
    require({row[11] for row in rows} == {status})
    require({row[12] for row in rows} == {status != "INCOMPLETE"})
    require({row[15] for row in rows} == {missing})


def denied(cursor, sql, database_error, bindings=None):
    try:
        cursor.execute(sql, bindings)
    except database_error as error:
        # Positive checks through authorized roles establish object existence.
        # Snowflake may hide the object from a role without USAGE or SELECT.
        require(
            error.sqlstate == "42501"
            or (error.errno, error.sqlstate)
            in {
                (2003, "02000"),
                (2003, "42S02"),
                (2043, "02000"),
                (2141, "42601"),
            }
        )
    else:
        raise VerificationError


def prove(connect, database_error, config, tag, label, account):
    def role_session(role):
        return session(connect, config, role, tag, account)

    run_id = label + "-pass"
    full = ad_hoc_report("pass", run_id)
    with role_session(WRITER) as writer:
        require(post(writer, full) == "ACCEPTED")
        require(post(writer, full) == "ACCEPTED")
        for example in ("fail", "error", "incomplete"):
            require(
                post(writer, ad_hoc_report(example, f"{label}-{example}")) == "ACCEPTED"
            )
        require(post(writer, ad_hoc_report("pass", run_id, 2)) == "ACCEPTED")
        invalid = ad_hoc_report("pass", label + "-rejected")
        invalid["results"][0]["contact_value"] = "PRIVATE_CONTACT"
        require(post(writer, invalid) == "INVALID_REPORT")
        invalid["results"][0].pop("contact_value")
        invalid["visibility"] = "internal"
        invalid["results"][0]["query_id"] = "00000000-0000-0000-0000-000000000001"
        require(post(writer, invalid) == "INVALID_REPORT")
        denied(writer, f"SELECT 1 FROM {ARTIFACTS} WHERE 1=0", database_error)
        denied(writer, f"DELETE FROM {ARTIFACTS} WHERE 1=0", database_error)
        denied(writer, f"SELECT 1 FROM {RESULTS} WHERE 1=0", database_error)
        denied(writer, f"SELECT 1 FROM {TICKETS} WHERE 1=0", database_error)
    print("PASS writer import, replay, rejection and grant boundary")

    with role_session(VIEWER) as viewer:
        for example, expected in REFERENCE_OUTCOMES.items():
            verify_outcome(rows(viewer, f"{label}-{example}"), *expected)
        pending = rows(viewer, f"{label}-incomplete")
        require(
            {row[18] for row in pending if not row[19]} == {"a_service", "b_service"}
        )
        retry = rows(viewer, run_id, 2)
        verify_outcome(retry, "PASS", 0, ["PASS"] * 3)
        require({row[2] for row in retry} == {1})
        require(not rows(viewer, f"{label}-rejected"))
        denied(viewer, f"SELECT 1 FROM {ARTIFACTS} WHERE 1=0", database_error)
        denied(viewer, f"SELECT 1 FROM {PRIVATE_FIELDS} WHERE 1=0", database_error)
        denied(viewer, f"SELECT 1 FROM {TICKETS} WHERE 1=0", database_error)
        denied(viewer, f"CALL {PROC}(?)", database_error, ("{}",))
    print("PASS viewer coverage, outcomes, previous attempt and grant boundary")

    with role_session(LAB_READER) as reader:
        # WHERE FALSE proves object access without returning any ticket.
        require(
            not reader.execute(f"SELECT TICKET_ID FROM {TICKETS} WHERE 1=0").fetchall()
        )
        denied(reader, f"SELECT 1 FROM {RESULTS} WHERE 1=0", database_error)
        denied(reader, f"CALL {PROC}(?)", database_error, ("{}",))
    print("PASS fixture reader can read only its own test surface")

    shard_run = label + "-shards"
    report = ad_hoc_report("pass", shard_run)
    aliases = ("a_agent", "a_service", "b_service", "a_agent")
    all_ready = Barrier(len(aliases))

    def import_profile(alias):
        with role_session(WRITER) as writer:
            all_ready.wait(timeout=45)
            require(post(writer, select_profile(report, alias)) == "ACCEPTED")

    with ThreadPoolExecutor(max_workers=len(aliases)) as threads:
        list(threads.map(import_profile, aliases))
    with role_session(VIEWER) as viewer:
        verify_outcome(rows(viewer, shard_run), "PASS", 0, ["PASS"] * 3)
    print("PASS concurrent shard imports and overlap leave one result per test")


def object_exists(cursor, statement, name):
    results = cursor.execute(statement)
    fields = [column.name.lower() for column in results.description]
    index = fields.index("name")
    return any(row[index] == name for row in results)


def provision(connect, config, tag, account):
    with session(connect, config, "ACCOUNTADMIN", tag, account) as admin:
        require(object_exists(admin, f"SHOW WAREHOUSES LIKE '{WAREHOUSE}'", WAREHOUSE))
        require(
            not object_exists(
                admin,
                "SHOW DATABASES LIKE 'BAREMON_ACCESS_RESULTS'",
                "BAREMON_ACCESS_RESULTS",
            )
        )
        for role in (OWNER, WRITER, VIEWER):
            require(not object_exists(admin, f"SHOW ROLES LIKE '{role}'", role))

        # Keep the role changes in the bootstrap script in the same session.
        with (SQL / "00-provision-lab.sql").open(encoding="utf-8") as script:
            for cursor in admin.connection.execute_stream(script, remove_comments=True):
                cursor.close()
    with session(connect, config, OWNER, tag, account) as owner:
        owner.execute("USE SCHEMA BAREMON_ACCESS_RESULTS.REPORTING")
        for name in (
            "10-report-artifacts-v1.sql",
            "20-ingest-report-v1.sql",
            "30-results-v1.sql",
            "40-grant-lab.sql",
        ):
            path = SQL / name
            with path.open(encoding="utf-8") as script:
                for cursor in owner.connection.execute_stream(
                    script, remove_comments=True
                ):
                    cursor.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--connections", type=Path, required=True, help="private connections TOML"
    )
    parser.add_argument(
        "--connection", required=True, help="name of lab test operator profile"
    )
    parser.add_argument(
        "--expected-account",
        required=True,
        help="exact CURRENT_ACCOUNT_NAME() of the lab",
    )
    parser.add_argument(
        "--provision",
        action="store_true",
        help="install the objects without running the proof",
    )
    args = parser.parse_args()
    phase = "configuration"
    logging.disable(logging.CRITICAL)
    try:
        from snowflake.connector import connect
        from snowflake.connector.errors import DatabaseError

        connections_file = args.connections.resolve()
        document = tomllib.loads(connections_file.read_text(encoding="utf-8"))
        profile = document.get("connections", document)[args.connection]
        # The connector resolves credentials without exposing them in output.
        require(isinstance(profile, dict) and "account" in profile)
        expected_account = args.expected_account.upper()
        config = {
            "connection_name": args.connection,
            "connections_file_path": str(connections_file),
        }
        label = "result-store-check-" + uuid.uuid4().hex
        tag = label + "-verification"
        if args.provision:
            phase = "lab provisioning"
            provision(connect, config, tag, expected_account)
            print("PASS installed versioned result objects")
            return 0
        phase = "Snowflake result store verification"
        prove(connect, DatabaseError, config, tag, label, expected_account)
    except (Exception, KeyboardInterrupt) as error:
        # Keep stable error codes for the operator.
        # The exception text may include session data or internal identifiers.
        sqlstate = str(getattr(error, "sqlstate", ""))
        errno = getattr(error, "errno", None)
        code = (
            f" ({sqlstate}/{errno})"
            if sqlstate.isalnum() and isinstance(errno, int)
            else ""
        )
        print(f"ERROR {phase}{code}", file=sys.stderr)
        return 2
    print(f"Verification run: {label}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
