"""Exercise the Snowflake entry point against the local RESULTS_V2 harness."""

import json
import sqlite3
import sys
import unittest
from pathlib import Path
from types import ModuleType

from streamlit.testing.v1 import AppTest

from baremon_access_regression.compare import compare_runs, read_report
from examples.results import report_v2
from local_result_store import SQL, LocalSession, install_local_store, load_handler

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "examples/streamlit/snowflake_app.py"
REPORTS = ROOT / "examples/reports"


class ViewerSession:
    def __init__(self, connection):
        self.connection = connection
        self.calls = []
        self.failure = None

    def sql(self, sql, params):
        self.calls.append((sql, params))
        return self

    def collect(self):
        sql, params = self.calls[-1]
        if self.failure == ("detail" if len(params) > 1 else "catalog"):
            raise RuntimeError("Private connector details")
        assert params[0] == "RESULTS_V2" and sql.count("FROM IDENTIFIER(?)") == 1
        cursor = self.connection.cursor()
        cursor.row_factory = sqlite3.Row
        cursor.execute(sql.replace("IDENTIFIER(?)", "RESULTS_V2"), params[1:])
        rows = [dict(row) for row in cursor.fetchall()]
        for row in rows:
            for name in (
                "PROFILE_REPORTED",
                "CONTEXT_VERIFIED",
                "SECONDARY_ROLES_DISABLED",
                "AGENT_ACTIVATED",
            ):
                if row.get(name) is not None:
                    row[name] = bool(row[name])
        return rows


class StoredAppTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:", check_same_thread=False)
        self.addCleanup(self.connection.close)
        install_local_store(
            self.connection, clock=lambda: "2026-04-14T11:00:00.000000Z"
        )
        self.writer = LocalSession(self.connection)
        self.importers = {
            1: load_handler((SQL / "20-ingest-report-v1.sql").read_text(), "ingest"),
            2: load_handler(report_v2.ingest_ddl(), "ingest_v2"),
        }
        self.session = ViewerSession(self.connection)
        self.modules = {
            name: ModuleType(name)
            for name in (
                "snowflake",
                "snowflake.snowpark",
                "snowflake.snowpark.context",
            )
        }
        self.modules["snowflake.snowpark.context"].get_active_session = lambda: (
            self.session
        )
        self.app = AppTest.from_file(str(APP))

    def import_report(self, name, *, version=2, edit=None):
        folder = REPORTS if version == 1 else REPORTS / "v2"
        report = json.loads((folder / f"{name}.json").read_bytes())
        if edit is not None:
            edit(report)
        self.assertEqual(
            self.importers[version](self.writer, json.dumps(report)), "ACCEPTED"
        )
        return report["run_id"], report["attempt"]

    def render(self, element=None):
        original = {
            name: sys.modules[name] for name in self.modules if name in sys.modules
        }
        sys.modules.update(self.modules)
        try:
            (self.app if element is None else element).run()
        finally:
            for name in self.modules:
                sys.modules.pop(name, None)
            sys.modules.update(original)
        self.assertFalse(self.app.exception)

    def refresh(self):
        self.render(self.app.button(key="refresh-runs").click())

    def choose(self, key):
        self.render(self.app.selectbox(key="stored-candidate").set_value(key))

    def changes(self):
        return list(self.app.dataframe[0].value["Change"])

    def test_selected_pair_matches_cli_and_keeps_test_context_and_policy(self):
        baseline = self.import_report("pass")
        candidate = self.import_report("fail")
        self.render()
        self.assertEqual(self.app.selectbox(key="stored-baseline").value, baseline)
        self.assertEqual(self.app.selectbox(key="stored-candidate").value, candidate)
        self.assertEqual(
            [params for _, params in self.session.calls],
            [["RESULTS_V2"], ["RESULTS_V2", *baseline, *candidate]],
        )
        self.assertNotIn("SELECT *", self.session.calls[1][0])
        self.assertNotIn("QUERY_ID", self.session.calls[1][0])
        self.assertNotIn("RUN_REPORT_ARTIFACTS", self.session.calls[1][0])
        expected = compare_runs(
            read_report(REPORTS / "v2/pass.json"), read_report(REPORTS / "v2/fail.json")
        )
        data = self.app.dataframe[0].value
        self.assertEqual(
            list(zip(data["Profile"], data["Test"], data["Change"])),
            [(row.profile, row.test_id, row.change.value) for row in expected.rows],
        )
        self.assertEqual(list(data["Baseline"]), ["PASS"] * 3)
        self.assertEqual(list(data["Candidate"]), ["FAIL", "FAIL", "PASS"])
        self.render(self.app.toggle(key="regressions").set_value(True))
        self.assertEqual(
            list(self.app.dataframe[0].value["Profile"]), ["a_agent", "a_service"]
        )
        self.render(
            self.app.selectbox(key="detail").set_value("a_service · a_service_tickets")
        )
        self.assertEqual(self.app.code[0].value, "ROW_COUNT_MISMATCH")
        captions = [item.value for item in self.app.caption]
        self.assertEqual(captions.count("Policy: omit-a-002-v1"), 2)
        self.assertIn(
            "Verified test session · secondary roles off · agent active: no", captions
        )

    def test_refresh_adds_the_new_run_and_keeps_the_selected_pair(self):
        baseline = self.import_report("pass")
        candidate = self.import_report("fail")
        legacy = self.import_report(
            "pass", version=1, edit=lambda r: r.update(run_id="historical")
        )
        self.render()
        options = self.app.selectbox(key="stored-candidate").options
        self.assertTrue(options[0].startswith(candidate[0]))
        self.assertIn("historical · attempt", options[-1])
        self.assertIn("Unknown time", options[-1])
        masking = self.import_report(
            "mask-loss",
            edit=lambda r: r.update(run_id=candidate[0], attempt=candidate[1] + 1),
        )
        self.refresh()
        options = self.app.selectbox(key="stored-candidate").options
        self.assertTrue(options[0].startswith(f"{masking[0]} · attempt {masking[1]}"))
        self.assertEqual(self.app.selectbox(key="stored-baseline").value, baseline)
        self.assertEqual(self.app.selectbox(key="stored-candidate").value, candidate)
        self.choose(masking)
        self.assertEqual(self.changes(), ["Regression", "Unchanged", "Unchanged"])
        self.assertEqual(self.app.code[0].value, "CONTACT_VALUE_MISMATCH")
        self.choose(legacy)
        self.assertIn(
            "Attempt time: Unknown (V1)", [item.value for item in self.app.caption]
        )

    def test_source_failure_recovers_and_is_distinct_from_empty_or_report_error(self):
        self.render()
        self.assertIn(
            "The results view has no stored attempts.",
            [item.value for item in self.app.info],
        )
        self.assertFalse(self.app.metric)
        self.session.failure = "catalog"
        self.refresh()
        self.assertIn("Could not read the results view.", self.app.error[0].value)
        self.assertNotIn("Private connector details", self.app.error[0].value)
        self.assertFalse(self.app.metric)
        self.import_report("pass")
        self.import_report("fail")
        self.session.failure = "detail"
        self.refresh()
        self.assertIn("Could not read the selected attempts.", self.app.error[0].value)
        self.assertFalse(self.app.metric)
        self.session.failure = None
        self.refresh()
        self.assertEqual(self.changes(), ["Regression", "Regression", "Unchanged"])
        error = self.import_report("error")
        self.refresh()
        self.choose(error)
        self.assertFalse(self.app.error)
        self.assertEqual(self.changes(), ["Execution error", "Unchanged", "Unchanged"])
        self.assertEqual(self.app.code[0].value, "QUERY_ERROR")

    def test_incomplete_profiles_and_incomparable_revisions_are_explicit(self):
        self.import_report("pass")
        self.import_report("fail")
        incomplete = self.import_report("incomplete")
        incompatible = self.import_report("incomparable")
        self.render()
        self.render(
            self.app.selectbox(key="stored-baseline").set_value(("example-pass", 2))
        )
        self.choose(incomplete)
        self.assertIn(
            "No result for required profiles: a_service, b_service",
            [item.value for item in self.app.warning],
        )
        self.assertEqual(self.changes(), ["Unchanged", "Incomplete", "Incomplete"])
        self.choose(incompatible)
        self.assertIn(
            "Runs are not comparable. Data revision differs.",
            [item.value for item in self.app.warning],
        )
        self.assertEqual(self.changes(), ["Incomparable"] * 3)

        def altered_context(report):
            report.update(run_id="different-context")
            agent = next(
                row for row in report["results"] if row["profile"] == "a_agent"
            )
            agent["context"]["agent_activated"] = False

        incompatible_context = self.import_report("fail", edit=altered_context)
        self.refresh()
        self.choose(incompatible_context)
        self.assertEqual(self.changes(), ["Incomparable", "Regression", "Unchanged"])
        self.render(
            self.app.selectbox(key="detail").set_value("a_agent · a_agent_tickets")
        )
        self.assertIn(
            "The verified agent flag differs.",
            [item.value for item in self.app.markdown],
        )

    def test_received_checkpoint_does_not_inflate_missing_profile_count(self):
        self.import_report("pass")

        def checkpoint(report):
            report.update(run_id="agent-checkpoint", finished_at=None)
            for row in report["results"]:
                row.update(
                    status="NOT_RUN", diagnostic=None, context=None, runtime=None
                )

        candidate = self.import_report("incomplete", edit=checkpoint)
        self.render()
        self.choose(candidate)
        self.assertEqual(self.changes(), ["Incomplete"] * 3)
        warnings = [item.value for item in self.app.warning]
        self.assertIn("No result for required profiles: a_service, b_service", warnings)

    def test_conflicting_submissions_do_not_become_regressions(self):
        baseline = self.import_report("pass")
        candidate = self.import_report(
            "pass", edit=lambda r: r.update(run_id="conflicting")
        )

        def conflicting_result(report):
            report.update(run_id=candidate[0])
            report["revisions"]["policy"] = "team-visibility-v1"

        self.import_report("fail", edit=conflicting_result)
        self.render()
        self.render(self.app.selectbox(key="stored-baseline").set_value(baseline))
        self.choose(candidate)
        self.assertIn(
            "The stored submissions disagree about a test result.",
            [item.value for item in self.app.error],
        )
        self.assertEqual(
            self.changes(), ["Execution error", "Execution error", "Unchanged"]
        )
