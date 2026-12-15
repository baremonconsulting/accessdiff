"""Exercise the installed report pipeline without relying on CI examples."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from baremon_access_regression.report import CaseResult, RunReport
from baremon_access_regression.report_assembly import (
    EXIT_NAME,
    REPORT_NAME,
    assemble_profiles,
    read_report,
    report_digest,
)
from baremon_access_regression.report_storage import import_report, store_report
from baremon_access_regression.suite import Case, Suite

AGENT_FLAGS = {"ordinary": False, "agent": True}
SCOPE = "EXAMPLE_DB.REPORTING"
RUNTIME = {"python": "3.12.16", "connector": "5.3.0", "snowflake": "10.44.101"}
TIMES = {
    "ordinary": ("2026-01-02T03:04:05.000000Z", "2026-01-02T03:04:06.000000Z"),
    "agent": ("2026-01-02T03:04:07.000000Z", "2026-01-02T03:04:08.000000Z"),
}
SUITE = Suite(
    [Case("visible", profile, "SELECT 1", {}) for profile in AGENT_FLAGS],
    {
        "data": "data-v1",
        "expectations": "expectations-v1",
        "baseline_policy": "baseline-v1",
    },
)


def planned(path, version, selected=None):
    report = RunReport(
        path,
        run_id="synthetic-assembly",
        attempt=2,
        tool_revision="a" * 40,
        policy_revision="baseline-v1",
        context_revision="context-v1",
        include_query_ids=False,
        report_version=version,
    )
    report.plan(SUITE, selected)
    return report


class ReportPipelineTests(unittest.TestCase):
    def write_profile(self, root, profile, version):
        directory = root / profile
        directory.mkdir()
        shard = planned(directory / REPORT_NAME, version, profile)
        shard.results["visible", profile] = CaseResult(
            "PASS",
            agent_activated=AGENT_FLAGS[profile],
            runtime=RUNTIME if version == 2 else None,
        )
        if version == 2:
            shard.started_at, shard.finished_at = TIMES[profile]
        self.assertTrue(shard.write())
        (directory / EXIT_NAME).write_text("0\n", encoding="ascii")
        return directory

    def test_installed_pipeline_assembles_and_submits_v1_and_v2(self):
        for version in (1, 2):
            with self.subTest(version=version), TemporaryDirectory() as work:
                root = Path(work)
                expected = planned(root / REPORT_NAME, version)
                directory = self.write_profile(root, "ordinary", version)
                incomplete = assemble_profiles(
                    expected, {"ordinary": directory}, AGENT_FLAGS
                )
                self.assertEqual(
                    incomplete.profile_states,
                    {"agent": "MISSING_REPORT", "ordinary": "RECEIVED"},
                )
                self.assertEqual(incomplete.report.summary()["status"], "INCOMPLETE")
                self.assertEqual(
                    incomplete.report.results["visible", "agent"].status, "NOT_RUN"
                )
                self.assertIsNone(incomplete.report.finished_at)
                self.assertEqual(
                    expected.results["visible", "ordinary"].status, "NOT_RUN"
                )
                other = self.write_profile(root, "agent", version)
                complete = assemble_profiles(
                    expected, {"ordinary": directory, "agent": other}, AGENT_FLAGS
                )
                self.assertEqual(
                    complete.profile_digests,
                    {
                        "ordinary": report_digest(directory / REPORT_NAME),
                        "agent": report_digest(other / REPORT_NAME),
                    },
                )
                self.assertEqual(complete.report.summary()["status"], "PASS")
                if version == 2:
                    self.assertEqual(complete.report.started_at, TIMES["ordinary"][0])
                    self.assertEqual(complete.report.finished_at, TIMES["agent"][1])
                self.assertTrue(complete.report.write())
                digest = report_digest(expected.path)
                archived, verified = read_report(
                    expected, AGENT_FLAGS, expected_sha256=digest
                )
                self.assertEqual(verified, digest)
                cursor = Mock()
                cursor.execute.return_value.fetchone.return_value = ("ACCEPTED",)
                store_report(cursor, SCOPE, archived.summary())
                sql, (payload,) = cursor.execute.call_args.args
                self.assertEqual(sql, f"CALL {SCOPE}.INGEST_RUN_REPORT_V{version}(?)")
                self.assertEqual(
                    json.loads(payload), json.loads(expected.path.read_bytes())
                )

    def test_provenance_failure_does_not_modify_the_authorized_plan(self):
        with TemporaryDirectory() as work:
            directory = self.write_profile(Path(work), "agent", 2)
            path = directory / REPORT_NAME
            data = json.loads(path.read_text(encoding="utf-8"))
            data["tool"]["revision"] = "b" * 40
            path.write_text(json.dumps(data), encoding="utf-8")
            expected = planned(path, 2, "agent")
            before = expected.summary()
            with self.assertRaisesRegex(ValueError, "authorized run"):
                read_report(expected, AGENT_FLAGS)
            self.assertEqual(expected.summary(), before)

    def test_invalid_store_target_and_internal_report_do_not_execute_sql(self):
        cursor = Mock()
        with TemporaryDirectory() as work:
            report = planned(Path(work) / REPORT_NAME, 1).summary()
            with self.assertRaisesRegex(ValueError, "results schema"):
                import_report(cursor, "UNQUALIFIED", report, version=1)
            with self.assertRaisesRegex(ValueError, "importer version"):
                import_report(cursor, SCOPE, report, version=99)
            report["visibility"] = "internal"
            with self.assertRaisesRegex(ValueError, "sanitized report"):
                store_report(cursor, SCOPE, report)
        cursor.execute.assert_not_called()
