"""Exercise the shared examples against the readers, schemas and real handlers."""

import json
import sqlite3
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from accessdiff.compare import read_report_v1
from accessdiff.report import RunReport
from accessdiff.suite import load_suite
from check_public_artifacts import report_validator
from examples.reference import ci_run
from examples.reports.contract import REPORT_VERSIONS, scoped_examples
from examples.results import report_v2
from test_report_storage import SQL, LocalSession, install_local_store, load_handler

REFERENCE_REVISION = "0123456789abcdef0123456789abcdef01234567"
IMPORT_TIME = "2026-01-02T03:05:00.000000Z"


def authorized_report(path, case):
    report = RunReport(
        path,
        run_id=case.report["run_id"],
        attempt=2,
        tool_revision=REFERENCE_REVISION,
        policy_revision="omit-a-002-v1"
        if case.name in ("fail", "incomparable")
        else "team-visibility-v1",
        context_revision="example-profiles-v1",
        include_query_ids=False,
        report_version=case.version,
    )
    report.tool_version = "0.1.0.dev0"
    suite = load_suite(ci_run.SUITE)
    if case.name == "incomparable":
        suite.revisions["data"] = "data-v2"
    selected = (
        "a_agent"
        if case.name
        in ("incomplete", "missing-planned-profile", "runtime-without-context")
        else None
    )
    report.plan(suite, selected)
    return report


class ReportContractTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = Path(work.name) / "report.json"

    def test_examples_follow_the_schemas_and_the_readers(self):
        schemas = {version: report_validator(version) for version in REPORT_VERSIONS}
        for case in scoped_examples("synthetic"):
            with self.subTest(version=case.version, case=case.name):
                self.assertEqual(
                    schemas[case.version].is_valid(case.report), case.schema_valid
                )
                self.path.write_text(json.dumps(case.report), encoding="utf-8")
                expected = authorized_report(self.path, case)
                if case.accepted:
                    self.assertEqual(
                        ci_run.read_report(expected).summary(), case.report
                    )
                    if case.version == 1:
                        report = read_report_v1(self.path)
                        self.assertEqual(report.status, case.report["status"])
                        self.assertEqual(
                            {
                                key: value.status
                                for key, value in report.outcomes.items()
                            },
                            {
                                (row["profile"], row["test_id"]): row["status"]
                                for row in case.report["results"]
                            },
                        )
                else:
                    with self.assertRaises(ValueError):
                        ci_run.read_report(expected)
                    if case.version == 1:
                        with self.assertRaises(ValueError):
                            read_report_v1(self.path)

    def test_readers_accept_a_reordered_manifest(self):
        for case in scoped_examples("reordered"):
            if case.name != "pass":
                continue
            with self.subTest(version=case.version):
                reordered = deepcopy(case.report)
                reordered["required_profiles"].reverse()
                reordered["results"].reverse()
                self.path.write_text(json.dumps(reordered), encoding="utf-8")
                self.assertEqual(
                    ci_run.read_report(authorized_report(self.path, case)).summary(),
                    case.report,
                )
                if case.version == 1:
                    self.assertEqual(read_report_v1(self.path).status, "PASS")

    def test_invalid_inputs_create_neither_receipts_nor_results(self):
        connection = sqlite3.connect(":memory:")
        self.addCleanup(connection.close)
        install_local_store(connection, clock=lambda: IMPORT_TIME)
        session = LocalSession(connection)
        handlers = {
            1: load_handler((SQL / "20-ingest-report-v1.sql").read_text(), "ingest"),
            2: load_handler(report_v2.ingest_ddl(), "ingest_v2"),
        }
        accepted = 0
        for case in scoped_examples("stored"):
            with self.subTest(version=case.version, case=case.name):
                result = handlers[case.version](session, json.dumps(case.report))
                if case.accepted:
                    accepted += 1
                self.assertEqual(
                    result, "ACCEPTED" if case.accepted else "INVALID_REPORT"
                )
                self.assertEqual(session.calls, accepted)
                identity = (case.report["run_id"],)
                (receipts,) = connection.execute(
                    "SELECT COUNT(*) FROM RUN_REPORT_ARTIFACTS_V1 WHERE RUN_ID = ?",
                    identity,
                ).fetchone()
                self.assertEqual(receipts, int(case.accepted))
                expected = (
                    sorted(
                        (
                            row["profile"],
                            row["test_id"],
                            row["status"],
                            row["diagnostic"],
                        )
                        for row in case.report["results"]
                    )
                    if case.accepted
                    else []
                )
                for view in ("RESULTS_V1", "RESULTS_V2"):
                    rows = connection.execute(
                        f"SELECT PROFILE, TEST_ID, TEST_STATUS, DIAGNOSTIC FROM {view} "
                        "WHERE RUN_ID = ? ORDER BY PROFILE, TEST_ID",
                        identity,
                    ).fetchall()
                    self.assertEqual(rows, expected)
