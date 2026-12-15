"""Contract and edge cases for comparing sanitized reports."""

import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from baremon_access_regression.compare import (
    CaseOutcome,
    Change,
    compare_runs,
    read_report,
    read_report_v1,
)

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "reports"
AGENT_KEY = ("a_agent", "a_agent_tickets")
SERVICE_KEY = ("a_service", "a_service_tickets")
CONTROL_KEY = ("b_service", "b_service_tickets")


class ComparisonTests(unittest.TestCase):
    report_directory = EXAMPLES

    def example(self, name):
        return read_report(self.report_directory / f"{name}.json")

    def setUp(self):
        self.baseline = self.example("pass")
        self.regression = self.example("fail")

    def test_pairs_by_profile_and_test_and_allows_different_policy(self):
        candidate = replace(
            self.regression,
            outcomes=dict(reversed(list(self.regression.outcomes.items()))),
        )
        result = compare_runs(self.baseline, candidate)
        self.assertNotEqual(self.baseline.policy_revision, candidate.policy_revision)
        self.assertEqual(result.differences, ())
        self.assertEqual(
            {(row.profile, row.test_id): row.change for row in result.rows},
            {
                AGENT_KEY: Change.REGRESSION,
                SERVICE_KEY: Change.REGRESSION,
                CONTROL_KEY: Change.UNCHANGED,
            },
        )
        self.assertEqual(result.rows[0].candidate.diagnostic, "ROW_COUNT_MISMATCH")
        self.assertEqual(result.rows[0].baseline.agent_activated, True)

    def test_context_is_checked_even_when_context_labels_match(self):
        outcomes = self.regression.outcomes | {
            AGENT_KEY: replace(
                self.regression.outcomes[AGENT_KEY], agent_activated=False
            ),
        }
        result = compare_runs(
            self.baseline, replace(self.regression, outcomes=outcomes)
        )
        self.assertEqual(result.differences, ())
        self.assertEqual(result.rows[0].change, Change.INCOMPARABLE)
        self.assertIn("agent flag differs", result.rows[0].reason)
        self.assertEqual(result.rows[1].change, Change.REGRESSION)

    def test_changed_or_unknown_provenance_never_reports_regressions(self):
        for field in ("data_revision", "expectations_revision", "context_revision"):
            for revision in ("different-v2", None):
                with self.subTest(field=field, revision=revision):
                    candidate = replace(self.regression, **{field: revision})
                    result = compare_runs(self.baseline, candidate)
                    self.assertEqual(len(result.differences), 1)
                    self.assertEqual(
                        {row.change for row in result.rows}, {Change.INCOMPARABLE}
                    )
        unknown_base = replace(self.baseline, context_revision=None)
        unknown_candidate = replace(self.regression, context_revision=None)
        result = compare_runs(unknown_base, unknown_candidate)
        self.assertEqual(result.differences, ("Profile context revision is unknown.",))

    def test_missing_results_do_not_count_as_regressions(self):
        incomplete = self.example("incomplete")
        result = compare_runs(self.baseline, incomplete)
        self.assertEqual(incomplete.missing_profiles, ("a_service", "b_service"))
        self.assertEqual(result.differences, ())
        self.assertEqual(
            [row.change for row in result.rows],
            [Change.UNCHANGED, Change.INCOMPLETE, Change.INCOMPLETE],
        )
        self.assertEqual(result.rows[1].candidate.status, "NOT_RUN")

    def test_changed_manifest_reveals_missing_test_and_prevents_false_parity(self):
        outcomes = dict(self.regression.outcomes)
        del outcomes[CONTROL_KEY]
        result = compare_runs(
            self.baseline, replace(self.regression, outcomes=outcomes)
        )
        self.assertIn("The planned test sets differ.", result.differences)
        self.assertEqual(
            [row.change for row in result.rows],
            [Change.INCOMPARABLE, Change.INCOMPARABLE, Change.COVERAGE],
        )
        self.assertIsNone(result.rows[-1].candidate)
        self.assertIn("candidate manifest", result.rows[-1].reason)
        reversed_result = compare_runs(
            replace(self.regression, outcomes=outcomes), self.baseline
        )
        self.assertEqual(reversed_result.rows[-1].change, Change.COVERAGE)
        self.assertIn("baseline manifest", reversed_result.rows[-1].reason)

    def test_query_and_context_errors_are_not_measured_failures(self):
        operational_error = self.example("error")
        result = compare_runs(self.baseline, operational_error)
        self.assertEqual(result.rows[0].change, Change.ERROR)
        self.assertEqual(result.rows[0].candidate.diagnostic, "QUERY_ERROR")
        revised = replace(
            operational_error,
            context_revision="broken-context",
            outcomes=operational_error.outcomes
            | {AGENT_KEY: CaseOutcome("ERROR", "CONTEXT_ERROR", None)},
        )
        result = compare_runs(self.baseline, revised)
        self.assertEqual(result.rows[0].change, Change.ERROR)
        self.assertEqual(result.differences, ("Profile context revision differs.",))

    def test_two_failures_have_a_distinct_result_from_passes_and_fixes(self):
        still_failing = compare_runs(self.regression, self.regression)
        fixed = compare_runs(self.regression, self.baseline)
        self.assertEqual(still_failing.rows[0].change, Change.STILL_FAILING)
        self.assertEqual(fixed.rows[0].change, Change.FIXED)
        self.assertEqual(fixed.rows[-1].change, Change.UNCHANGED)


