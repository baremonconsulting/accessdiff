"""Contract and edge cases for comparing sanitized V1 reports."""

import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from accessdiff.compare import CaseOutcome, Change, compare_runs, read_report_v1

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "reports"
AGENT_KEY = ("a_agent", "a_agent_tickets")
SERVICE_KEY = ("a_service", "a_service_tickets")
CONTROL_KEY = ("b_service", "b_service_tickets")


def example(name):
    return read_report_v1(EXAMPLES / f"{name}.json")


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.baseline = example("pass")
        self.regression = example("fail")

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
        incomplete = example("incomplete")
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
            [Change.INCOMPARABLE, Change.INCOMPARABLE, Change.INCOMPLETE],
        )
        self.assertIsNone(result.rows[-1].candidate)

    def test_query_and_context_errors_are_not_measured_failures(self):
        operational_error = example("error")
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
        with self.assertRaisesRegex(ValueError, "sanitized AccessDiff V1"):
            self.read_doc()
        self.doc.update(schema_version=1, visibility="internal")
        with self.assertRaisesRegex(ValueError, "sanitized AccessDiff V1"):
            self.read_doc()

    def test_rejects_query_ids_and_unverified_terminal_results(self):
        outcome = self.doc["results"][0]
        outcome["query_id"] = "925af7d6-317b-4efb-9faa-061b70b0da82"
        with self.assertRaisesRegex(ValueError, "Invalid test outcome"):
            self.read_doc()
        outcome.update(query_id=None, context=None)
        with self.assertRaisesRegex(ValueError, "Invalid test outcome"):
            self.read_doc()

    def test_rejects_repeated_tests_and_inconsistent_completion(self):
        result = self.doc["results"][0]
        self.doc["results"].append(result)
        with self.assertRaisesRegex(ValueError, "repeated test identity"):
            self.read_doc()
        self.doc["results"].pop()
        self.doc["results"].remove(result)
        with self.assertRaisesRegex(ValueError, "Run status disagrees"):
            self.read_doc()

    def test_rejects_complete_report_without_required_provenance(self):
        for field in ("data", "expectations", "baseline_policy"):
            with self.subTest(field=field):
                original = self.doc["revisions"][field]
                self.doc["revisions"][field] = None
                with self.assertRaisesRegex(ValueError, "complete run requires"):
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


if __name__ == "__main__":
    unittest.main()
