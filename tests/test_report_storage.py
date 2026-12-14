"""Check the deployed report handler and the result projection on synthetic reports."""

import copy
import hashlib
import json
import re
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import Mock

from jsonschema import Draft202012Validator

from examples.results import report_v2

from examples.results.check_storage import (
    REFERENCE_OUTCOMES,
    VerificationError,
    denied,
    verify_outcome,
)

ROOT = Path(__file__).resolve().parents[1]
SQL = ROOT / "examples/results/sql"


def reference(name):
    return json.loads(
        (ROOT / "examples/reports" / f"{name}.json").read_text(encoding="utf-8")
    )


def profile_report(report, alias):
    shard = copy.deepcopy(report)
    shard.update(selected_profile=alias, status="INCOMPLETE", complete=False)
    for result in shard["results"]:
        if result["profile"] != alias:
            result.update(
                status="NOT_RUN", diagnostic=None, context=None, query_id=None
            )
    return shard


class BoolOr:
    def __init__(self):
        self.result = None

    def step(self, value):
        if value is not None:
            self.result = bool(value) or bool(self.result)

    def finalize(self):
        return self.result


def sqlite_sql(sql):
    """Adapt only the Snowflake syntax used by the local view harness."""
    sql = sql.replace("CREATE SECURE VIEW", "CREATE VIEW")
    sql = sql.replace(
        "FROM RUN_REPORT_FIELDS_V1 r, LATERAL FLATTEN(INPUT => r.TEST_RESULTS) f",
        "FROM RUN_REPORT_FIELDS_V1 r, json_each(r.TEST_RESULTS) f",
    )
    sql = sql.replace(
        "FROM receipts r, LATERAL FLATTEN(INPUT => r.TEST_RESULTS) f",
        "FROM receipts r, json_each(r.TEST_RESULTS) f",
    )
    sql = re.sub(
        r"\b(REPORT|f\.VALUE):([a-z_.]+)::(?:VARCHAR|BOOLEAN|ARRAY|NUMBER)",
        r"json_extract(\1, '$.\2')",
        sql,
    )
    sql = sql.replace("IFF(", "IIF(")
    original = """  SELECT r.RUN_ID, r.ATTEMPT, r.TOOL_VERSION, r.TOOL_REVISION, r.DATA_REVISION,
         r.EXPECTATIONS_REVISION, r.BASELINE_POLICY_REVISION, r.POLICY_REVISION, r.CONTEXT_REVISION
"""
    # SQLite filters window functions through an outer select.
    sql = sql.replace(
        original,
        "  SELECT * FROM (\n"
        + original.rstrip()
        + ",\n      ROW_NUMBER() OVER (PARTITION BY r.RUN_ID, r.ATTEMPT ORDER BY r.REPORT_SHA256) AS pos\n",
    )
    sql = sql.replace(
        "  QUALIFY ROW_NUMBER() OVER (PARTITION BY r.RUN_ID, r.ATTEMPT ORDER BY r.REPORT_SHA256) = 1",
        "  ) WHERE pos = 1",
    )
    return sql


class LocalSession:
    def __init__(self, database):
        self.database = database
        self.last_insert = None
        self.calls = 0

    def sql(self, sql, params):
        self.calls += 1
        self.last_insert = (sql, params)
        return self

    def collect(self):
        statement, binds = self.last_insert
        statement = statement.replace("TO_NUMBER(?, 38, 0)", "CAST(? AS INTEGER)")
        statement = statement.replace("PARSE_JSON(?)", "json(?)")
        statement = statement.replace(
            "OBJECT_INSERT(incoming.report::OBJECT, 'imported_at',",
            "json_insert(incoming.report, '$.imported_at',",
        )
        return self.database.execute(statement, binds).fetchall()


def install_local_store(connection, *, clock=None):
    connection.create_aggregate("BOOLOR_AGG", 1, BoolOr)
    connection.executescript(
        (SQL / "10-report-artifacts-v1.sql").read_text().split("\nCOMMENT =")[0] + ";"
    )
    connection.executescript(sqlite_sql((SQL / "30-results-v1.sql").read_text()))
    if clock is not None:
        # The local harness keeps the validated UTC representation as text.
        connection.create_function("SYSDATE", 0, clock)
        connection.create_function("TO_CHAR", 2, lambda value, _: value)
        connection.create_function("TO_TIMESTAMP_NTZ", 2, lambda value, _: value)
        connection.executescript(sqlite_sql(report_v2.view_ddl()))


def load_handler(source, name):
    namespace = {}
    exec(compile(source.split("$$")[1], name, "exec"), namespace)
    return namespace[name]


