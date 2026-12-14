"""Verify the timed report contract against the deployed validation and view."""

import copy
import json
import sqlite3
import unittest

from jsonschema import Draft202012Validator, FormatChecker

from examples.results import report_v2
from test_report_storage import (
    ROOT,
    SQL,
    LocalSession,
    install_local_store,
    load_handler,
    profile_report,
    reference,
)

EARLY = "2026-01-02T03:04:05.000000Z"
LATE = "2026-01-02T03:04:06.000000Z"
END = "2026-01-02T03:04:07.000000Z"
FIRST_IMPORT = "2026-01-02T03:05:00.000000Z"
REPLAY = "2026-01-02T03:06:00.000000Z"
RUNTIME = {"python": "3.12.16", "connector": "5.3.0", "snowflake": "10.44.101"}


def report_for(run_id, start=EARLY, finish=END):
    report = reference("pass")
    report.update(schema_version=2, run_id=run_id, started_at=start, finished_at=finish)
    for result in report["results"]:
        result["runtime"] = RUNTIME.copy()
    return report


class ReportStorageV2Tests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.clock = FIRST_IMPORT
        install_local_store(self.db, clock=lambda: self.clock)
        self.session = LocalSession(self.db)
        self.import_v1 = load_handler(
            (SQL / "20-ingest-report-v1.sql").read_text(), "ingest"
        )
        self.import_v2 = load_handler(report_v2.ingest_ddl(), "ingest_v2")

    def post(self, report, *, legacy=False):
        importer = self.import_v1 if legacy else self.import_v2
        return importer(self.session, json.dumps(report))

    def rows(self, run_id):
        return self.db.execute(
            "SELECT * FROM RESULTS_V2 WHERE RUN_ID = ? ORDER BY PROFILE, TEST_ID",
            (run_id,),
        ).fetchall()

    def test_orders_by_attempt_time_and_preserves_identity_on_replay(self):
        latest = report_for("latest", start=LATE)
        self.assertEqual(self.post(latest), "ACCEPTED")
        before = self.rows("latest")
        self.assertEqual({row["ATTEMPT_STARTED_AT"] for row in before}, {LATE})
        self.assertEqual({row["ATTEMPT_FINISHED_AT"] for row in before}, {END})
        self.assertEqual({row["FIRST_IMPORTED_AT"] for row in before}, {FIRST_IMPORT})

        self.clock = REPLAY
        latest["results"].reverse()
        latest["required_profiles"].reverse()
        self.assertEqual(self.post(latest), "ACCEPTED")
        self.assertEqual(self.rows("latest"), before)
        self.assertEqual(
            self.db.execute("SELECT COUNT(*) FROM RUN_REPORT_ARTIFACTS_V1").fetchone()[
                0
            ],
            1,
        )
        self.db.execute(
            "INSERT INTO RUN_REPORT_ARTIFACTS_V1 "
            "SELECT RUN_ID, ATTEMPT, REPORT_SHA256, PLAN_SHA256, "
            "json_set(REPORT, '$.imported_at', ?) FROM RUN_REPORT_ARTIFACTS_V1",
            (REPLAY,),
        )
        self.assertEqual(self.rows("latest"), before)
        self.assertEqual(self.post(report_for("earliest")), "ACCEPTED")
        legacy = reference("pass")
        legacy["run_id"] = "untimed"
        self.assertEqual(self.post(legacy, legacy=True), "ACCEPTED")

        self.assertEqual(
            list(
                dict.fromkeys(
                    row[0] for row in self.db.execute("SELECT RUN_ID FROM RESULTS_V2")
                )
            ),
            ["latest", "earliest", "untimed"],
        )
        self.assertEqual(len(self.rows("untimed")), 3)
        for row in self.rows("untimed"):
            self.assertEqual(row["SCHEMA_VERSION"], 1)
            for name in (
                "ATTEMPT_STARTED_AT",
                "ATTEMPT_FINISHED_AT",
                "FIRST_IMPORTED_AT",
                "SNOWFLAKE_VERSION",
            ):
                self.assertIsNone(row[name])
        self.assertEqual(
            self.db.execute(
                "SELECT RUN_STATUS FROM RESULTS_V1 WHERE RUN_ID = 'untimed'"
            ).fetchall()[0][0],
            "PASS",
        )

    def test_shards_project_their_runtime_and_close_only_when_complete(self):
        for index, profile in enumerate(("a_agent", "a_service", "b_service")):
            shard = profile_report(
                report_for("sharded", start=LATE if index == 0 else EARLY), profile
            )
            for case in shard["results"]:
                if case["status"] == "NOT_RUN":
                    case["runtime"] = None
                else:
                    case["runtime"]["snowflake"] = f"10.44.{101 + index}"
            self.assertEqual(self.post(shard), "ACCEPTED")
            if index < 2:
                self.assertEqual(
                    {row["ATTEMPT_FINISHED_AT"] for row in self.rows("sharded")}, {None}
                )

        rows = self.rows("sharded")
        self.assertEqual({row["ATTEMPT_STARTED_AT"] for row in rows}, {EARLY})
        self.assertEqual({row["ATTEMPT_FINISHED_AT"] for row in rows}, {END})
        self.assertEqual(
            [row["SNOWFLAKE_VERSION"] for row in rows],
            ["10.44.101", "10.44.102", "10.44.103"],
        )

    def test_rejects_malformed_timestamps_and_untrusted_runtime_metadata(self):
        report = report_for("invalid")
        schema = json.loads((ROOT / "docs/run-report-v2.schema.json").read_text())
        Draft202012Validator(schema, format_checker=FormatChecker()).validate(report)
        for changes in (
            {"started_at": "2026-02-31T03:04:05.000000Z"},
            {"started_at": "2026-01-02T03:04:05.000000+00:00"},
            {"started_at": None},
            {"finished_at": "2026-01-02T03:04:04.000000Z"},
            {"imported_at": FIRST_IMPORT},
            {"visibility": "internal"},
        ):
            with self.subTest(changes=changes):
                self.assertEqual(self.post({**report, **changes}), "INVALID_REPORT")
        invalid = copy.deepcopy(report)
        invalid["results"][0]["runtime"]["snowflake"] = "PRIVATE_PAYLOAD"
        self.assertEqual(self.post(invalid), "INVALID_REPORT")
        invalid["results"][0]["runtime"] = None
        self.assertEqual(self.post(invalid), "INVALID_REPORT")
        self.assertEqual(self.post(report, legacy=True), "INVALID_REPORT")
        self.assertEqual(self.post(reference("pass")), "INVALID_REPORT")
        self.assertEqual(self.session.calls, 0)
