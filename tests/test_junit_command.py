"""Check the offline JUnit projection of sanitized V1 and V2 reports."""

import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from errno import EOPNOTSUPP
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from xml.etree import ElementTree as ET

from baremon_access_regression.cli import main

REPORTS = Path(__file__).resolve().parents[1] / "examples" / "reports"
OUTCOME_TAGS = {"PASS": None, "FAIL": "failure", "ERROR": "error", "NOT_RUN": "skipped"}


class JUnitTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)

    def convert(self, source, output):
        stdout, stderr = StringIO(), StringIO()
        with (
            redirect_stdout(stdout),
            redirect_stderr(stderr),
            patch(
                "baremon_access_regression.cli.connect_profile",
                side_effect=AssertionError("JUnit must operate offline"),
            ),
        ):
            code = main(["junit", str(source), "--output", str(output)])
        return code, stdout.getvalue(), stderr.getvalue()

    def fixture(self, name="pass.json"):
        return json.loads((REPORTS / "v2" / name).read_text(encoding="utf-8"))

    def write_report(self, report, name="report.json"):
        path = self.work / name
        path.write_text(json.dumps(report), encoding="utf-8")
        return path

    def assert_projection(self, source, name, counts, exit_code, duration="1.000000"):
        original = source.read_bytes()
        report = json.loads(original)
        output = self.work / name
        self.assertEqual(self.convert(source, output), (exit_code, "", ""))
        self.assertEqual(source.read_bytes(), original)
        root = ET.parse(output).getroot()
        self.assertEqual(root.tag, "testsuites")
        self.assertEqual(len(root), 1)
        suite = root[0]
        self.assertEqual(suite.tag, "testsuite")
        self.assertEqual(suite.get("name"), "Baremon Access Regression")
        expected_counts = dict(
            zip(("tests", "failures", "errors", "skipped"), counts, strict=False)
        )
        for key, value in expected_counts.items():
            self.assertEqual(root.get(key), str(value))
            self.assertEqual(suite.get(key), str(value))
        if report["schema_version"] == 2:
            self.assertEqual(suite.get("timestamp"), report["started_at"])
            self.assertEqual(root.get("time"), duration)
            self.assertEqual(suite.get("time"), duration)
        else:
            self.assertIsNone(suite.get("timestamp"))
            self.assertIsNone(suite.get("time"))
            self.assertIsNone(root.get("time"))

        self.assertEqual(
            {
                p.get("name"): p.get("value")
                for p in suite.findall("./properties/property")
            },
            {
                "report_status": report["status"],
                "planned_tests": str(len(report["results"])),
                "report_schema_version": str(report["schema_version"]),
            },
        )

        cases = suite.findall("testcase")
        self.assertEqual(len(cases), counts[0])
        ordered = sorted(
            report["results"], key=lambda row: (row["profile"], row["test_id"])
        )
        for case, row in zip(cases, ordered, strict=False):
            self.assertEqual(
                case.attrib,
                {
                    "classname": f"baremon_access_regression.{row['profile']}",
                    "name": row["test_id"],
                },
            )
            tag = OUTCOME_TAGS[row["status"]]
            if tag is None:
                self.assertEqual(len(case), 0)
                continue
            self.assertEqual(len(case), 1)
            child = case[0]
            self.assertEqual(child.tag, tag)
            if tag == "skipped":
                self.assertEqual(child.attrib, {"message": "NOT_RUN"})
            else:
                self.assertEqual(
                    child.attrib,
                    {"type": row["diagnostic"], "message": row["diagnostic"]},
                )
            self.assertIsNone(child.text)

        if report["status"] == "INCOMPLETE":
            synthetic = cases[-1]
            self.assertEqual(
                synthetic.attrib,
                {"classname": "baremon_access_regression.run", "name": "__run__"},
            )
            code = report["run_error"] or "INCOMPLETE"
            self.assertEqual(len(synthetic), 1)
            self.assertEqual(synthetic[0].tag, "error")
            self.assertEqual(synthetic[0].attrib, {"type": code, "message": code})
        self.assertEqual(len(suite.findall("./testcase/failure")), counts[1])
        self.assertEqual(len(suite.findall("./testcase/error")), counts[2])
        self.assertEqual(len(suite.findall("./testcase/skipped")), counts[3])
        return output

    def test_all_public_report_examples(self):
        expected = {
            "pass.json": ((3, 0, 0, 0), 0),
            "fail.json": ((3, 2, 0, 0), 1),
            "incomparable.json": ((3, 2, 0, 0), 1),
            "error.json": ((3, 0, 1, 0), 2),
            "incomplete.json": ((4, 0, 1, 2), 2),
            "mask-loss.json": ((3, 1, 0, 0), 1),
        }
        paths = sorted(REPORTS.rglob("*.json"))
        self.assertEqual(len(paths), 11)
        for index, source in enumerate(paths):
            with self.subTest(path=source.relative_to(REPORTS)):
                counts, exit_code = expected[source.name]
                self.assert_projection(source, f"{index}.xml", counts, exit_code)

    def test_mixed_incomplete_and_interrupted_run(self):
        report = self.fixture("fail.json")
        report.update(status="INCOMPLETE", complete=False, run_error="INTERRUPTED")
        report["results"][1].update(status="ERROR", diagnostic="INTERRUPTED")
        report["results"][2].update(
            status="NOT_RUN", diagnostic=None, context=None, runtime=None
        )
        self.assert_projection(self.write_report(report), "mixed.xml", (4, 1, 2, 1), 2)

    def test_empty_configuration_failure_and_unknown_time(self):
        report = self.fixture()
        report.update(
            complete=False,
            status="INCOMPLETE",
            run_error="CONFIGURATION_ERROR",
            required_profiles=[],
            results=[],
            started_at=None,
            finished_at=None,
        )
        self.assert_projection(
            self.write_report(report), "empty.xml", (1, 0, 1, 0), 2, None
        )

    def test_unfinished_checkpoint_is_an_error_even_when_all_tests_skipped(self):
        report = self.fixture()
        report.update(status="INCOMPLETE", complete=False, finished_at=None)
        for row in report["results"]:
            row.update(status="NOT_RUN", diagnostic=None, context=None, runtime=None)
        self.assert_projection(
            self.write_report(report), "pending.xml", (4, 0, 1, 3), 2, None
        )

    def test_exact_elapsed_time_including_days_and_fraction(self):
        report = self.fixture()
        report.update(
            started_at="2026-01-02T03:04:05.001000Z",
            finished_at="2026-01-03T03:04:06.012345Z",
        )
        self.assert_projection(
            self.write_report(report), "timed.xml", (3, 0, 0, 0), 0, "86401.011345"
        )

    def test_metadata_is_omitted_and_test_order_is_stable(self):
        report = self.fixture()
        report["run_id"] = "private-example-id"
        report["tool"]["revision"] = "f" * 40
        report["revisions"]["policy"] = "private-example-policy"
        for row in report["results"]:
            row["runtime"]["snowflake"] = "999.1.2"
        first = self.assert_projection(
            self.write_report(report), "first.xml", (3, 0, 0, 0), 0
        )
        report["results"].reverse()
        second = self.assert_projection(
            self.write_report(report, "second.json"), "second.xml", (3, 0, 0, 0), 0
        )
        self.assertEqual(first.read_bytes(), second.read_bytes())
        xml = first.read_text(encoding="utf-8")
        for value in (
            "private-example",
            "f" * 40,
            "999.1.2",
            "query_id",
            "agent_activated",
        ):
            self.assertNotIn(value, xml)

    def test_invalid_or_internal_input_is_rejected_without_disclosure(self):
        for label, change in (
            ("internal", lambda r: r.update(visibility="internal")),
            ("unknown-field", lambda r: r.update(raw_rows=["private-example"])),
            ("query-id", lambda r: r["results"][0].update(query_id="private-example")),
            (
                "invalid-identity",
                lambda r: r["results"][0].update(test_id="private example"),
            ),
            (
                "invalid-diagnostic",
                lambda r: r["results"][0].update(
                    status="FAIL", diagnostic="private-example"
                ),
            ),
            ("invalid-status", lambda r: r.update(status="ERROR")),
            ("duplicate-outcome", lambda r: r["results"].append(r["results"][0])),
            ("wrong-schema", lambda r: r.update(schema_version=3)),
        ):
            with self.subTest(case=label):
                report = self.fixture()
                change(report)
                self.assert_rejected(self.write_report(report))

        path = self.work / "private-example.json"
        self.assert_rejected(path)
        path.write_text("invalid private-example", encoding="utf-8")
        self.assert_rejected(path)
        path.write_text(
            '{"run_id":"private-example","run_id":"duplicate"}', encoding="utf-8"
        )
        self.assert_rejected(path)

    def assert_rejected(self, source):
        output = self.work / "rejected.xml"
        before = set(self.work.iterdir())
        code, stdout, stderr = self.convert(source, output)
        self.assertEqual((code, stdout), (2, ""))
        self.assertEqual(
            stderr,
            "ERROR junit — could not convert the sanitized report or write a new output file\n",
        )
        self.assertEqual(set(self.work.iterdir()), before)
        self.assertFalse(output.exists())

    def test_existing_destination_or_source_is_preserved(self):
        source = self.write_report(self.fixture())
        original = source.read_bytes()
        output = self.work / "report.xml"
        output.write_bytes(b"existing evidence")
        for path, content in ((source, original), (output, b"existing evidence")):
            before = set(self.work.iterdir())
            code, stdout, stderr = self.convert(source, path)
            self.assertEqual((code, stdout), (2, ""))
            self.assertIn("ERROR junit", stderr)
            self.assertEqual(path.read_bytes(), content)
            self.assertEqual(set(self.work.iterdir()), before)

    def test_hard_link_failure_preserves_source_and_cleans_tempfile(self):
        source = self.write_report(self.fixture())
        original = source.read_bytes()
        output = self.work / "report.xml"
        before = set(self.work.iterdir())
        with patch(
            "baremon_access_regression.junit.os.link",
            side_effect=OSError(EOPNOTSUPP, "hard links unsupported"),
        ) as link:
            self.assertEqual(
                self.convert(source, output),
                (
                    2,
                    "",
                    "ERROR junit — could not convert the sanitized report or write a new output file\n",
                ),
            )
        link.assert_called_once()
        self.assertFalse(output.exists())
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(set(self.work.iterdir()), before)

    def test_interruption_reports_fixed_message(self):
        source = self.write_report(self.fixture())
        output = self.work / "report.xml"
        before = set(self.work.iterdir())
        with patch(
            "baremon_access_regression.junit.os.link", side_effect=KeyboardInterrupt
        ):
            self.assertEqual(
                self.convert(source, output), (2, "", "ERROR junit interrupted\n")
            )
        self.assertEqual(set(self.work.iterdir()), before)
