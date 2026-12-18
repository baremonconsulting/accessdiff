"""Exercise the standalone report commands with synthetic reports and a local store."""

import hashlib
import json
import sqlite3
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from types import ModuleType
from unittest.mock import Mock, call, patch

from local_result_store import SQL, LocalSession, install_local_store, load_handler

from baremon_access_regression.cli import main
from baremon_access_regression.report import CaseResult, RunReport
from baremon_access_regression.session import CONTEXT_SQL
from baremon_access_regression.suite import load_suite
from examples.results import report_v2

FLAGS = {"ordinary": False, "agent": True}
REVISION = "a" * 40
PRODUCER_VERSION = "0.1.0"
RUN_ID = "synthetic-command-run"
REVISIONS = {
    "data": "data-v1",
    "expectations": "expectations-v1",
    "baseline_policy": "baseline-v1",
}
RUNTIME = {"python": "3.12.16", "connector": "5.3.0", "snowflake": "10.44.101"}
TIMES = {
    "ordinary": ("2026-01-02T03:04:05.000000Z", "2026-01-02T03:04:06.000000Z"),
    "agent": ("2026-01-02T03:04:07.000000Z", "2026-01-02T03:04:08.000000Z"),
}
WRITER = {
    "account": "EXAMPLE_ORG-EXAMPLE_ACCOUNT",
    "user": "EXAMPLE_WRITER",
    "user_type": "SERVICE",
    "role": "EXAMPLE_RESULTS_WRITER",
    "warehouse": "EXAMPLE_WH",
    "database": "EXAMPLE_DB",
    "schema": "REPORTING",
}
SCOPE = "EXAMPLE_DB.REPORTING"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ReportCommandsTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.suite_path = self.root / "suite.yaml"
        (self.root / "query.sql").write_text("SELECT 1 AS ITEM_ID\n", encoding="utf-8")
        self.suite_path.write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "revisions": REVISIONS,
                    "tests": [
                        {
                            "id": f"{name}-items",
                            "profile": name,
                            "query": "query.sql",
                            "expect": {
                                "kind": "rows",
                                "columns": {"ITEM_ID": "integer"},
                                "key": ["ITEM_ID"],
                                "rows": [{"ITEM_ID": 1}],
                            },
                        }
                        for name in FLAGS
                    ],
                }
            ),
            encoding="utf-8",
        )
        self.suite = load_suite(self.suite_path)
        self.writer_path = self.root / "writer.toml"
        self.write_writer()
        self.connections_path = self.root / "connections.toml"
        self.connections_path.write_text(
            '[writer]\nrole = "EXAMPLE_RESULTS_WRITER"\n', encoding="utf-8"
        )
        connector = ModuleType("snowflake.connector")
        self.connect = Mock()
        connector.connect = self.connect
        snowflake = ModuleType("snowflake")
        snowflake.connector = connector
        patcher = patch.dict(
            sys.modules, {"snowflake": snowflake, "snowflake.connector": connector}
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def write_writer(self, name="writer", **overrides):
        fields = {**WRITER, **overrides}
        self.writer_path.write_text(
            f"[profiles.{name}]\n"
            + "\n".join(
                f"{key} = {json.dumps(value)}" for key, value in fields.items()
            ),
            encoding="utf-8",
        )

    def planned(self, path, version, selected=None):
        report = RunReport(
            path,
            run_id=RUN_ID,
            attempt=2,
            tool_revision=REVISION,
            policy_revision="baseline-v1",
            context_revision="context-v1",
            include_query_ids=False,
            report_version=version,
        )
        report.tool_version = PRODUCER_VERSION
        report.plan(self.suite, selected)
        return report

    def shard(self, name, version, status="PASS", marker=True, run_error=None):
        directory = Path(mkdtemp(dir=self.root))
        report = self.planned(directory / "report.json", version, name)
        result = CaseResult(
            status,
            agent_activated=FLAGS[name],
            runtime=RUNTIME if version == 2 else None,
        )
        if status == "FAIL":
            result = CaseResult(
                status,
                "ROW_COUNT_MISMATCH",
                FLAGS[name],
                runtime=RUNTIME if version == 2 else None,
            )
        elif status == "ERROR":
            diagnostic = (
                "INTERRUPTED" if run_error == "INTERRUPTED" else "CONTEXT_ERROR"
            )
            result = CaseResult(status, diagnostic)
        report.run_error = run_error
        report.results[f"{name}-items", name] = result
        if version == 2:
            report.started_at, report.finished_at = TIMES[name]
        self.assertTrue(report.write())
        if marker:
            code = 2 if run_error else {"PASS": 0, "FAIL": 1, "ERROR": 2}[status]
            (directory / "exit-code.txt").write_text(f"{code}\n", encoding="ascii")
        return directory

    def arguments(self, path, version):
        return [
            str(self.suite_path),
            "--report",
            str(path),
            "--run-id",
            RUN_ID,
            "--attempt",
            "2",
            "--tool-revision",
            REVISION,
            "--tool-version",
            PRODUCER_VERSION,
            "--report-version",
            str(version),
            "--policy-revision",
            "baseline-v1",
            "--context-revision",
            "context-v1",
            "--profile-type",
            "ordinary=SERVICE",
            "--profile-type",
            "agent=SERVICE_AGENT",
        ]

    def invoke(self, argv):
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                code = main(argv)
            except SystemExit as error:
                code = error.code
        return code, stdout.getvalue(), stderr.getvalue()

    def merge(self, path, version, artifacts, *options):
        arguments = self.arguments(path, version)
        for name, directory in artifacts.items():
            arguments.extend(("--artifact", f"{name}={directory}"))
        return self.invoke(["merge", *arguments, *options])

    def store(self, path, version, checksum=None, *options):
        return self.invoke(
            [
                "store",
                *self.arguments(path, version),
                "--sha256",
                checksum if checksum is not None else digest(path),
                "--writer-profiles",
                str(self.writer_path),
                "--connections",
                str(self.connections_path),
                *options,
            ]
        )

    def local_writer(self, *, role=None, rejected=False):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        install_local_store(db, clock=lambda: "2026-01-02T03:05:00.000000Z")
        session = LocalSession(db)
        handlers = {
            f"CALL {SCOPE}.INGEST_RUN_REPORT_V1(?)": load_handler(
                (SQL / "20-ingest-report-v1.sql").read_text(), "ingest"
            ),
            f"CALL {SCOPE}.INGEST_RUN_REPORT_V2(?)": load_handler(
                report_v2.ingest_ddl(), "ingest_v2"
            ),
        }
        connection, cursor = Mock(), Mock()
        connection.cursor.return_value = cursor
        self.connect.return_value = connection

        def execute(statement, parameters=None):
            if statement == "USE SECONDARY ROLES NONE":
                cursor.fetchone.return_value = None
            elif statement == CONTEXT_SQL:
                cursor.fetchone.return_value = (
                    WRITER["account"],
                    WRITER["user"],
                    role or WRITER["role"],
                    '{"roles": [], "value": "NONE"}',
                    WRITER["warehouse"],
                    WRITER["database"],
                    WRITER["schema"],
                    False,
                    RUNTIME["snowflake"],
                )
            elif statement in handlers:
                cursor.fetchone.return_value = (
                    "REJECTED"
                    if rejected
                    else handlers[statement](session, parameters[0]),
                )
            else:
                raise AssertionError("Unexpected Snowflake statement")
            return cursor

        cursor.execute.side_effect = execute
        return db, connection, cursor

    def test_merge_and_store_both_versions_with_bound_import_and_readback(self):
        for version in (1, 2):
            with self.subTest(version=version):
                report = self.root / f"merged-v{version}.json"
                artifacts = {name: self.shard(name, version) for name in FLAGS}
                code, output, error = self.merge(report, version, artifacts)
                self.assertEqual((code, error), (0, ""))
                receipt = json.loads(output)
                self.assertEqual(receipt["status"], "PASS")
                self.assertEqual(receipt["report_sha256"], digest(report))
                self.assertEqual(
                    receipt["profile_sha256"],
                    {
                        name: digest(directory / "report.json")
                        for name, directory in artifacts.items()
                    },
                )
                self.connect.assert_not_called()
                document = json.loads(report.read_bytes())
                self.assertEqual(document["selected_profile"], None)
                self.assertEqual(document["tool"]["version"], PRODUCER_VERSION)
                if version == 2:
                    self.assertEqual(document["started_at"], TIMES["ordinary"][0])
                    self.assertEqual(document["finished_at"], TIMES["agent"][1])
                db, connection, cursor = self.local_writer()
                code, output, error = self.store(
                    report, version, receipt["report_sha256"]
                )
                self.assertEqual((code, error), (0, ""))
                self.assertEqual(
                    json.loads(output),
                    {
                        "run_id": RUN_ID,
                        "attempt": 2,
                        "status": "PASS",
                        "report_sha256": digest(report),
                        "stored": True,
                    },
                )
                self.assertEqual(self.connect.call_args.kwargs["paramstyle"], "qmark")
                self.assertIs(self.connect.call_args.kwargs["autocommit"], True)
                self.assertEqual(
                    self.connect.call_args.kwargs["connection_name"], "writer"
                )
                self.assertEqual(self.connect.call_args.kwargs["role"], WRITER["role"])
                self.assertEqual(
                    self.connect.call_args.kwargs["schema"], WRITER["schema"]
                )
                self.assertEqual(
                    cursor.execute.call_args_list[:2],
                    [call("USE SECONDARY ROLES NONE"), call(CONTEXT_SQL)],
                )
                sql, (payload,) = cursor.execute.call_args.args
                self.assertEqual(sql, f"CALL {SCOPE}.INGEST_RUN_REPORT_V{version}(?)")
                self.assertEqual(json.loads(payload), document)
                self.assertEqual(cursor.execute.call_count, 3)
                connection.close.assert_called_once()
                cursor.close.assert_called_once()
                rows = db.execute(
                    "SELECT PROFILE, TEST_STATUS, RUN_STATUS FROM RESULTS_V2 ORDER BY PROFILE"
                ).fetchall()
                self.assertEqual(
                    [tuple(row) for row in rows],
                    [("agent", "PASS", "PASS"), ("ordinary", "PASS", "PASS")],
                )
                self.assertEqual(self.store(report, version)[0], 0)
                self.assertEqual(
                    db.execute(
                        "SELECT COUNT(*) FROM RUN_REPORT_ARTIFACTS_V1"
                    ).fetchone()[0],
                    1,
                )
                self.connect.reset_mock()

    def test_missing_failed_and_errored_reports_are_preserved_and_stored(self):
        for name, status, code in (
            ("missing", "INCOMPLETE", 2),
            ("FAIL", "FAIL", 1),
            ("ERROR", "ERROR", 2),
        ):
            with self.subTest(name=name):
                report = self.root / f"merged-{name}.json"
                artifacts = {"ordinary": self.shard("ordinary", 2)}
                if name != "missing":
                    artifacts["agent"] = self.shard("agent", 2, name)
                result, output, error = self.merge(report, 2, artifacts)
                self.assertEqual((result, error), (code, ""))
                receipt = json.loads(output)
                self.assertEqual(receipt["status"], status)
                document = json.loads(report.read_bytes())
                self.assertEqual(document["status"], status)
                if name == "missing":
                    self.assertEqual(
                        receipt["profile_states"]["agent"], "MISSING_REPORT"
                    )
                    self.assertEqual(
                        {row["profile"]: row["status"] for row in document["results"]},
                        {"ordinary": "PASS", "agent": "NOT_RUN"},
                    )
                    self.assertIsNone(document["finished_at"])
                db, _, _ = self.local_writer()
                result, output, error = self.store(report, 2)
                self.assertEqual((result, error), (code, ""))
                self.assertTrue(json.loads(output)["stored"])
                self.assertEqual(
                    db.execute("SELECT DISTINCT RUN_STATUS FROM RESULTS_V2").fetchone()[
                        0
                    ],
                    status,
                )

    def test_mixed_interruption_and_configuration_error_can_be_stored(self):
        for version in (1, 2):
            with self.subTest(version=version):
                path = self.root / f"mixed-errors-v{version}.json"
                artifacts = {
                    "ordinary": self.shard(
                        "ordinary", version, "ERROR", run_error="INTERRUPTED"
                    ),
                    "agent": self.shard(
                        "agent", version, run_error="CONFIGURATION_ERROR"
                    ),
                }
                code, output, error = self.merge(path, version, artifacts)
                self.assertEqual((code, error), (2, ""))
                receipt = json.loads(output)
                self.assertEqual(
                    receipt["profile_states"],
                    {"ordinary": "INTERRUPTED", "agent": "CONFIGURATION_ERROR"},
                )
                summary = json.loads(path.read_bytes())
                self.assertEqual(summary["status"], "INCOMPLETE")
                self.assertEqual(summary["run_error"], "INTERRUPTED")
                self.assertEqual(
                    {
                        row["profile"]: (row["status"], row["diagnostic"])
                        for row in summary["results"]
                    },
                    {"ordinary": ("ERROR", "INTERRUPTED"), "agent": ("PASS", None)},
                )
                db, _, _ = self.local_writer()
                code, output, error = self.store(
                    path, version, receipt["report_sha256"]
                )
                self.assertEqual((code, error), (2, ""))
                self.assertTrue(json.loads(output)["stored"])
                self.assertEqual(
                    db.execute("SELECT DISTINCT RUN_STATUS FROM RESULTS_V2").fetchone()[
                        0
                    ],
                    "INCOMPLETE",
                )

    def test_invalid_shard_keeps_planned_tests_and_never_uses_its_outcome(self):
        ordinary = self.shard("ordinary", 2)
        agent = self.shard("agent", 2)
        path = agent / "report.json"
        data = json.loads(path.read_bytes())
        data["tool"]["revision"] = "b" * 40
        path.write_text(json.dumps(data), encoding="utf-8")
        report = self.root / "merged.json"
        code, output, error = self.merge(
            report, 2, {"ordinary": ordinary, "agent": agent}
        )
        self.assertEqual((code, error), (2, ""))
        receipt = json.loads(output)
        self.assertEqual(
            receipt["profile_states"],
            {"ordinary": "RECEIVED", "agent": "INVALID_REPORT"},
        )
        summary = json.loads(report.read_bytes())
        self.assertEqual(summary["run_error"], "CONFIGURATION_ERROR")
        self.assertEqual(
            {row["profile"]: row["status"] for row in summary["results"]},
            {"ordinary": "PASS", "agent": "NOT_RUN"},
        )
        self.connect.assert_not_called()

    def test_wrong_exit_marker_and_duplicate_assignments_fail_closed(self):
        ordinary = self.shard("ordinary", 1, marker=False)
        agent = self.shard("agent", 1)
        (agent / "exit-code.txt").write_text("1\n", encoding="ascii")
        report = self.root / "merged.json"
        code, output, error = self.merge(
            report, 1, {"ordinary": ordinary, "agent": agent}
        )
        self.assertEqual((code, error), (2, ""))
        self.assertEqual(
            json.loads(output)["profile_states"],
            {"agent": "CONFIGURATION_ERROR", "ordinary": "INTERRUPTED"},
        )
        before = report.read_bytes()
        code, output, error = self.merge(report, 1, {})
        self.assertEqual((code, output), (2, ""))
        self.assertEqual(report.read_bytes(), before)
        for options in (
            ("--profile-type", "agent=SERVICE"),
            ("--artifact", f"ordinary={ordinary}"),
            ("--artifact", f"unknown={ordinary}"),
        ):
            candidate = self.root / "unexpected.json"
            code, output, error = self.merge(
                candidate, 1, {"ordinary": ordinary}, *options
            )
            self.assertEqual((code, output), (2, ""))
            self.assertFalse(candidate.exists())
        self.connect.assert_not_called()

    def test_store_rejects_hash_context_and_unapproved_report_data_before_connecting(
        self,
    ):
        artifacts = {name: self.shard(name, 2) for name in FLAGS}
        path = self.root / "merged.json"
        self.assertEqual(self.merge(path, 2, artifacts)[0], 0)
        self.assertEqual(self.store(path, 2, "0" * 64)[0], 2)
        original = json.loads(path.read_bytes())
        for index, field in enumerate(
            ("run_id", "selected_profile", "visibility", "unexpected")
        ):
            data = dict(original)
            data[field] = "synthetic-restricted-sentinel"
            candidate = self.root / f"tampered-{index}.json"
            candidate.write_text(json.dumps(data), encoding="utf-8")
            code, output, error = self.store(candidate, 2)
            self.assertEqual((code, output), (2, ""))
            self.assertNotIn("synthetic-restricted-sentinel", error)
        self.connect.assert_not_called()

    def test_path_resolution_error_is_sanitized_before_connecting(self):
        path = self.root / "merged.json"
        with patch(
            "baremon_access_regression.cli.load_suite",
            side_effect=RuntimeError("synthetic-restricted-sentinel"),
        ):
            for result in (self.merge(path, 1, {}), self.store(path, 1, "0" * 64)):
                code, output, error = result
                self.assertEqual((code, output), (2, ""))
                self.assertNotIn("synthetic-restricted-sentinel", error)
        self.connect.assert_not_called()

    def test_store_requires_dedicated_nonadministrative_matching_writer(self):
        path = self.root / "merged.json"
        self.assertEqual(self.merge(path, 1, {})[0], 2)
        for name, fields in (
            ("writer", {"role": "ACCOUNTADMIN"}),
            ("writer", {"user_type": "SERVICE_AGENT"}),
            ("agent", {}),
            ("writer", {"schema": "invalid-scope"}),
        ):
            self.write_writer(name, **fields)
            code, output, _ = self.store(path, 1)
            self.assertEqual((code, output), (2, ""))
        self.write_writer()
        self.connections_path.write_text(
            '[writer]\nrole = "UNEXPECTED_ROLE"\n', encoding="utf-8"
        )
        self.assertEqual(self.store(path, 1)[0], 2)
        self.connect.assert_not_called()

    def test_store_context_mismatch_or_rejected_import_suppresses_receipt(self):
        path = self.root / "merged.json"
        self.assertEqual(
            self.merge(path, 1, {name: self.shard(name, 1) for name in FLAGS})[0], 0
        )
        _, connection, cursor = self.local_writer(role="WRONG_ROLE")
        code, output, error = self.store(path, 1)
        self.assertEqual((code, output), (2, ""))
        self.assertIn("writer session context", error)
        self.assertEqual(
            cursor.execute.call_args_list,
            [call("USE SECONDARY ROLES NONE"), call(CONTEXT_SQL)],
        )
        cursor.close.assert_called_once()
        connection.close.assert_called_once()
        _, _, cursor = self.local_writer(rejected=True)
        code, output, error = self.store(path, 1)
        self.assertEqual((code, output), (2, ""))
        self.assertIn("report import", error)
        self.assertEqual(cursor.execute.call_count, 3)
        self.connect.side_effect = RuntimeError("synthetic-restricted-sentinel")
        code, output, error = self.store(path, 1)
        self.assertEqual((code, output), (2, ""))
        self.assertNotIn("synthetic-restricted-sentinel", error)
