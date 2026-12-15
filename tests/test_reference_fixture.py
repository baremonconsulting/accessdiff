"""Portable checks of the reference data and policy expressions."""

import io
import json
import os
import re
import sqlite3
import sys
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from hashlib import sha256
from types import ModuleType
from unittest.mock import MagicMock, Mock, call, patch

from examples.reference import check_phase

ROOT = check_phase.FIXTURE
PREFIX = "BAREMON_ACCESS_REFERENCE.REFERENCE."


def sql(name):
    return (ROOT / "sql" / name).read_text(encoding="utf-8")


class ReferenceFixtureTests(unittest.TestCase):
    def setUp(self):
        self.suite = check_phase.load_suite(ROOT / "expectations-v1.yaml")

    def snapshot(self, profile, policy, *, identity=None):
        """Apply the versioned SQL expressions in SQLite using explicit context values."""
        login, user_type = check_phase.IDENTITIES[profile]
        if identity is not None:
            login = identity
        agent_value = int(user_type == "SERVICE_AGENT")

        definitions = sql("10-prepare.sql")
        tables = re.findall(
            r"CREATE TABLE (" + re.escape(PREFIX) + r"\w+)\s*(\(.*?\))",
            definitions,
            re.S,
        )
        inserts = re.findall(
            r"INSERT INTO " + re.escape(PREFIX) + r".*?;", sql("data-v1.sql"), re.S
        )
        self.assertEqual(len(tables), 2)
        self.assertEqual(len(inserts), 2)
        policy_body = (
            sql(f"policies/{policy}.sql").split("SET BODY ->", 1)[1].strip().rstrip(";")
        )
        mask = re.search(
            r"AS \(VAL VARCHAR\) RETURNS VARCHAR ->\s*(CASE.*?END);", definitions, re.S
        )
        self.assertIsNotNone(mask)
        mask_body = mask.group(1).replace("::BOOLEAN", "")

        query = (ROOT / "queries/visible-tickets.sql").read_text(encoding="utf-8")
        with closing(sqlite3.connect(":memory:")) as connection:
            connection.create_function("CURRENT_USER", 0, lambda: login)
            connection.create_function(
                "SYS_CONTEXT", 2, lambda namespace, key: agent_value
            )
            for name, definition in tables:
                connection.execute(
                    f"CREATE TABLE {name.removeprefix(PREFIX)} {definition}"
                )
            connection.executescript("\n".join(inserts).replace(PREFIX, ""))
            connection.execute(
                f"CREATE TEMP VIEW VISIBLE_TICKETS AS "
                f"SELECT TICKET_ID, {mask_body} AS CONTACT_VALUE "
                f"FROM (SELECT TICKET_ID, TEAM_ID AS TICKET_TEAM, "
                f"TICKET_ID AS POLICY_TICKET_ID, CONTACT_VALUE AS VAL FROM TICKETS) "
                f"WHERE {policy_body.replace(PREFIX, '')}"
            )
            return connection.execute(
                query.replace(PREFIX + "TICKETS", "VISIBLE_TICKETS")
            ).fetchall()

    def test_exact_baseline_regression_and_restoration(self):
        baseline_policy = self.suite["revisions"]["baseline_policy"]
        regression = self.suite["regression"]
        for name in check_phase.IDENTITIES:
            with self.subTest(profile=name):
                baseline = self.snapshot(name, baseline_policy)
                self.assertEqual(
                    check_phase.check_rows(self.suite, name, "baseline", baseline),
                    ("PASS", True),
                )

                changed = self.snapshot(name, regression["policy"])
                if name in regression["affected_profiles"]:
                    self.assertEqual(
                        [row for row in baseline if row not in changed], [baseline[1]]
                    )
                    self.assertEqual(baseline[1][0], "A-002")
                    self.assertEqual(
                        check_phase.check_rows(self.suite, name, "regression", changed),
                        ("FAIL", True),
                    )
                else:
                    self.assertEqual(changed, baseline)
                    self.assertEqual(
                        check_phase.check_rows(self.suite, name, "regression", changed),
                        ("PASS", True),
                    )
                restored = self.snapshot(name, baseline_policy)
                self.assertEqual(restored, baseline)
                self.assertEqual(
                    check_phase.check_rows(self.suite, name, "restored", restored),
                    ("PASS", True),
                )

    def test_unknown_identity_gets_no_rows(self):
        baseline = self.suite["revisions"]["baseline_policy"]
        self.assertEqual(self.snapshot("a_service", baseline, identity="UNMAPPED"), [])

    def test_exact_mask_when_agent_is_active(self):
        baseline = self.suite["revisions"]["baseline_policy"]
        self.assertEqual(
            self.snapshot("a_agent", baseline),
            [
                ("A-001", "***MASKED***"),
                ("A-002", "***MASKED***"),
            ],
        )

    def test_wrong_omission_or_duplicate_never_proves_the_phase(self):
        exact = [("A-001", "synthetic-a-one"), ("A-002", "synthetic-a-two")]
        self.assertEqual(
            check_phase.check_rows(self.suite, "a_service", "regression", exact),
            ("PASS", False),
        )
        self.assertEqual(
            check_phase.check_rows(self.suite, "a_service", "regression", exact[1:]),
            ("FAIL", False),
        )
        self.assertEqual(
            check_phase.check_rows(
                self.suite, "a_service", "baseline", exact + exact[:1]
            ),
            ("FAIL", False),
        )

    def test_attach_policies_before_read_grant_and_drop_only_fixture_objects(self):
        enable = sql("20-enable-readers.sql")
        grant_at = enable.index("GRANT SELECT ON TABLE")
        self.assertLess(enable.index("ADD ROW ACCESS POLICY"), grant_at)
        self.assertLess(enable.index("SET MASKING POLICY"), grant_at)
        cleanup = sql("90-cleanup.sql")
        self.assertLess(
            cleanup.index("RAISE invalid_cleanup_target"), cleanup.index("DROP TABLE")
        )
        targets = re.findall(
            r"DROP (?:TABLE|ROW ACCESS POLICY|MASKING POLICY) IF EXISTS ([\w.]+);",
            cleanup,
        )
        self.assertEqual(
            targets,
            [
                PREFIX + name
                for name in (
                    "TICKETS",
                    "TEAM_VISIBILITY",
                    "CONTACT_VISIBILITY",
                    "TEAM_MEMBERS",
                )
            ],
        )
        self.assertNotRegex(cleanup, r"DROP\s+(SCHEMA|DATABASE|WAREHOUSE|USER|ROLE)")