class ComparisonV2Tests(ComparisonTests):
    report_directory = EXAMPLES / "v2"

    def test_reads_attempt_times_and_compares_legacy_reports(self):
        historical = read_report_v1(EXAMPLES / "pass.json")
        self.assertEqual(historical.schema_version, 1)
        self.assertIsNone(historical.started_at)
        self.assertIsNone(historical.finished_at)
        self.assertEqual(self.baseline.schema_version, 2)
        self.assertEqual(self.baseline.started_at, "2026-01-02T03:04:05.000000Z")
        self.assertEqual(self.baseline.finished_at, "2026-01-02T03:04:06.000000Z")
        self.assertEqual(
            compare_runs(historical, self.regression),
            compare_runs(self.baseline, self.regression),
        )

    def test_masking_only_affects_the_agent(self):
        comparison = compare_runs(self.baseline, self.example("mask-loss"))
        self.assertEqual(comparison.differences, ())
        self.assertEqual(
            [row.change for row in comparison.rows],
            [Change.REGRESSION, Change.UNCHANGED, Change.UNCHANGED],
        )
        self.assertEqual(
            comparison.rows[0].candidate.diagnostic, "CONTACT_VALUE_MISMATCH"
        )


class ReportV1Tests(unittest.TestCase):
    def setUp(self):
        self.doc = json.loads((EXAMPLES / "pass.json").read_text(encoding="utf-8"))
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = Path(work.name) / "report.json"

    def read_doc(self):
        self.path.write_text(json.dumps(self.doc), encoding="utf-8")
        return read_report_v1(self.path)

    def test_rejects_unsupported_versions_and_internal_reports(self):
        self.doc["schema_version"] = 2
        with self.assertRaisesRegex(
            ValueError, "sanitized Baremon Access Regression V1"
        ):
            self.read_doc()
        self.doc.update(schema_version=1, visibility="internal")
        with self.assertRaisesRegex(
            ValueError, "sanitized Baremon Access Regression V1"
        ):
            self.read_doc()

    def test_rejects_query_ids_and_unverified_terminal_results(self):
        outcome = self.doc["results"][0]
        outcome["query_id"] = "925af7d6-317b-4efb-9faa-061b70b0da82"
        with self.assertRaisesRegex(ValueError, "Invalid test outcome"):
            self.read_doc()
        outcome.update(query_id=None, context=None)
        with self.assertRaisesRegex(ValueError, "Invalid test outcome"):
            self.read_doc()

    def test_rejects_repeated_tests_and_missing_profiles(self):
        result = self.doc["results"][0]
        self.doc["results"].append(result)
        with self.assertRaisesRegex(ValueError, "repeated test identity"):
            self.read_doc()
        self.doc["results"].pop()
        self.doc["results"].remove(result)
        with self.assertRaisesRegex(ValueError, "Required profiles disagree"):
            self.read_doc()

    def test_rejects_planned_tests_without_required_provenance(self):
        for field in ("data", "expectations", "baseline_policy"):
            with self.subTest(field=field):
                original = self.doc["revisions"][field]
                self.doc["revisions"][field] = None
                with self.assertRaisesRegex(ValueError, "Planned tests require"):
                    self.read_doc()
                self.doc["revisions"][field] = original

    def test_rejects_duplicate_fields(self):
        self.path.write_text(
            '{"schema_version": 2, "schema_version": 1}', encoding="utf-8"
        )
        with self.assertRaisesRegex(ValueError, "Repeated report field"):
            read_report_v1(self.path)

    def test_valid_configuration_failure_is_visible_without_an_outcome(self):
        self.doc.update(
            complete=False, status="INCOMPLETE", run_error="CONFIGURATION_ERROR"
        )
        self.doc.update(required_profiles=[], results=[], selected_profile=None)
        self.doc["revisions"].update(data=None, expectations=None, baseline_policy=None)
        report = self.read_doc()
        self.assertEqual(report.run_error, "CONFIGURATION_ERROR")
        self.assertEqual(report.outcomes, {})
        self.assertEqual(report.missing_profiles, ())


class ReportV2Tests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = Path(work.name) / "report.json"
        self.doc = json.loads((EXAMPLES / "v2/pass.json").read_bytes())

    def read_doc(self):
        self.path.write_text(json.dumps(self.doc), encoding="utf-8")
        return read_report(self.path)

    def test_attempt_timestamps_follow_v2_contract(self):
        for value in (None, "2026-02-31T03:04:05.000000Z", self.doc["finished_at"]):
            with self.subTest(value=value):
                original = self.doc["started_at"]
                self.doc["started_at"] = value
                self.doc["finished_at"] = "2026-01-02T03:04:05.500000Z"
                with self.assertRaisesRegex(ValueError, "Invalid attempt timestamps"):
                    self.read_doc()
                self.doc["started_at"] = original
        self.doc["finished_at"] = None
        self.assertIsNone(self.read_doc().finished_at)

    def test_runtime_changes_are_validated_without_changing_comparability(self):
        original = self.read_doc()
        row = self.doc["results"][0]
        row["runtime"].update(connector=None, python="3.13.18")
        self.assertEqual(
            compare_runs(original, self.read_doc()), compare_runs(original, original)
        )
        for runtime in (
            None,
            {"python": "3.13.18"},
            {**row["runtime"], "snowflake": "invalid"},
        ):
            with self.subTest(runtime=runtime):
                row["runtime"] = runtime
                with self.assertRaisesRegex(ValueError, "Invalid verified runtime"):
                    self.read_doc()


if __name__ == "__main__":
    unittest.main()