class AccessCheckTests(unittest.TestCase):
    def test_denial_requires_a_privilege_or_object_visibility_error(self):
        class SnowflakeError(Exception):
            def __init__(self, number, state):
                self.errno = number
                self.sqlstate = state

        for number, state in (
            (2003, "02000"),
            (2003, "42S02"),
            (3001, "42501"),
            (2141, "42601"),
        ):
            with self.subTest(state=state):
                cursor = Mock()
                cursor.execute.side_effect = SnowflakeError(number, state)
                denied(cursor, "SELECT 1", SnowflakeError)

        for number, state in ((1003, "42000"), (606, "57P03"), (250001, "08001")):
            with self.subTest(state=state):
                cursor = Mock()
                cursor.execute.side_effect = SnowflakeError(number, state)
                with self.assertRaises(VerificationError):
                    denied(cursor, "SELECT 1", SnowflakeError)

        with self.assertRaises(VerificationError):
            denied(Mock(), "SELECT 1", SnowflakeError)


class ReportStorageTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        install_local_store(self.db)
        self.session = LocalSession(self.db)
        source = (SQL / "20-ingest-report-v1.sql").read_text()
        self.handler = {}
        exec(
            compile(source.split("$$")[1], "INGEST_RUN_REPORT_V1", "exec"), self.handler
        )
        self.ingest = self.handler["ingest"]

    def post(self, report):
        return self.ingest(self.session, json.dumps(report))

    def rows(self, run_id, attempt=2):
        return self.db.execute(
            "SELECT * FROM RESULTS_V1 WHERE RUN_ID = ? AND ATTEMPT = ? ORDER BY PROFILE, TEST_ID",
            (run_id, attempt),
        ).fetchall()

    def test_reference_artifacts_preserve_outcome_context_and_revisions(self):
        for name in ("pass", "fail", "error", "incomplete"):
            with self.subTest(name=name):
                report = reference(name)
                self.assertEqual(self.post(report), "ACCEPTED")
                actual = self.rows(report["run_id"])
                verify_outcome(actual, *REFERENCE_OUTCOMES[name])
                for row, result in zip(
                    actual,
                    sorted(report["results"], key=lambda t: t["profile"]),
                    strict=True,
                ):
                    self.assertEqual(row["RUN_STATUS"], report["status"])
                    self.assertEqual(bool(row["COMPLETE"]), report["complete"])
                    self.assertEqual(row["TEST_STATUS"], result["status"])
                    self.assertEqual(row["DIAGNOSTIC"], result["diagnostic"])
                    self.assertEqual(row["TOOL_REVISION"], report["tool"]["revision"])
                    self.assertEqual(row["DATA_REVISION"], report["revisions"]["data"])
                    self.assertEqual(
                        row["EXPECTATIONS_REVISION"],
                        report["revisions"]["expectations"],
                    )
                    self.assertEqual(
                        row["BASELINE_POLICY_REVISION"],
                        report["revisions"]["baseline_policy"],
                    )
                    self.assertEqual(
                        row["POLICY_REVISION"], report["revisions"]["policy"]
                    )
                    self.assertEqual(
                        row["CONTEXT_REVISION"], report["revisions"]["context"]
                    )
                    self.assertEqual(
                        row["AGENT_ACTIVATED"],
                        result["context"]["agent_activated"]
                        if result["context"]
                        else None,
                    )

    def test_general_suite_diagnostics_fit_the_v1_schema_and_storage(self):
        validator = Draft202012Validator(
            json.loads((ROOT / "docs/run-report-v1.schema.json").read_text())
        )
        for index, diagnostic in enumerate(
            (
                "COLUMN_NAMES_MISMATCH",
                "ROW_KEYS_MISMATCH",
                "ROW_VALUES_MISMATCH",
                "ACCESS_DENIED",
                "UNEXPECTED_ACCESS",
            )
        ):
            with self.subTest(diagnostic=diagnostic):
                report = reference("fail")
                report["run_id"] = f"general-{index}"
                for case in report["results"]:
                    if case["status"] == "FAIL":
                        case["diagnostic"] = diagnostic
                validator.validate(report)
                self.assertEqual(self.post(report), "ACCEPTED")
                stored = self.rows(report["run_id"])
                self.assertEqual(
                    {
                        row["DIAGNOSTIC"]
                        for row in stored
                        if row["TEST_STATUS"] == "FAIL"
                    },
                    {diagnostic},
                )

    def test_live_verifier_checks_the_number_of_each_outcome(self):
        report = reference("fail")
        failed = next(row for row in report["results"] if row["status"] == "FAIL")
        failed.update(status="PASS", diagnostic=None)
        self.assertEqual(self.post(report), "ACCEPTED")
        with self.assertRaises(VerificationError):
            verify_outcome(self.rows(report["run_id"]), *REFERENCE_OUTCOMES["fail"])

    def test_checkpoint_shards_and_reordered_replays_leave_one_row_per_test(self):
        reference_report = reference("pass")
        run_id = reference_report["run_id"]
        first = profile_report(reference_report, "a_agent")
        self.assertEqual(self.post(first), "ACCEPTED")
        first["required_profiles"].reverse()
        first["results"].reverse()
        self.assertEqual(self.post(first), "ACCEPTED")
        self.assertEqual(
            self.db.execute("SELECT COUNT(*) FROM RUN_REPORT_ARTIFACTS_V1").fetchone()[
                0
            ],
            1,
        )
        initial = self.rows(run_id)
        self.assertEqual(
            {row["PROFILE"] for row in initial if not row["PROFILE_REPORTED"]},
            {"a_service", "b_service"},
        )
        self.assertEqual({row["RUN_STATUS"] for row in initial}, {"INCOMPLETE"})
        self.assertEqual({row["MISSING_PROFILE_COUNT"] for row in initial}, {2})

        # A concurrent receipt may bypass the INSERT check. Manually duplicate
        # it to exercise the reducer independently of sequential write behavior.
        self.db.execute(
            "INSERT INTO RUN_REPORT_ARTIFACTS_V1 SELECT * FROM RUN_REPORT_ARTIFACTS_V1"
        )
        for profile in ("b_service", "a_service"):
            self.assertEqual(
                self.post(profile_report(reference_report, profile)), "ACCEPTED"
            )
        final = self.rows(run_id)
        self.assertEqual(len(final), 3)
        self.assertEqual({row["RUN_STATUS"] for row in final}, {"PASS"})
        self.assertEqual({row["REQUIRED_TEST_COUNT"] for row in final}, {3})
        self.assertEqual({row["MISSING_PROFILE_COUNT"] for row in final}, {0})
        self.assertTrue(all(row["PROFILE_REPORTED"] for row in final))

    def test_profile_report_without_a_terminal_test_is_still_incomplete(self):
        report = reference("incomplete")
        agent = next(t for t in report["results"] if t["profile"] == "a_agent")
        agent.update(status="NOT_RUN", context=None)
        self.assertEqual(self.post(report), "ACCEPTED")
        rows = self.rows(report["run_id"])
        self.assertEqual({r["FINISHED_TEST_COUNT"] for r in rows}, {0})
        self.assertEqual({r["MISSING_PROFILE_COUNT"] for r in rows}, {2})
        self.assertEqual({r["TEST_STATUS"] for r in rows}, {"NOT_RUN"})
        self.assertEqual({r["RUN_STATUS"] for r in rows}, {"INCOMPLETE"})

    def test_distinct_attempt_history_uses_the_previous_stored_attempt(self):
        report = reference("pass")
        run_id = report["run_id"]
        for attempt in (5, 2, 1):
            report["attempt"] = attempt
            self.assertEqual(self.post(report), "ACCEPTED")
        self.assertEqual({r["PREVIOUS_ATTEMPT"] for r in self.rows(run_id, 5)}, {2})
        self.assertEqual({r["PREVIOUS_ATTEMPT"] for r in self.rows(run_id, 2)}, {1})
        self.assertEqual({r["PREVIOUS_ATTEMPT"] for r in self.rows(run_id, 1)}, {None})

    def test_disagreeing_manifest_or_revisions_do_not_combine_into_success(self):
        good = reference("pass")
        changed = copy.deepcopy(good)
        self.assertEqual(self.post(good), "ACCEPTED")
        changed["revisions"]["context"] = "profiles-v2"
        self.assertEqual(self.post(changed), "ACCEPTED")
        rows = self.rows(good["run_id"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["RUN_STATUS"], "INCOMPLETE")
        self.assertEqual(rows[0]["RUN_DIAGNOSTIC"], "PLAN_CONFLICT")
        self.assertIsNone(rows[0]["TEST_ID"])
        self.assertIsNone(rows[0]["CONTEXT_REVISION"])

    def test_conflicting_terminal_results_keep_one_test_row_and_deny_success(self):
        good = reference("pass")
        self.assertEqual(self.post(good), "ACCEPTED")
        changed = reference("fail")
        changed.update(run_id=good["run_id"], revisions=good["revisions"])
        self.assertEqual(self.post(changed), "ACCEPTED")
        rows = self.rows(good["run_id"])
        self.assertEqual(len(rows), 3)
        self.assertEqual({r["RUN_DIAGNOSTIC"] for r in rows}, {"RESULT_CONFLICT"})
        self.assertEqual({r["RUN_STATUS"] for r in rows}, {"INCOMPLETE"})
        self.assertEqual(
            [r["TEST_STATUS"] for r in rows], ["CONFLICT", "CONFLICT", "PASS"]
        )

    def test_startup_error_is_visible_and_blocks_completion_for_same_attempt(self):
        report = reference("pass")
        start_error = copy.deepcopy(report)
        start_error.update(
            complete=False,
            status="INCOMPLETE",
            run_error="CONFIGURATION_ERROR",
            required_profiles=[],
            results=[],
        )
        for field in ("data", "expectations", "baseline_policy"):
            start_error["revisions"][field] = None
        self.assertEqual(self.post(start_error), "ACCEPTED")
        (row,) = self.rows(report["run_id"])
        self.assertEqual(row["RUN_STATUS"], "INCOMPLETE")
        self.assertEqual(row["RUN_DIAGNOSTIC"], "CONFIGURATION_ERROR")
        self.assertIsNone(row["PROFILE"])
        self.assertEqual(self.post(report), "ACCEPTED")
        self.assertEqual(
            {r["RUN_STATUS"] for r in self.rows(report["run_id"])}, {"INCOMPLETE"}
        )
        report["attempt"] += 1
        self.assertEqual(self.post(report), "ACCEPTED")
        self.assertEqual(
            {r["RUN_STATUS"] for r in self.rows(report["run_id"], report["attempt"])},
            {"PASS"},
        )

    def test_invalid_or_internal_input_never_reaches_storage(self):
        changes = (
            lambda r: r.update(schema_version=True),
            lambda r: r.update(schema_version=2),
            lambda r: r.update(attempt=True),
            lambda r: r.update(attempt=10**38),
            lambda r: r.update(visibility="internal"),
            lambda r: r.update(raw_sql="PRIVATE_SQL_OR_SECRET_MARKER"),
            lambda r: r["tool"].update(version="PRIVATE CREDENTIAL"),
            lambda r: r["required_profiles"].pop(),
            lambda r: r["required_profiles"].append("b_service"),
            lambda r: r["results"].append(r["results"][0]),
            lambda r: r["results"][0].update(
                query_id="00000000-0000-0000-0000-000000000001"
            ),
            lambda r: r["results"][0].update(contact_value="PRIVATE_CONTACT"),
            lambda r: r["results"][0]["context"].update(secondary_roles_disabled=1),
            lambda r: r["results"][0].update(
                status="FAIL", diagnostic="PRIVATE_RAW_EXCEPTION"
            ),
            lambda r: r.update(selected_profile="a_service"),
            lambda r: r.update(status="INCOMPLETE", complete=False),
        )
        for change in changes:
            with self.subTest(change=change):
                report = reference("pass")
                change(report)
                self.assertEqual(self.post(report), "INVALID_REPORT")
        invalid = '{"run_id": "a", "run_id": "b"}'
        self.assertEqual(self.ingest(self.session, invalid), "INVALID_REPORT")
        valid = json.dumps(reference("pass"))
        self.assertEqual(
            self.ingest(
                self.session,
                valid.replace(
                    '"schema_version": 1', '"schema_version": 1, "schema_version": 1'
                ),
            ),
            "INVALID_REPORT",
        )
        self.assertEqual(self.session.calls, 0)

    def test_write_uses_bind_parameters_and_a_normalized_payload(self):
        report = reference("pass")
        self.assertEqual(self.post(report), "ACCEPTED")
        statement, binds = self.session.last_insert
        self.assertNotIn(report["run_id"], statement)
        self.assertEqual(statement.count("?"), 5)
        self.assertEqual(binds[:2], [report["run_id"], str(report["attempt"])])
        self.assertEqual(
            binds[2], hashlib.sha256(binds[-1].encode("ascii")).hexdigest()
        )
        self.assertTrue(
            all("query_id" not in t for t in json.loads(binds[-1])["results"])
        )
        columns = self.rows(report["run_id"])[0].keys()
        self.assertEqual(
            columns,
            [
                "RUN_ID",
                "ATTEMPT",
                "PREVIOUS_ATTEMPT",
                "SCHEMA_VERSION",
                "TOOL_VERSION",
                "TOOL_REVISION",
                "DATA_REVISION",
                "EXPECTATIONS_REVISION",
                "BASELINE_POLICY_REVISION",
                "POLICY_REVISION",
                "CONTEXT_REVISION",
                "RUN_STATUS",
                "COMPLETE",
                "RUN_DIAGNOSTIC",
                "REQUIRED_PROFILE_COUNT",
                "MISSING_PROFILE_COUNT",
                "REQUIRED_TEST_COUNT",
                "FINISHED_TEST_COUNT",
                "PROFILE",
                "PROFILE_REPORTED",
                "TEST_ID",
                "TEST_STATUS",
                "DIAGNOSTIC",
                "CONTEXT_VERIFIED",
                "SECONDARY_ROLES_DISABLED",
                "AGENT_ACTIVATED",
            ],
        )
