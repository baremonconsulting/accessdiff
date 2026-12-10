"""Verify the installed command with a synthetic Snowflake session."""

import io
import os
import shutil
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType
from unittest.mock import Mock, patch

import yaml

from accessdiff.cli import main
from accessdiff.pilot import CONTEXT_SQL

REFERENCE = Path(__file__).resolve().parents[1] / "examples/reference"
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
IDENTITIES = {"a_service": "EXAMPLE_SERVICE", "a_agent": "EXAMPLE_AGENT", "b_service": "EXAMPLE_OTHER"}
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
        self.profiles.write_text("\n".join(
            f"[profiles.{name}]\n" + "\n".join(
                f'{key} = "{value}"' for key, value in {
                    **PROFILE, "user": user, "user_type": "SERVICE_AGENT" if name == "a_agent" else "SERVICE",
                }.items()
            )
            for name, user in IDENTITIES.items()
        ), encoding="utf-8")
        self.connect = Mock(side_effect=self.connect_profile)
        self.cursors = {}
        self.connection_objects = []
        self.rows = {name: list(rows) for name, rows in RESULTS.items()}
        self.context_overrides = {}
        self.execution_error = None

    def connect_profile(self, **kwargs):
        name = next(name for name, user in IDENTITIES.items() if kwargs.get("user") == user)
        cursor = Mock()
        context = [
            ACCOUNT, kwargs["user"], PROFILE["role"], '{"roles":"","value":"NONE"}',
            PROFILE["warehouse"], PROFILE["database"], PROFILE["schema"], name == "a_agent", "10.44.101",
        ]
        for index, value in self.context_overrides.get(name, {}).items():
            context[index] = value
        cursor.fetchone.return_value = tuple(context)
        cursor.description = ("TICKET_ID", "CONTACT_VALUE")
        cursor.fetchall.side_effect = lambda: self.rows[name]

        def execute(query, **options):
            if query not in ("USE SECONDARY ROLES NONE", CONTEXT_SQL, self.query):
                raise AssertionError("Unexpected SQL")
            if query == self.query and self.execution_error == name:
                raise RuntimeError("PRIVATE_SQL_OR_SECRET_MARKER")
            return cursor

        cursor.execute.side_effect = execute
        self.cursors.setdefault(name, []).append(cursor)
        connection = Mock()
        connection.cursor.return_value = cursor
        self.connection_objects.append(connection)
        return connection

    def invoke(self, *args):
        env = {
            "ACTIONS_ID_TOKEN_REQUEST_URL": "https://example.actions.githubusercontent.com/token",
            "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "PRIVATE_REQUEST_CREDENTIAL",
        }
        snowflake = ModuleType("snowflake")
        connector = ModuleType("snowflake.connector")
        snowflake.connector = connector
        connector.connect = self.connect
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            patch.dict(os.environ, env, clear=True),
            patch.dict(sys.modules, {"snowflake": snowflake, "snowflake.connector": connector}),
            patch("accessdiff.pilot.github_id_token", return_value="PRIVATE_ID_TOKEN") as token_request,
            redirect_stdout(stdout), redirect_stderr(stderr),
        ):
            status = main(["test", str(self.suite), "--profiles", str(self.profiles), *args])
        self.token_request = token_request
        output = stdout.getvalue() + stderr.getvalue()
        for value in (ACCOUNT, *IDENTITIES.values(), "PRIVATE_REQUEST_CREDENTIAL", "PRIVATE_ID_TOKEN",
                      "PRIVATE_SQL_OR_SECRET_MARKER", "synthetic-a-two", "***MASKED***", "SELECT"):
            self.assertNotIn(value, output)
        return status, output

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
            cursor, = cursors
            self.assertEqual([call.args[0] for call in cursor.execute.call_args_list],
                             ["USE SECONDARY ROLES NONE", CONTEXT_SQL, self.query])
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

    def test_exact_row_set_is_order_independent_and_duplicates_fail(self):
        self.rows["a_service"].reverse()
        self.assertEqual(self.invoke()[0], 0)
        self.rows["a_service"] = [RESULTS["a_service"][0]] * 2
        self.assertEqual(self.invoke()[0], 1)

    def test_a_case_can_expect_no_visible_rows(self):
        self.rows["b_service"] = []
        self.edit_suite(lambda suite: suite["tests"][2].update(expect={
            "count": 0, "ticket_ids": [], "contacts": {},
        }))
        self.assertEqual(self.invoke()[0], 0)

    def test_each_context_mismatch_fails_before_the_fixture_query(self):
        for index, value in {
            0: "WRONG-ACCOUNT", 1: "WRONG_USER", 2: "WRONG_ROLE", 3: '{"roles":["EXTRA"],"value":"ALL"}',
            4: "WRONG_WAREHOUSE", 5: "WRONG_DB", 6: "WRONG_SCHEMA", 7: "false",
        }.items():
            with self.subTest(field=index):
                self.cursors.clear()
                self.context_overrides = {"a_service": {index: value}}
                code, output = self.invoke()
                self.assertEqual(code, 2)
                self.assertIn("ERROR a_service_tickets", output)
                cursor, = self.cursors["a_service"]
                self.assertEqual([call.args[0] for call in cursor.execute.call_args_list],
                                 ["USE SECONDARY ROLES NONE", CONTEXT_SQL])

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
            lambda suite: suite["tests"][2]["expect"].update(contacts={"B-001": None, "B-002": "contact"}),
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
        query_file.write_text("-- SELECT in a comment\nVALUES (1, 2);\n", encoding="utf-8")
        self.assertEqual(self.invoke()[0], 2)
        self.connect.assert_not_called()

    def test_administrative_profile_disables_the_run(self):
        self.profiles.write_text(self.profiles.read_text().replace(
            'role = "EXAMPLE_READER"', 'role = "ACCOUNTADMIN"', 1,
        ), encoding="utf-8")
        self.assertEqual(self.invoke()[0], 2)
        self.connect.assert_not_called()

    def test_selected_named_connection_uses_the_verified_profile_and_query_tag(self):
        connections = self.directory / "connections.toml"
        connections.write_text('[a_agent]\nauthenticator = "SNOWFLAKE_JWT"\n', encoding="utf-8")
        status, output = self.invoke("--profile", "a_agent", "--connections", str(connections),
                                     "--query-tag", "ACD5:123:1:baseline")
        self.assertEqual(status, 0)
        self.assertIn("Selected profile: a_agent", output)
        self.token_request.assert_not_called()
        self.connect.assert_called_once()
        settings = self.connect.call_args.kwargs
        self.assertEqual(settings["connection_name"], "a_agent")
        self.assertEqual(settings["connections_file_path"], str(connections))
        self.assertEqual(settings["user"], IDENTITIES["a_agent"])
        self.assertEqual(settings["role"], PROFILE["role"])
        self.assertEqual(settings["session_parameters"]["QUERY_TAG"], "ACD5:123:1:baseline:a_agent")
        self.assertIs(settings["session_parameters"]["USE_CACHED_RESULT"], False)

    def test_named_connection_and_tag_errors_prevent_any_login(self):
        connections = self.directory / "connections.toml"
        options = ("--profile", "a_service", "--connections", str(connections))
        connections.write_text('[a_agent]\n', encoding="utf-8")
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

    def test_explicit_required_profiles_cannot_be_omitted_from_the_suite(self):
        def omit_required(suite):
            suite.pop("controlled_regression")
            suite["required_profiles"] = list(IDENTITIES)
            suite["tests"].pop()
        self.edit_suite(omit_required)
        self.assertEqual(self.invoke()[0], 2)
        self.connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