class ReferenceSessionTests(unittest.TestCase):
    def setUp(self):
        self.profile = {
            "account": "EXAMPLE-TEST",
            "user": check_phase.IDENTITIES["a_service"][0],
            "user_type": "SERVICE",
            **check_phase.SCOPE,
        }

    def mock_cursor(self, *, role, agent):
        cursor = Mock()
        cursor.execute.return_value = cursor
        cursor.fetchone.return_value = (
            self.profile["account"],
            self.profile["user"],
            role,
            '{"roles":"","value":"NONE"}',
            self.profile["warehouse"],
            self.profile["database"],
            self.profile["schema"],
            agent,
            "10.44.101",
        )
        cursor.fetchall.return_value = [("A-001", "synthetic-a-one")]
        return cursor

    def test_same_cursor_checks_context_before_running_fixture_query(self):
        cursor = self.mock_cursor(role=self.profile["role"], agent=False)
        version, rows = check_phase.observe(cursor, self.profile, "FIXTURE QUERY")
        self.assertEqual(version, "10.44.101")
        self.assertEqual(rows, [("A-001", "synthetic-a-one")])
        self.assertEqual(
            cursor.execute.call_args_list,
            [
                call("USE SECONDARY ROLES NONE"),
                call(check_phase.CONTEXT_SQL),
                call("FIXTURE QUERY"),
            ],
        )

    def test_wrong_role_or_agent_flag_stops_before_query(self):
        for role, agent in [("WRONG_ROLE", False), (self.profile["role"], True)]:
            cursor = self.mock_cursor(role=role, agent=agent)
            with (
                self.subTest(role=role, agent=agent),
                self.assertRaises(check_phase.ContextError),
            ):
                check_phase.observe(cursor, self.profile, "FIXTURE QUERY")
            self.assertEqual(cursor.execute.call_count, 2)

    def test_entrypoint_proves_only_the_requested_phase_with_a_fake_connector(self):
        profile_text = "[profiles.a_service]\n" + "\n".join(
            f"{key} = {value!r}" for key, value in self.profile.items()
        )
        expected = [("A-001", "synthetic-a-one"), ("A-002", "synthetic-a-two")]
        for phase, rows, status, message in [
            ("baseline", expected, 0, "PASS a_service baseline"),
            ("regression", expected[:1], 0, "FAIL (expected missing A-002)"),
            ("regression", expected[1:], 1, "unexpected result"),
            ("restored", expected, 0, "PASS a_service restored"),
        ]:
            with self.subTest(phase=phase, rows=rows):
                cursor = self.mock_cursor(role=self.profile["role"], agent=False)
                cursor.fetchall.return_value = rows
                connector = ModuleType("snowflake.connector")
                snowflake = ModuleType("snowflake")
                snowflake.connector = connector
                connector.connect = MagicMock()
                connector.connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value = cursor
                env = {
                    "SNOWFLAKE_REFERENCE_PROFILE": "a_service",
                    "SNOWFLAKE_REFERENCE_PHASE": phase,
                    "SNOWFLAKE_REFERENCE_PROFILE_TOML": profile_text,
                    "GITHUB_RUN_ID": "10",
                    "GITHUB_RUN_ATTEMPT": "1",
                }
                output = io.StringIO()
                with (
                    patch.dict(os.environ, env, clear=True),
                    patch.dict(
                        sys.modules,
                        {"snowflake": snowflake, "snowflake.connector": connector},
                    ),
                    patch.object(
                        check_phase,
                        "github_id_token",
                        return_value="offline-test-token",
                    ),
                    patch.object(check_phase, "package_version", return_value="5.3.0"),
                    patch.object(check_phase.logging, "disable"),
                    redirect_stdout(output),
                    redirect_stderr(output),
                ):
                    self.assertEqual(check_phase.main(), status)
                self.assertIn(message, output.getvalue())
                canonical = json.dumps(
                    rows, ensure_ascii=True, separators=(",", ":")
                ).encode("utf-8")
                if status == 0:
                    self.assertIn(sha256(canonical).hexdigest(), output.getvalue())
                else:
                    self.assertNotIn("SHA256:", output.getvalue())
                self.assertEqual(
                    connector.connect.call_args.kwargs["authenticator"],
                    "WORKLOAD_IDENTITY",
                )
                params = connector.connect.call_args.kwargs["session_parameters"]
                self.assertEqual(
                    params["QUERY_TAG"], f"snowflake-reference:10:1:{phase}:a_service"
                )
                self.assertIs(params["USE_CACHED_RESULT"], False)


if __name__ == "__main__":
    unittest.main()
