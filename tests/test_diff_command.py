"""Check the public diff command and its text, JSON and exit status."""

import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import asdict
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from baremon_access_regression.cli import main
from baremon_access_regression.compare import compare_runs, read_report

REPORTS = Path(__file__).resolve().parents[1] / "examples" / "reports"


class DiffTests(unittest.TestCase):
    def diff(self, baseline, candidate, *options):
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(["diff", str(baseline), str(candidate), *options])
        return code, stdout.getvalue(), stderr.getvalue()

    def test_text_shows_regressions_and_the_intended_policy_change(self):
        code, stdout, stderr = self.diff(
            REPORTS / "v2/pass.json", REPORTS / "v2/fail.json"
        )
        self.assertEqual((code, stderr), (1, ""))
        self.assertIn("Policy team-visibility-v1", stdout)
        self.assertIn("Policy omit-a-002-v1", stdout)
        self.assertIn(
            "a_agent / a_agent_tickets · Regression · PASS -> FAIL (ROW_COUNT_MISMATCH)",
            stdout,
        )
        self.assertIn(
            "b_service / b_service_tickets · Unchanged · PASS -> PASS", stdout
        )

    def test_json_contains_the_same_rows_as_the_shared_comparison(self):
        baseline = REPORTS / "pass.json"
        candidate = REPORTS / "v2/mask-loss.json"
        code, stdout, stderr = self.diff(baseline, candidate, "--format", "json")
        self.assertEqual((code, stderr), (1, ""))
        document = json.loads(stdout)
        result = compare_runs(read_report(baseline), read_report(candidate))
        self.assertEqual(document["rows"], [asdict(row) for row in result.rows])
        self.assertEqual(document["differences"], [])
        self.assertIsNone(document["baseline"]["started_at"])
        self.assertEqual(
            document["candidate"]["started_at"], "2026-01-02T03:04:24.000000Z"
        )
        self.assertEqual(document["candidate"]["policy_revision"], "unmask-a-002-v1")

    def test_a_fix_is_a_successful_comparison(self):
        code, stdout, stderr = self.diff(
            REPORTS / "v2/fail.json", REPORTS / "v2/pass.json"
        )
        self.assertEqual((code, stderr), (0, ""))
        self.assertIn(" · Fixed · ", stdout)

    def test_indeterminate_comparisons_still_include_their_reasons(self):
        cases = {
            "incomparable": "Incomparable",
            "incomplete": "Incomplete",
            "error": "Execution error",
        }
        for name, change in cases.items():
            with self.subTest(case=name):
                code, stdout, stderr = self.diff(
                    REPORTS / "v2/pass.json",
                    REPORTS / f"v2/{name}.json",
                    "--format",
                    "json",
                )
                self.assertEqual((code, stderr), (2, ""))
                document = json.loads(stdout)
                self.assertIn(change, {row["change"] for row in document["rows"]})
                if name == "incomparable":
                    self.assertIn("Data revision differs.", document["differences"])
                    self.assertNotEqual(
                        document["baseline"]["data_revision"],
                        document["candidate"]["data_revision"],
                    )
                elif name == "incomplete":
                    self.assertEqual(
                        document["candidate"]["missing_profiles"],
                        ["a_service", "b_service"],
                    )
                else:
                    self.assertEqual(
                        document["rows"][0]["candidate"]["diagnostic"], "QUERY_ERROR"
                    )

    def test_missing_and_invalid_reports_are_stderr_only(self):
        with TemporaryDirectory() as work:
            path = Path(work) / "report.json"
            code, stdout, stderr = self.diff(
                path, REPORTS / "v2/fail.json", "--format", "json"
            )
            self.assertEqual((code, stdout), (2, ""))
            self.assertEqual(stderr, "Could not read the baseline report.\n")
            path.write_text("invalid JSON", encoding="utf-8")
            code, stdout, stderr = self.diff(
                REPORTS / "v2/pass.json", path, "--format", "json"
            )
            self.assertEqual((code, stdout), (2, ""))
            self.assertIn("Invalid candidate report.", stderr)
