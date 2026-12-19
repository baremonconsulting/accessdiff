"""Verify the installed command with a synthetic Snowflake session."""

import io
import json
import os
import shutil
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, time
from decimal import Decimal
from errno import EOPNOTSUPP
from importlib.metadata import version as installed_version
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

import yaml

from baremon_access_regression.cli import main
from baremon_access_regression.report import tool_version
from baremon_access_regression.runner import evaluate_result
from baremon_access_regression.session import CONTEXT_SQL
from baremon_access_regression.suite import Case

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
REFERENCE = EXAMPLES / "reference"
TOOL_REVISION = "0123456789abcdef0123456789abcdef01234567"
CONTEXT_QUERY_ID = "00000000-0000-0000-0000-000000000001"
TEST_QUERY_ID = "00000000-0000-0000-0000-0000000000ab"
FAILED_QUERY_ID = "00000000-0000-0000-0000-0000000000cd"
ACCOUNT = "EXAMPLE_ORG-EXAMPLE_ACCOUNT"
PROFILE = {
    "account": ACCOUNT,
    "user": "EXAMPLE_SERVICE",
    "user_type": "SERVICE",
    "role": "EXAMPLE_READER",
    "warehouse": "EXAMPLE_WH",
    "database": "EXAMPLE_DB",
    "schema": "REFERENCE",
}
IDENTITIES = {
    "a_service": "EXAMPLE_SERVICE",
    "a_agent": "EXAMPLE_AGENT",
    "b_service": "EXAMPLE_OTHER",
}
RESULTS = {
    "a_service": [("A-001", "synthetic-a-one"), ("A-002", "synthetic-a-two")],
    "a_agent": [("A-001", "***MASKED***"), ("A-002", "***MASKED***")],
    "b_service": [("B-001", "synthetic-b-one"), ("B-002", "synthetic-b-two")],
}


class SuiteCommandTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.suite = self.directory / "suite.yaml"
        self.profiles = self.directory / "profiles.toml"
        shutil.copytree(REFERENCE / "queries", self.directory / "queries")
        self.suite.write_bytes((REFERENCE / "expectations-v1.yaml").read_bytes())
        self.query = (self.directory / "queries/visible-tickets.sql").read_text()
        self.profiles.write_text(
            "\n".join(
                f"[profiles.{name}]\n"
                + "\n".join(
                    f'{key} = "{value}"'
                    for key, value in {
                        **PROFILE,
                        "user": user,
                        "user_type": "SERVICE_AGENT"
                        if name == "a_agent"
                        else "SERVICE",
                    }.items()
                )
                for name, user in IDENTITIES.items()
            ),
            encoding="utf-8",
        )
        self.connect = Mock(side_effect=self.connect_profile)
        self.cursors = {}
        self.connection_objects = []
        self.rows = {name: list(rows) for name, rows in RESULTS.items()}
        self.descriptions = {}
        self.context_overrides = {}
        self.query_errors = {}
        self.fetch_errors = {}
        self.execution_error = None
        self.error_query_id = None

    def connect_profile(self, **kwargs):
        connection = Mock()
        connection.cursor.side_effect = lambda: self.open_cursor(**kwargs)
        self.connection_objects.append(connection)
        return connection

    def open_cursor(self, **kwargs):
        name = next(
            name for name, user in IDENTITIES.items() if kwargs.get("user") == user
        )
        cursor = Mock()
        context = [
            ACCOUNT,
            kwargs["user"],
            PROFILE["role"],
            '{"roles":"","value":"NONE"}',
            PROFILE["warehouse"],
            PROFILE["database"],
            PROFILE["schema"],
            name == "a_agent",
            "10.44.101",
        ]
        for index, value in self.context_overrides.get(name, {}).items():
            context[index] = value
        cursor.fetchone.return_value = tuple(context)
        cursor.description = self.descriptions.get(name, ("TICKET_ID", "CONTACT_VALUE"))
        cursor.fetchmany.side_effect = self.fetch_errors.get(
            name, lambda size: self.rows[name][:size]
        )

        def execute(query, **options):
            if query not in ("USE SECONDARY ROLES NONE", CONTEXT_SQL, self.query):
                raise AssertionError("Unexpected SQL")
            if query == self.query:
                if name in self.query_errors:
                    raise self.query_errors[name]
                if self.execution_error == name:
                    error = RuntimeError("PRIVATE_SQL_OR_SECRET_MARKER")
                    error.sfqid = self.error_query_id
                    raise error
                cursor.sfqid = TEST_QUERY_ID.upper()
            else:
                cursor.sfqid = CONTEXT_QUERY_ID
            return cursor

        cursor.execute.side_effect = execute
        self.cursors.setdefault(name, []).append(cursor)
        return cursor

    def invoke_raw(self, *args, environment=None):
        env = {
            "ACTIONS_ID_TOKEN_REQUEST_URL": "https://example.actions.githubusercontent.com/token",
            "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "PRIVATE_REQUEST_CREDENTIAL",
        }
        env.update(environment or {})
        snowflake = ModuleType("snowflake")
        connector = ModuleType("snowflake.connector")
        snowflake.connector = connector
        connector.connect = self.connect
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            patch.dict(os.environ, env, clear=True),
            patch.dict(
                sys.modules, {"snowflake": snowflake, "snowflake.connector": connector}
            ),
            patch(
                "baremon_access_regression.session.github_id_token",
                return_value="PRIVATE_ID_TOKEN",
            ) as token_request,
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            status = main(
                ["test", str(self.suite), "--profiles", str(self.profiles), *args]
            )
        self.token_request = token_request
        return status, stdout.getvalue(), stderr.getvalue()

    def invoke(self, *args):
        status, stdout, stderr = self.invoke_raw(*args)
        output = stdout + stderr
        for value in (
            ACCOUNT,
            *IDENTITIES.values(),
            "PRIVATE_REQUEST_CREDENTIAL",
            "PRIVATE_ID_TOKEN",
            "PRIVATE_SQL_OR_SECRET_MARKER",
            "synthetic-a-two",
            "***MASKED***",
            "SELECT",
        ):
            self.assertNotIn(value, output)
        return status, output

    def invoke_report(self, *args, name="example", policy="team-visibility-v1"):
        path = self.directory / f"{name}.json"
        code, output = self.invoke(
            "--report",
            str(path),
            "--run-id",
            name,
            "--attempt",
            "2",
            "--tool-revision",
            TOOL_REVISION,
            "--policy-revision",
            policy,
            "--context-revision",
            "example-profiles-v1",
            "--query-tag",
            "PRIVATE_QUERY_TAG",
            *args,
        )
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        content = path.read_text(encoding="utf-8")
        for value in (
            ACCOUNT,
            *IDENTITIES.values(),
            PROFILE["role"],
            PROFILE["warehouse"],
            PROFILE["database"],
            PROFILE["schema"],
            "PRIVATE_",
            "SELECT",
            "A-001",
            "A-002",
            "A-UNKNOWN",
            "B-001",
            "B-002",
            "synthetic-",
            "***MASKED***",
        ):
            self.assertNotIn(value, content)
        self.assertNotIn("PRIVATE_", output)
        return code, json.loads(content)

    def test_validate_checks_run_configuration_without_connecting(self):
        connections = self.directory / "connections.toml"
        connections.write_text('[a_agent]\nuser = "EXAMPLE_AGENT"\n', encoding="utf-8")
        command = [
            "validate",
            str(self.suite),
            "--profiles",
            str(self.profiles),
            "--profile",
            "a_agent",
            "--connections",
            str(connections),
        ]
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            patch("baremon_access_regression.runner.connect_profile") as connect,
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            self.assertEqual(main(command), 0)
            connections.write_text(
                '[a_agent]\nuser = "EXAMPLE_OTHER"\n', encoding="utf-8"
            )
            self.assertEqual(main(command), 2)
        connect.assert_not_called()
        self.assertEqual(
            stdout.getvalue(), "Suite configuration validated (tests=1, profiles=1).\n"
        )
        self.assertIn("named Snowflake connection fields must match", stderr.getvalue())

    def test_reference_report_outcomes(self):
        expected_tool_version = tool_version()

        def fixture_version(package):
            return (
                "5.3.0"
                if package == "snowflake-connector-python"
                else installed_version(package)
            )

        for name, code, outcome, statuses in (
            ("pass", 0, "PASS", ["PASS", "PASS", "PASS"]),
            ("fail", 1, "FAIL", ["FAIL", "FAIL", "PASS"]),
            ("error", 2, "ERROR", ["PASS", "ERROR", "PASS"]),
            ("incomplete", 0, "INCOMPLETE", ["NOT_RUN", "PASS", "NOT_RUN"]),
            ("incomparable", 1, "FAIL", ["FAIL", "FAIL", "PASS"]),
        ):
            self.rows = {profile: list(rows) for profile, rows in RESULTS.items()}
            self.execution_error = None
            policy = "team-visibility-v1"
            options = ()
            if outcome == "FAIL":
                policy = "omit-a-002-v1"
                self.rows["a_service"].pop()
                self.rows["a_agent"].pop()
            if name == "error":
                self.execution_error = "a_agent"
                self.error_query_id = FAILED_QUERY_ID
            if name == "incomplete":
                options = ("--profile", "a_agent")
            if name == "incomparable":
                self.edit_suite(lambda suite: suite["revisions"].update(data="data-v2"))

            for version in (1, 2):
                with (
                    self.subTest(example=name, version=version),
                    patch(
                        "baremon_access_regression.report.utc_timestamp",
                        side_effect=[
                            "2026-01-02T03:04:05.000000Z",
                            "2026-01-02T03:04:06.000000Z",
                        ],
                    ),
                    patch(
                        "baremon_access_regression.report.platform.python_version",
                        return_value="3.12.16",
                    ),
                    patch(
                        "baremon_access_regression.report.version",
                        side_effect=fixture_version,
                    ),
                ):
                    run_id = f"example-{name}-v{version}"
                    version_option = ("--report-version", "2") if version == 2 else ()
                    status, report = self.invoke_report(
                        *options,
                        *version_option,
                        name=run_id,
                        policy=policy,
                    )
                    self.assertEqual(status, code)
                    self.assertEqual(report["status"], outcome)
                    self.assertEqual(
                        [item["status"] for item in report["results"]], statuses
                    )
                    self.assertNotIn(TEST_QUERY_ID, json.dumps(report))
                    self.assertNotIn(FAILED_QUERY_ID, json.dumps(report))

                    directory = EXAMPLES / "reports"
                    if version == 2:
                        directory /= "v2"
                    reference = json.loads(
                        (directory / f"{name}.json").read_text(encoding="utf-8")
                    )
                    reference["run_id"] = run_id
                    reference["tool"]["version"] = expected_tool_version
                    self.assertEqual(report, reference)

    def test_report_hard_link_failure_stops_before_connection(self):
        report = self.directory / "report.json"
        prior = self.directory / "prior-evidence.json"
        prior.write_bytes(b"retained synthetic evidence")
        before = set(self.directory.iterdir())
        with patch(
            "baremon_access_regression.report.os.link",
            side_effect=OSError(EOPNOTSUPP, "hard links unsupported"),
        ) as link:
            self.assertEqual(
                self.invoke("--report", str(report)),
                (2, "ERROR report — use a new writable report path\n"),
            )
        link.assert_called_once()
        self.connect.assert_not_called()
        self.token_request.assert_not_called()
        self.assertFalse(report.exists())
        self.assertEqual(prior.read_bytes(), b"retained synthetic evidence")
        self.assertEqual(set(self.directory.iterdir()), before)

    def test_attempt_outside_storage_range_is_rejected_before_writing(self):
        path = self.directory / "report.json"
        for attempt in (0, 10**38):
            with self.subTest(attempt=attempt):
                with self.assertRaises(SystemExit) as failure:
                    self.invoke("--report", str(path), "--attempt", str(attempt))
                self.assertEqual(failure.exception.code, 2)
                self.assertFalse(path.exists())
                self.connect.assert_not_called()

    def test_v2_report_records_utc_and_only_verified_runtime_with_a_v1_suite(self):
        started = "2026-01-02T03:04:05.000000Z"
        finished = "2026-01-02T03:04:06.000000Z"
        self.context_overrides["a_service"] = {8: "10.44.102"}
        self.context_overrides["a_agent"] = {1: "WRONG_AGENT_USER"}
        self.execution_error = "b_service"
        with (
            patch(
                "baremon_access_regression.report.utc_timestamp",
                side_effect=[started, finished],
            ),
            patch(
                "baremon_access_regression.report.platform.python_version",
                return_value="3.12.16",
            ),
            patch(
                "baremon_access_regression.report.version",
                side_effect={
                    "baremon-access-regression": "0.1.0",
                    "snowflake-connector-python": "5.3.0",
                }.__getitem__,
            ),
        ):
            code, report = self.invoke_report("--report-version", "2")
        self.assertEqual(
            (code, report["schema_version"], report["status"]), (2, 2, "ERROR")
        )
        self.assertEqual(report["revisions"]["expectations"], "expectations-v1")
        self.assertEqual(
            (report["started_at"], report["finished_at"]), (started, finished)
        )
        self.assertNotIn("imported_at", report)
        runtime = {"python": "3.12.16", "connector": "5.3.0"}
        self.assertEqual(
            [case["runtime"] for case in report["results"]],
            [
                {**runtime, "snowflake": "10.44.102"},
                None,
                {**runtime, "snowflake": "10.44.101"},
            ],
        )

    def test_v2_checkpoint_carries_a_start_and_interruption_finalizes_its_time(self):
        started = "2026-01-02T03:04:05.000000Z"
        finished = "2026-01-02T03:04:06.000000Z"
        path = self.directory / "example.json"

        def interrupt(**_):
            checkpoint = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(checkpoint["started_at"], started)
            self.assertIsNone(checkpoint["finished_at"])
            raise KeyboardInterrupt

        self.connect.side_effect = interrupt
        with patch(
            "baremon_access_regression.report.utc_timestamp",
            side_effect=[started, finished],
        ):
            code, report = self.invoke_report("--report-version", "2")
        self.assertEqual(
            (code, report["run_error"], report["finished_at"]),
            (2, "INTERRUPTED", finished),
        )
        self.assertIsNone(report["results"][0]["runtime"])

    def test_selected_failure_preserves_the_outcome_without_claiming_suite_coverage(
        self,
    ):
        self.rows["a_service"].pop()
        code, report = self.invoke_report("--profile", "a_service")
        self.assertEqual(code, 1)
        self.assertEqual(report["status"], "INCOMPLETE")
        self.assertEqual(report["selected_profile"], "a_service")
        self.assertEqual(
            [item["status"] for item in report["results"]],
            ["FAIL", "NOT_RUN", "NOT_RUN"],
        )

        def keep_service_only(suite):
            suite["tests"] = suite["tests"][:1]

        self.edit_suite(keep_service_only)
        code, report = self.invoke_report(
            "--profile", "a_service", name="single-profile-suite"
        )
        self.assertEqual(code, 1)
        self.assertTrue(report["complete"])
        self.assertEqual(report["status"], "FAIL")

    def test_internal_report_uses_the_fixture_query_id_after_verified_context(self):
        self.execution_error = "a_agent"
        self.error_query_id = FAILED_QUERY_ID.upper()
        self.context_overrides["b_service"] = {1: "WRONG_USER"}
        code, report = self.invoke_report("--include-query-ids")
        self.assertEqual(code, 2)
        self.assertEqual(report["visibility"], "internal")
        service, agent, invalid = report["results"]
        self.assertEqual(service["query_id"], TEST_QUERY_ID)
        self.assertEqual(agent["query_id"], FAILED_QUERY_ID)
        self.assertEqual(agent["diagnostic"], "QUERY_ERROR")
        self.assertTrue(agent["context"]["agent_activated"])
        self.assertEqual(invalid["diagnostic"], "CONTEXT_ERROR")
        self.assertIsNone(invalid["context"])
        self.assertIsNone(invalid["query_id"])

    def test_missing_query_id_does_not_copy_the_previous_statement_or_exception(self):
        self.execution_error = "a_agent"
        for name, value in (
            ("absent", None),
            ("unsafe", "PRIVATE_SQL_OR_SECRET_MARKER"),
        ):
            with self.subTest(value=name):
                self.error_query_id = value
                _, report = self.invoke_report("--include-query-ids", name=name)
                self.assertIsNone(report["results"][1]["query_id"])
                self.assertNotIn(CONTEXT_QUERY_ID, json.dumps(report))

    def test_the_query_id_survives_a_fetch_error(self):
        self.fetch_errors["a_service"] = RuntimeError("PRIVATE_FETCH_ERROR")
        code, report = self.invoke_report(
            "--profile", "a_service", "--include-query-ids"
        )
        self.assertEqual(code, 2)
        result = report["results"][0]
        self.assertEqual(result["status"], "ERROR")
        self.assertEqual(result["diagnostic"], "QUERY_ERROR")
        self.assertEqual(result["query_id"], TEST_QUERY_ID)

    def test_a_login_failure_has_no_verified_context_or_query_id(self):
        self.connect.side_effect = RuntimeError("PRIVATE_AUTH")
        code, report = self.invoke_report("--include-query-ids")
        self.assertEqual(code, 2)
        self.assertTrue(report["complete"])
        self.assertEqual(report["status"], "ERROR")
        for result in report["results"]:
            self.assertEqual(result["diagnostic"], "CONNECTION_ERROR")
            self.assertIsNone(result["context"])
            self.assertIsNone(result["query_id"])

    def test_report_distinguishes_mismatch_categories_without_showing_values(self):
        self.rows["a_service"][0] = ("A-UNKNOWN", "PRIVATE_CONTACT")
        self.rows["a_agent"][0] = ("A-001", "PRIVATE_CONTACT")
        code, report = self.invoke_report()
        self.assertEqual(code, 1)
        self.assertEqual(
            [item["diagnostic"] for item in report["results"]],
            ["TICKET_IDS_MISMATCH", "CONTACT_VALUE_MISMATCH", None],
        )

    def test_interruption_preserves_completed_and_pending_tests(self):
        path = self.directory / "example.json"
        checkpoints = []

        def interrupt_after_first_profile(**kwargs):
            checkpoints.append(json.loads(path.read_text(encoding="utf-8")))
            if kwargs["user"] == IDENTITIES["a_agent"]:
                raise KeyboardInterrupt
            return self.connect_profile(**kwargs)

        self.connect.side_effect = interrupt_after_first_profile
        code, report = self.invoke_report()
        self.assertEqual(code, 2)
        self.assertEqual(len(checkpoints), 2)
        self.assertEqual(
            [r["status"] for r in checkpoints[0]["results"]],
            ["NOT_RUN", "NOT_RUN", "NOT_RUN"],
        )
        self.assertEqual(
            [r["status"] for r in checkpoints[1]["results"]],
            ["PASS", "NOT_RUN", "NOT_RUN"],
        )
        self.assertFalse(report["complete"])
        self.assertEqual(report["status"], "INCOMPLETE")
        self.assertEqual(report["run_error"], "INTERRUPTED")
        self.assertEqual(
            [r["status"] for r in report["results"]], ["PASS", "ERROR", "NOT_RUN"]
        )
        self.assertEqual(report["results"][1]["diagnostic"], "INTERRUPTED")

    def test_configuration_error_keeps_a_validated_manifest(self):
        self.profiles.unlink()
        code, report = self.invoke_report()
        self.assertEqual(code, 2)
        self.assertEqual(report["status"], "INCOMPLETE")
        self.assertEqual(report["run_error"], "CONFIGURATION_ERROR")
        self.assertEqual(report["revisions"]["expectations"], "expectations-v1")
        self.assertEqual(report["required_profiles"], sorted(IDENTITIES))
        self.assertEqual([r["status"] for r in report["results"]], ["NOT_RUN"] * 3)
        self.connect.assert_not_called()

    def test_report_defaults_and_unreadable_suite(self):
        path = self.directory / "report.json"
        self.suite.unlink()
        code, _ = self.invoke("--report", str(path))
        self.assertEqual(code, 2)
        report = json.loads(path.read_text())
        self.assertRegex(
            report["run_id"], r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$"
        )
        self.assertEqual(report["attempt"], 1)
        self.assertIsNone(report["tool"]["revision"])
        self.assertEqual(report["run_error"], "CONFIGURATION_ERROR")
        self.assertTrue(
            all(revision is None for revision in report["revisions"].values())
        )
        self.assertEqual(report["results"], [])
        self.connect.assert_not_called()

    def test_reports_require_a_new_file_before_connecting(self):
        prior = self.directory / "prior.json"
        prior.write_text("original evidence", encoding="utf-8")
        self.assertEqual(self.invoke("--report", str(prior))[0], 2)
        self.assertEqual(prior.read_text(encoding="utf-8"), "original evidence")
        self.assertEqual(
            self.invoke("--report", str(self.directory / "absent" / "report.json"))[0],
            2,
        )
        self.connect.assert_not_called()

    def edit_suite(self, edit):
        document = yaml.safe_load(self.suite.read_text())
        edit(document)
        self.suite.write_text(yaml.safe_dump(document), encoding="utf-8")

    def test_baseline_runs_all_required_profiles_with_exact_contacts(self):
        code, output = self.invoke()
        self.assertEqual(code, 0)
        self.assertEqual(self.connect.call_count, 3)
        self.assertEqual(self.token_request.call_count, 3)
        for call in self.connect.call_args_list:
            self.assertEqual(call.kwargs["authenticator"], "WORKLOAD_IDENTITY")
            self.assertEqual(call.kwargs["workload_identity_provider"], "OIDC")
        self.assertIn("PASS", output)
        self.assertEqual(set(self.cursors), set(IDENTITIES))
        for cursors in self.cursors.values():
            (cursor,) = cursors
            self.assertEqual(
                [call.args[0] for call in cursor.execute.call_args_list],
                ["USE SECONDARY ROLES NONE", CONTEXT_SQL, self.query],
            )
            self.assertEqual(cursor.execute.call_args.kwargs.get("num_statements"), 1)
            cursor.close.assert_called_once()
        for connection in self.connection_objects:
            connection.close.assert_called_once()

    def test_valid_session_reports_missing_row_and_incorrect_mask_as_fail(self):
        self.rows["a_service"] = RESULTS["a_service"][:1]
        self.rows["a_agent"] = [("A-001", "synthetic-a-one"), RESULTS["a_agent"][1]]
        code, output = self.invoke()
        self.assertEqual(code, 1)
        self.assertIn("FAIL a_service_tickets", output)
        self.assertIn("FAIL a_agent_tickets", output)
        self.assertIn("PASS b_service_tickets", output)

    def test_six_cases_share_two_connections_and_verify_each_context(self):
        def repeat_cases(suite):
            original = suite["tests"][:2]
            suite["tests"] = [
                {**test, "id": f"{test['id']}_{index}"}
                for index in range(3)
                for test in original
            ]

        self.edit_suite(repeat_cases)
        code, report = self.invoke_report()
        self.assertEqual((code, report["status"]), (0, "PASS"))
        self.assertEqual(len(report["results"]), 6)
        self.assertEqual(self.connect.call_count, 2)
        for connection in self.connection_objects:
            self.assertEqual(connection.cursor.call_count, 3)
            connection.close.assert_called_once()
        for cursors in self.cursors.values():
            for cursor in cursors:
                self.assertEqual(
                    [call.args[0] for call in cursor.execute.call_args_list],
                    ["USE SECONDARY ROLES NONE", CONTEXT_SQL, self.query],
                )
                cursor.close.assert_called_once()

    def test_context_is_checked_after_discarding_a_failed_connection(self):
        def repeat_case(suite):
            test = suite["tests"][0]
            suite["tests"] = [{**test, "id": f"case_{n}"} for n in range(3)]

        def connect(**kwargs):
            attempt = len(self.connection_objects)
            self.execution_error = "a_service" if attempt == 0 else None
            self.context_overrides["a_service"] = (
                {2: "PRIVATE_RECONNECTED_ROLE"} if attempt == 1 else {}
            )
            return self.connect_profile(**kwargs)

        self.edit_suite(repeat_case)
        self.connect.side_effect = connect
        code, report = self.invoke_report()
        self.assertEqual(code, 2)
        self.assertEqual(
            [case["diagnostic"] for case in report["results"]],
            ["QUERY_ERROR", "CONTEXT_ERROR", None],
        )
        self.assertEqual(self.connect.call_count, 3)
        self.assertEqual(self.cursors["a_service"][1].execute.call_count, 2)
        self.assertNotIn("PRIVATE_RECONNECTED_ROLE", json.dumps(report))
        self.assertNotIn("PRIVATE_SQL_OR_SECRET_MARKER", json.dumps(report))
        for connection in self.connection_objects:
            connection.close.assert_called_once()

    def test_extra_rows_are_detected_with_one_bounded_fetch(self):
        self.rows["a_service"] += [("EXTRA", "PRIVATE_CONTACT")] * 100
        code, report = self.invoke_report("--profile", "a_service", name="legacy")
        self.assertEqual(code, 1)
        self.assertEqual(report["results"][0]["diagnostic"], "ROW_COUNT_MISMATCH")
        cursor = self.cursors["a_service"][-1]
        cursor.fetchmany.assert_called_once_with(len(RESULTS["a_service"]) + 1)
        cursor.fetchall.assert_not_called()
        self.assertNotIn("PRIVATE_CONTACT", json.dumps(report))

        self.general_suite(
            self.named_test(
                "a_service",
                {
                    "kind": "rows",
                    "columns": {"TICKET_ID": "string", "CONTACT_VALUE": "string"},
                    "key": ["TICKET_ID"],
                    "rows": [],
                },
            )
        )
        code, report = self.invoke_report("--profile", "a_service", name="named")
        self.assertEqual(code, 1)
        self.assertEqual(report["results"][0]["diagnostic"], "ROW_COUNT_MISMATCH")
        cursor = self.cursors["a_service"][-1]
        cursor.fetchmany.assert_called_once_with(1)
        cursor.fetchall.assert_not_called()
        self.assertNotIn("PRIVATE_CONTACT", json.dumps(report))

    def test_exact_row_set_is_order_independent_and_duplicates_fail(self):
        self.rows["a_service"].reverse()
        self.assertEqual(self.invoke()[0], 0)
        self.rows["a_service"] = [RESULTS["a_service"][0]] * 2
        self.assertEqual(self.invoke()[0], 1)

    def test_a_case_can_expect_no_visible_rows(self):
        self.rows["b_service"] = []
        self.edit_suite(
            lambda suite: suite["tests"][2].update(
                expect={
                    "count": 0,
                    "ticket_ids": [],
                    "contacts": {},
                }
            )
        )
        self.assertEqual(self.invoke()[0], 0)

    def test_each_context_mismatch_fails_before_the_fixture_query(self):
        for index, value in {
            0: "WRONG-ACCOUNT",
            1: "WRONG_USER",
            2: "WRONG_ROLE",
            3: '{"roles":["EXTRA"],"value":"ALL"}',
            4: "WRONG_WAREHOUSE",
            5: "WRONG_DB",
            6: "WRONG_SCHEMA",
            7: "false",
        }.items():
            with self.subTest(field=index):
                self.cursors.clear()
                self.context_overrides = {"a_service": {index: value}}
                code, output = self.invoke()
                self.assertEqual(code, 2)
                self.assertIn("ERROR a_service_tickets", output)
                (cursor,) = self.cursors["a_service"]
                self.assertEqual(
                    [call.args[0] for call in cursor.execute.call_args_list],
                    ["USE SECONDARY ROLES NONE", CONTEXT_SQL],
                )

    def test_error_takes_precedence_over_a_verified_deviation(self):
        self.rows["a_service"] = RESULTS["a_service"][:1]
        self.execution_error = "a_agent"
        code, output = self.invoke()
        self.assertEqual(code, 2)
        self.assertIn("FAIL a_service_tickets", output)
        self.assertIn("ERROR a_agent_tickets", output)
        self.assertIn("PASS b_service_tickets", output)

    def test_login_and_interrupted_run_are_errors(self):
        self.connect.side_effect = RuntimeError("PRIVATE_SQL_OR_SECRET_MARKER")
        code, output = self.invoke()
        self.assertEqual(code, 2)
        self.assertIn("ERROR", output)
        self.assertFalse(self.cursors)
        self.connect.side_effect = KeyboardInterrupt
        code, output = self.invoke()
        self.assertEqual(code, 2)
        self.assertIn("ERROR", output)
        self.assertNotIn("PASS", output)

    def test_invalid_entire_suite_never_opens_a_connection(self):
        original = self.suite.read_text()
        invalid = (
            lambda suite: suite.update(tests=[]),
            lambda suite: suite.update(schema_version=True),
            lambda suite: suite["tests"][1].update(id=suite["tests"][0]["id"]),
            lambda suite: suite["tests"][2].update(profile="missing"),
            lambda suite: suite["tests"][2].update(query="queries/missing.sql"),
            lambda suite: suite["tests"][2].update(query="../outside.sql"),
            lambda suite: suite["tests"][2]["expect"].update(count=True),
            lambda suite: suite["tests"][2]["expect"].update(
                contacts={"B-001": None, "B-002": "contact"}
            ),
        )
        for edit in invalid:
            with self.subTest(edit=edit):
                self.suite.write_text(original, encoding="utf-8")
                self.edit_suite(edit)
                code, output = self.invoke()
                self.assertEqual(code, 2)
                self.assertIn("ERROR", output)
                self.connect.assert_not_called()
        self.suite.write_text("schema_version: 1\n" + original, encoding="utf-8")
        self.assertEqual(self.invoke()[0], 2)
        self.connect.assert_not_called()

    def test_non_select_query_is_rejected_before_login(self):
        query_file = self.directory / "queries/visible-tickets.sql"
        query_file.write_text(
            "-- SELECT in a comment\nVALUES (1, 2);\n", encoding="utf-8"
        )
        self.assertEqual(self.invoke()[0], 2)
        self.connect.assert_not_called()

    def test_administrative_profile_disables_the_run(self):
        self.profiles.write_text(
            self.profiles.read_text().replace(
                'role = "EXAMPLE_READER"',
                'role = "ACCOUNTADMIN"',
                1,
            ),
            encoding="utf-8",
        )
        self.assertEqual(self.invoke()[0], 2)
        self.connect.assert_not_called()

    def test_selected_named_connection_uses_the_verified_profile_and_query_tag(self):
        connections = self.directory / "connections.toml"
        connections.write_text(
            '[a_agent]\nauthenticator = "SNOWFLAKE_JWT"\n', encoding="utf-8"
        )
        connection_alias = self.directory / "connections-alias.toml"
        connection_alias.symlink_to(connections.name)
        status, output = self.invoke(
            "--profile",
            "a_agent",
            "--connections",
            str(connection_alias),
            "--query-tag",
            "snowflake-reference:123:1:baseline",
        )
        self.assertEqual(status, 0)
        self.assertIn("Selected profile: a_agent", output)
        self.token_request.assert_not_called()
        self.connect.assert_called_once()
        settings = self.connect.call_args.kwargs
        self.assertEqual(settings["connection_name"], "a_agent")
        self.assertEqual(settings["connections_file_path"], str(connections.resolve()))
        self.assertEqual(settings["user"], IDENTITIES["a_agent"])
        self.assertEqual(settings["role"], PROFILE["role"])
        self.assertEqual(
            settings["session_parameters"]["QUERY_TAG"],
            "snowflake-reference:123:1:baseline:a_agent",
        )
        self.assertIs(settings["session_parameters"]["USE_CACHED_RESULT"], False)

    def test_named_connection_and_tag_errors_prevent_any_login(self):
        connections = self.directory / "connections.toml"
        options = ("--profile", "a_service", "--connections", str(connections))
        connections.write_text("[a_agent]\n", encoding="utf-8")
        self.assertEqual(self.invoke(*options)[0], 2)
        connections.write_text('[a_service]\nrole = "WRONG_ROLE"\n', encoding="utf-8")
        self.assertEqual(self.invoke(*options)[0], 2)
        self.assertEqual(self.invoke("--query-tag", "x" * 2000)[0], 2)
        self.connect.assert_not_called()

    def test_selected_profile_runs_all_its_tests_and_must_exist(self):
        profile_text = self.profiles.read_text().split("[profiles.a_agent]")[0]
        self.profiles.write_text(profile_text, encoding="utf-8")
        self.assertEqual(self.invoke()[0], 2)
        self.connect.assert_not_called()
        self.assertEqual(self.invoke("--profile", "a_service")[0], 0)
        self.assertEqual(self.connect.call_count, 1)
        self.connect.reset_mock()
        self.assertEqual(self.invoke("--profile", "a_agent")[0], 2)
        self.connect.assert_not_called()

    def named_test(self, profile, expectation, *, control=None):
        test = {
            "id": f"{profile}_items",
            "profile": profile,
            "query": "queries/visible-tickets.sql",
            "expect": expectation,
        }
        if control is not None:
            test["control_profile"] = control
        return test

    def general_suite(self, *tests):
        self.suite.write_text(
            yaml.safe_dump(
                {
                    "schema_version": 2,
                    "revisions": {
                        "data": "data-v1",
                        "expectations": "expectations-v2",
                        "baseline_policy": "team-visibility-v1",
                    },
                    "tests": list(tests),
                }
            ),
            encoding="utf-8",
        )

    def query_error(
        self, profile, errno, sqlstate, message="PRIVATE_SQL_OR_SECRET_MARKER"
    ):
        error = RuntimeError(message)
        error.errno = errno
        error.sqlstate = sqlstate
        error.raw_msg = message
        error.sfqid = FAILED_QUERY_ID
        self.query_errors[profile] = error

    def test_named_projection_and_typed_keys_accept_nulls_and_empty_sets(self):
        expected = {
            "kind": "rows",
            "columns": {
                "ITEM": "integer",
                "TENANT": "string",
                "LABEL": "string",
                "ACTIVE": "boolean",
                "AMOUNT": "decimal",
                "SCALE": "float",
                "DAY": "date",
                "MOMENT": "timestamp",
                "CLOCK": "time",
                "DIGEST": "binary",
            },
            "key": ["TENANT", "ITEM"],
            "rows": [
                {
                    "ITEM": 1,
                    "TENANT": "demo",
                    "LABEL": None,
                    "ACTIVE": True,
                    "AMOUNT": "1.23000000000000001",
                    "SCALE": 2.5,
                    "DAY": "2026-01-02",
                    "MOMENT": "2026-01-02T03:04:05+00:00",
                    "CLOCK": "03:04:05",
                    "DIGEST": "abcd",
                },
                {
                    "ITEM": 1,
                    "TENANT": "other",
                    "LABEL": "null",
                    "ACTIVE": False,
                    "AMOUNT": 2,
                    "SCALE": 1.0,
                    "DAY": "2026-01-02",
                    "MOMENT": None,
                    "CLOCK": None,
                    "DIGEST": None,
                },
            ],
        }
        empty = {
            "kind": "rows",
            "columns": {"ITEM": "integer"},
            "key": ["ITEM"],
            "rows": [],
        }
        self.general_suite(
            self.named_test("a_service", expected), self.named_test("b_service", empty)
        )
        self.descriptions["a_service"] = [
            SimpleNamespace(name=name) for name in reversed(expected["columns"])
        ]
        self.rows["a_service"] = [
            (None, None, None, date(2026, 1, 2), 1.0, 2, False, "null", "other", 1),
            (
                bytearray.fromhex("abcd"),
                time(3, 4, 5),
                datetime.fromisoformat("2026-01-02T03:04:05+00:00"),
                date(2026, 1, 2),
                2.5,
                Decimal("1.23000000000000001"),
                True,
                None,
                "demo",
                1,
            ),
        ]
        self.descriptions["b_service"] = [("ITEM",)]
        self.rows["b_service"] = []

        code, report = self.invoke_report()
        self.assertEqual(
            (code, report["schema_version"], report["status"]), (0, 1, "PASS")
        )
        self.assertEqual(report["required_profiles"], ["a_service", "b_service"])

    def test_named_row_deviations_are_sanitized_and_exact(self):
        expected = {
            "kind": "rows",
            "columns": {"ITEM": "integer", "LABEL": "string"},
            "key": ["ITEM"],
            "rows": [{"ITEM": 1, "LABEL": None}, {"ITEM": 2, "LABEL": "example"}],
        }
        self.general_suite(self.named_test("a_service", expected))
        good = [(1, None), (2, "example")]
        for index, (names, rows, expected_diagnostic) in enumerate(
            (
                (("ITEM", "UNKNOWN_COLUMN"), good, "COLUMN_NAMES_MISMATCH"),
                (("ITEM", "ITEM"), good, "COLUMN_NAMES_MISMATCH"),
                (("ITEM", "LABEL"), [], "ROW_COUNT_MISMATCH"),
                (("ITEM", "LABEL"), [(1, None), (1, "example")], "ROW_KEYS_MISMATCH"),
                (("ITEM", "LABEL"), [(1, None), (3, "example")], "ROW_KEYS_MISMATCH"),
                (("ITEM", "LABEL"), [(True, None), good[1]], "ROW_VALUES_MISMATCH"),
                (("ITEM", "LABEL"), [(1, "null"), good[1]], "ROW_VALUES_MISMATCH"),
                (
                    ("ITEM", "LABEL"),
                    [(1, "PRIVATE_VALUE"), good[1]],
                    "ROW_VALUES_MISMATCH",
                ),
            )
        ):
            with self.subTest(diagnostic=expected_diagnostic, index=index):
                self.descriptions["a_service"] = names
                self.rows["a_service"] = rows
                code, report = self.invoke_report(name=f"named-{index}")
                self.assertEqual((code, report["status"]), (1, "FAIL"))
                self.assertEqual(
                    report["results"][0]["diagnostic"], expected_diagnostic
                )
                self.assertNotIn("PRIVATE_VALUE", json.dumps(report))

    def local_options(self, mode, version, name):
        connections = self.directory / "local-connections.toml"
        connections.write_text(
            '[a_service]\nuser = "EXAMPLE_SERVICE"\n', encoding="utf-8"
        )
        report = self.directory / f"{name}.json"
        args = [
            "--profile",
            "a_service",
            "--connections",
            str(connections),
            "--report",
            str(report),
            "--report-version",
            str(version),
            "--run-id",
            "local-example",
        ]
        if mode is not None:
            args.extend(["--local-details", mode])
        return args, report

    def local_run(self, mode, version, name):
        args, report = self.local_options(mode, version, name)
        code, stdout, stderr = self.invoke_raw(*args)
        self.token_request.assert_not_called()
        content = report.read_text(encoding="utf-8")
        self.assertEqual(report.stat().st_mode & 0o777, 0o600)
        for value in (
            ACCOUNT,
            *IDENTITIES.values(),
            PROFILE["role"],
            PROFILE["warehouse"],
            PROFILE["database"],
            PROFILE["schema"],
            "PRIVATE_",
            "SELECT",
            "A-001",
            "A-002",
            "A-003",
            "A-004",
            "synthetic-",
            "***MASKED***",
        ):
            self.assertNotIn(value, content)
        for value in (
            ACCOUNT,
            *IDENTITIES.values(),
            "PRIVATE_REQUEST_CREDENTIAL",
            "PRIVATE_ID_TOKEN",
        ):
            self.assertNotIn(value, stdout + stderr)
        return code, stdout, stderr, json.loads(content)

    def test_local_modes_preserve_legacy_outcome_and_both_report_versions(self):
        self.rows["a_service"] = [
            ("A-001", "synthetic-changed"),
            ("A-003", "synthetic-extra-value"),
        ]
        for version in (1, 2):
            with self.subTest(version=version):
                default = self.local_run(None, version, f"default-{version}")
                keys = self.local_run("keys", version, f"keys-{version}")
                values = self.local_run("values", version, f"values-{version}")
                self.assertEqual((default[0], keys[0], values[0]), (1, 1, 1))
                self.assertEqual(default[1], keys[1])
                self.assertEqual(default[1], values[1])
                self.assertEqual(default[2], "")
                for result in (default, keys, values):
                    self.assertEqual(
                        result[3]["results"][0]["diagnostic"], "TICKET_IDS_MISMATCH"
                    )
                    # The other planned profiles were not selected.
                    self.assertEqual(result[3]["status"], "INCOMPLETE")
                    result[3].pop("started_at", None)
                    result[3].pop("finished_at", None)
                self.assertEqual(default[3], keys[3])
                self.assertEqual(default[3], values[3])
                for output in (keys[2], values[2]):
                    self.assertIn(
                        "Missing keys in returned sample: [('A-002',)]", output
                    )
                    self.assertIn("Unexpected keys observed: [('A-003',)]", output)
                    self.assertIn(
                        "Key ('A-001',) — differing columns: ['CONTACT_VALUE']", output
                    )
                    self.assertNotIn("synthetic-extra-value", output)
                self.assertNotIn("synthetic-a-one", keys[2])
                self.assertNotIn("synthetic-changed", keys[2])
                self.assertIn(
                    "expected 'synthetic-a-one', observed 'synthetic-changed'",
                    values[2],
                )
                cursor = self.cursors["a_service"][-1]
                cursor.fetchmany.assert_called_once_with(3)
                cursor.fetchall.assert_not_called()

    def test_named_local_details_preserve_composite_keys_and_escape_values(self):
        expectation = {
            "kind": "rows",
            "columns": {"TEAM": "string", "ITEM": "integer", "LABEL": "string"},
            "key": ["TEAM", "ITEM"],
            "rows": [
                {"TEAM": "A", "ITEM": 1, "LABEL": None},
                {"TEAM": "A", "ITEM": 2, "LABEL": "synthetic-label"},
            ],
        }
        self.general_suite(self.named_test("a_service", expectation))
        self.descriptions["a_service"] = ("LABEL", "ITEM", "TEAM")
        self.rows["a_service"] = [
            ("synthetic\n\x1bchanged", 1, "A"),
            ("synthetic-extra", 3, "A"),
        ]
        code, stdout, stderr, report = self.local_run("values", 2, "composite")
        self.assertEqual((code, report["status"]), (1, "FAIL"))
        self.assertIn("ROW_KEYS_MISMATCH", json.dumps(report))
        self.assertIn("Missing keys in returned sample: [('A', 2)]", stderr)
        self.assertIn("Unexpected keys observed: [('A', 3)]", stderr)
        self.assertIn("Key ('A', 1) — differing columns: ['LABEL']", stderr)
        self.assertIn("expected None, observed 'synthetic\\n\\x1bchanged'", stderr)
        self.assertNotIn("\x1b", stderr)
        self.assertNotIn("synthetic-extra", stderr + stdout)

    def test_local_details_only_describe_the_overflow_sample(self):
        self.rows["a_service"] = [
            ("A-001", "synthetic-a-one"),
            ("A-003", "synthetic-three"),
            ("A-004", "synthetic-four"),
            ("A-002", "synthetic-a-two"),
        ]
        code, _, stderr, report = self.local_run("keys", 1, "overflow")
        self.assertEqual(
            (code, report["results"][0]["diagnostic"]), (1, "ROW_COUNT_MISMATCH")
        )
        self.assertIn("bounded returned sample", stderr)
        self.assertIn("Unexpected keys observed: [('A-003',), ('A-004',)]", stderr)
        self.assertIn("Missing keys in returned sample: [('A-002',)]", stderr)
        self.assertNotIn("synthetic-a-two", stderr)
        self.assertNotIn("synthetic-four", stderr)
        cursor = self.cursors["a_service"][-1]
        cursor.fetchmany.assert_called_once_with(3)
        cursor.fetchall.assert_not_called()

    def test_named_local_details_handle_duplicates_columns_and_types(self):
        expected = {
            "kind": "rows",
            "columns": {"ITEM": "integer", "LABEL": "string"},
            "key": ["ITEM"],
            "rows": [
                {"ITEM": 1, "LABEL": None},
                {"ITEM": 2, "LABEL": "synthetic-label"},
            ],
        }
        self.general_suite(self.named_test("a_service", expected))
        cases = (
            (
                ("ITEM", "LABEL"),
                [(1, None), (1, "ambiguous")],
                "ROW_KEYS_MISMATCH",
                "Duplicate keys observed: [(1,)]",
            ),
            (
                ("ITEM", "UNKNOWN"),
                [(1, None), (2, "example")],
                "COLUMN_NAMES_MISMATCH",
                "Missing columns: ['LABEL']",
            ),
            (
                ("ITEM", "ITEM"),
                [(1, None), (2, "example")],
                "COLUMN_NAMES_MISMATCH",
                "Duplicate columns: ['ITEM']",
            ),
            (
                ("ITEM", "LABEL"),
                [(True, None), (2, "synthetic-label")],
                "ROW_VALUES_MISMATCH",
                "Rows with an invalid shape or key type: 1",
            ),
            (
                ("ITEM", "LABEL"),
                [(1, ["PRIVATE_RAW_VALUE"]), (2, "synthetic-label")],
                "ROW_VALUES_MISMATCH",
                "expected None, observed <unexpected type>",
            ),
            (
                ("ITEM", "LABEL"),
                [(1,)],
                "ROW_COUNT_MISMATCH",
                "Rows with an invalid shape or key type: 1",
            ),
        )
        for index, (description, rows, diagnostic, detail) in enumerate(cases):
            with self.subTest(diagnostic=diagnostic, index=index):
                self.descriptions["a_service"] = description
                self.rows["a_service"] = rows
                code, _, stderr, report = self.local_run("values", 2, f"detail-{index}")
                self.assertEqual(
                    (code, report["results"][0]["diagnostic"]), (1, diagnostic)
                )
                self.assertIn(detail, stderr)
                self.assertNotIn("PRIVATE_RAW_VALUE", stderr)
                if index == 0:
                    self.assertNotIn("ambiguous", stderr)

    def test_local_details_require_named_connections_outside_ci(self):
        status, _, stderr = self.invoke_raw("--local-details", "values")
        self.assertEqual(status, 2)
        self.assertIn(
            "local details require a named local connection outside CI", stderr
        )
        self.connect.assert_not_called()
        for marker in ("GITHUB_ACTIONS", "CI"):
            with self.subTest(marker=marker):
                args, _ = self.local_options("keys", 1, f"ci-{marker}")
                status, _, stderr = self.invoke_raw(*args, environment={marker: "true"})
                self.assertEqual(status, 2)
                self.assertIn(
                    "local details require a named local connection outside CI", stderr
                )
                self.connect.assert_not_called()

    def test_local_details_never_fetch_an_unexpectedly_successful_denial(self):
        self.general_suite(self.named_test("a_service", {"kind": "denied"}))
        code, _, stderr, report = self.local_run("values", 2, "denial")
        self.assertEqual(
            (code, report["results"][0]["diagnostic"]), (1, "UNEXPECTED_ACCESS")
        )
        self.assertEqual(stderr, "")
        self.cursors["a_service"][-1].fetchmany.assert_not_called()

    def test_local_details_do_not_disclose_execution_errors(self):
        self.execution_error = "a_service"
        code, stdout, stderr, report = self.local_run("values", 2, "query-error")
        self.assertEqual((code, report["results"][0]["diagnostic"]), (2, "QUERY_ERROR"))
        self.assertNotIn("LOCAL DETAILS", stderr)
        self.assertNotIn("PRIVATE_SQL_OR_SECRET_MARKER", stdout + stderr)
        self.cursors["a_service"][-1].fetchmany.assert_not_called()

    def test_display_failure_preserves_the_measured_deviation(self):
        self.rows["a_service"] = []
        with patch(
            "baremon_access_regression.diagnostics._describe",
            side_effect=RuntimeError("PRIVATE_DIAG_FAILURE"),
        ):
            code, _, stderr, report = self.local_run("values", 1, "display-failure")
        self.assertEqual(
            (code, report["results"][0]["diagnostic"]), (1, "ROW_COUNT_MISMATCH")
        )
        self.assertIn("LOCAL DETAILS", stderr)
        self.assertIn("unavailable", stderr)
        self.assertNotIn("PRIVATE_DIAG_FAILURE", stderr)

    def test_missing_or_unwritable_local_stream_keeps_details_private(self):
        case = Case("synthetic", "service", "SELECT 1", {"item": "synthetic-expected"})
        closed = io.StringIO()
        closed.close()
        failing = Mock()
        failing.write.side_effect = RuntimeError("PRIVATE_STREAM_ERROR")
        for stream in (None, closed, failing):
            with self.subTest(stream=type(stream).__name__):
                cursor = Mock()
                cursor.description = ("TICKET_ID", "CONTACT_VALUE")
                cursor.fetchmany.return_value = [("item", "synthetic-observed")]
                stdout = io.StringIO()
                with redirect_stdout(stdout), patch.object(sys, "stderr", stream):
                    result = evaluate_result(
                        case, cursor, "10.44.101", None, detail_mode="values"
                    )
                self.assertEqual(result, "CONTACT_VALUE_MISMATCH")
                self.assertEqual(stdout.getvalue(), "")
                cursor.fetchmany.assert_called_once_with(2)
                cursor.fetchall.assert_not_called()

    def test_confirmed_denial_and_success_are_distinct_outcomes(self):
        rows = {
            "kind": "rows",
            "columns": {"TICKET_ID": "string"},
            "key": ["TICKET_ID"],
            "rows": [],
        }
        self.general_suite(
            self.named_test("a_service", {"kind": "denied"}),
            self.named_test("a_agent", rows),
            self.named_test("b_service", {"kind": "denied"}),
        )
        self.query_error("a_service", 3001, "42501")
        self.query_error("a_agent", 3001, "42501")
        self.rows["b_service"] = []
        code, report = self.invoke_report()
        self.assertEqual((code, report["status"]), (1, "FAIL"))
        self.assertEqual(
            [(case["status"], case["diagnostic"]) for case in report["results"]],
            [("PASS", None), ("FAIL", "ACCESS_DENIED"), ("FAIL", "UNEXPECTED_ACCESS")],
        )
        self.cursors["b_service"][0].fetchmany.assert_not_called()

    def test_confirmed_denial_also_fails_a_legacy_row_expectation(self):
        self.query_error("a_service", 3001, "42501")
        code, report = self.invoke_report()
        self.assertEqual((code, report["status"]), (1, "FAIL"))
        self.assertEqual(report["results"][0]["diagnostic"], "ACCESS_DENIED")

    def test_ambiguous_denial_requires_a_positive_verified_control(self):
        self.general_suite(
            self.named_test("a_agent", {"kind": "denied"}, control="a_service")
        )
        self.query_error(
            "a_agent",
            2003,
            "42S02",
            "PRIVATE_SQL_OR_SECRET_MARKER does not exist or not authorized",
        )
        code, report = self.invoke_report()
        self.assertEqual((code, report["status"]), (0, "PASS"))
        self.assertEqual(report["required_profiles"], ["a_agent"])
        self.assertTrue(report["results"][0]["context"]["agent_activated"])
        for profile in ("a_agent", "a_service"):
            self.assertEqual(
                [
                    call.args[0]
                    for call in self.cursors[profile][0].execute.call_args_list
                ],
                ["USE SECONDARY ROLES NONE", CONTEXT_SQL, self.query],
            )
        self.cursors["a_service"][0].fetchmany.assert_not_called()

        self.context_overrides["a_service"] = {1: "WRONG_CONTROL_USER"}
        code, report = self.invoke_report(name="unverified-control")
        self.assertEqual(code, 2)
        self.assertEqual(report["results"][0]["diagnostic"], "QUERY_ERROR")
        self.assertNotIn("WRONG_CONTROL_USER", json.dumps(report))
        self.assertEqual(self.cursors["a_service"][-1].execute.call_count, 2)

        self.context_overrides.clear()
        self.query_error("a_service", 604, "57014")
        code, report = self.invoke_report(name="timed-out-control")
        self.assertEqual(code, 2)
        self.assertEqual(report["results"][0]["diagnostic"], "QUERY_ERROR")

    def test_denial_expectation_does_not_accept_operational_errors(self):
        for index, (errno, state, detail, control) in enumerate(
            (
                (1003, "42000", "PRIVATE_SQL_OR_SECRET_MARKER", "b_service"),
                (2141, "42601", "Unknown user-defined function", "b_service"),
                (604, "57014", "PRIVATE_SQL_OR_SECRET_MARKER", "b_service"),
                (2003, "02000", "does not exist or not authorized", None),
                (2003, "42S02", "Error in secure object", "b_service"),
            )
        ):
            with self.subTest(errno=errno, index=index):
                self.general_suite(
                    self.named_test("a_agent", {"kind": "denied"}, control=control)
                )
                self.query_error("a_agent", errno, state, detail)
                code, report = self.invoke_report(name=f"operational-{index}")
                self.assertEqual((code, report["status"]), (2, "ERROR"))
                self.assertEqual(report["results"][0]["diagnostic"], "QUERY_ERROR")
        self.assertNotIn("b_service", self.cursors)
        self.context_overrides["a_agent"] = {1: "WRONG_USER"}
        code, report = self.invoke_report(name="unverified-subject")
        self.assertEqual(code, 2)
        self.assertEqual(report["results"][0]["diagnostic"], "CONTEXT_ERROR")

    def test_control_profiles_are_validated_before_the_run(self):
        self.general_suite(
            self.named_test("a_agent", {"kind": "denied"}, control="unknown_control")
        )
        self.assertEqual(self.invoke("--profile", "a_agent")[0], 2)
        self.general_suite(
            self.named_test("a_agent", {"kind": "denied"}, control="a_agent")
        )
        self.assertEqual(self.invoke()[0], 2)
        self.general_suite(
            self.named_test("a_agent", {"kind": "denied"}, control="b_service")
        )
        primary, control = self.profiles.read_text().split("[profiles.b_service]")
        self.profiles.write_text(
            primary
            + "[profiles.b_service]"
            + control.replace("REFERENCE", "OTHER_SCHEMA")
        )
        self.assertEqual(self.invoke()[0], 2)
        self.connect.assert_not_called()

    def test_invalid_general_expectations_are_rejected_before_login(self):
        valid = {
            "kind": "rows",
            "columns": {"ITEM": "integer", "LABEL": "string"},
            "key": ["ITEM"],
            "rows": [{"ITEM": 1, "LABEL": None}],
        }
        for expected in (
            {"kind": "unknown"},
            {"kind": "denied", "rows": []},
            {**valid, "columns": {"ITEM": "opaque"}},
            {**valid, "key": ["UNKNOWN"]},
            {**valid, "key": ["ITEM", "ITEM"]},
            {**valid, "rows": [{"ITEM": 1}]},
            {**valid, "rows": [{"ITEM": True, "LABEL": None}]},
            {**valid, "rows": valid["rows"] * 2},
        ):
            with self.subTest(expected=expected):
                self.general_suite(self.named_test("a_service", expected))
                self.assertEqual(self.invoke()[0], 2)
        self.connect.assert_not_called()

    def test_explicit_required_profiles_cannot_be_omitted_from_the_suite(self):
        def omit_required(suite):
            suite["required_profiles"] = list(IDENTITIES)
            suite["tests"].pop()

        self.edit_suite(omit_required)
        self.assertEqual(self.invoke()[0], 2)
        self.connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
