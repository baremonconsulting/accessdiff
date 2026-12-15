import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from baremon_access_regression.session import (
    CONTEXT_SQL,
    ContextError,
    github_id_token,
    secondary_roles_disabled,
)
from examples.pilot import (
    MASKED_VALUE,
    REFERENCE_VALUE,
    TICKET_ID,
    TICKET_SQL,
    TicketMismatch,
    select_profile,
    verify_session,
)

PROFILE = {
    "account": "EXAMPLE_ORG-EXAMPLE_ACCOUNT",
    "user": "EXAMPLE_SERVICE",
    "user_type": "SERVICE",
    "role": "EXAMPLE_ROLE",
    "warehouse": "EXAMPLE_WH",
    "database": "EXAMPLE_DB",
    "schema": "EXAMPLE_SCHEMA",
}


def profile_document(profile, name="service"):
    body = "\n".join(f'{key} = "{value}"' for key, value in profile.items())
    return f"[profiles.{name}]\n{body}\n"


class PilotChecks(unittest.TestCase):
    def make_cursor(self, profile, agent, value, secondary='{"roles":"","value":""}'):
        cursor = Mock()
        context = (
            profile["account"],
            profile["user"],
            profile["role"],
            secondary,
            profile["warehouse"],
            profile["database"],
            profile["schema"],
            agent,
            "10.8.0",
        )
        cursor.execute.return_value.fetchone.return_value = context
        cursor.execute.return_value.fetchall.return_value = [(TICKET_ID, value)]
        return cursor

    def test_requires_exactly_the_protected_environment_profile(self):
        agent = dict(PROFILE, user_type="SERVICE_AGENT")
        self.assertEqual(
            select_profile(profile_document(agent, "service_agent"), "service_agent"),
            agent,
        )
        with self.assertRaises(ContextError):
            select_profile(profile_document(agent), "service")
        with self.assertRaises(ContextError):
            select_profile(
                profile_document(PROFILE) + profile_document(agent, "service_agent"),
                "service",
            )

    def test_oidc_requests_only_the_account_audience(self):
        supplied = {
            "ACTIONS_ID_TOKEN_REQUEST_URL": "https://vstoken.actions.githubusercontent.com/token?api-version=1&audience=stale",
            "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "test-token",
        }
        with (
            patch.dict("os.environ", supplied, clear=True),
            patch("baremon_access_regression.session.HTTPSConnection") as https,
        ):
            connection = https.return_value
            response = connection.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = b'{"value":"issued-test-token"}'
            self.assertEqual(github_id_token(PROFILE["account"]), "issued-test-token")

        https.assert_called_once_with(
            "vstoken.actions.githubusercontent.com", timeout=10
        )
        method, target = connection.request.call_args.args
        self.assertEqual(method, "GET")
        self.assertEqual(
            parse_qs(urlsplit(target).query),
            {
                "audience": [
                    "https://example-org-example-account.snowflakecomputing.com"
                ],
                "api-version": ["1"],
            },
        )
        self.assertEqual(
            connection.request.call_args.kwargs["headers"]["Authorization"],
            "Bearer test-token",
        )

    def test_oidc_rejects_an_unrelated_endpoint_before_sending_credentials(self):
        supplied = {
            "ACTIONS_ID_TOKEN_REQUEST_URL": "https://unrelated.example/token",
            "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "test-token",
        }
        with (
            patch.dict("os.environ", supplied, clear=True),
            patch("baremon_access_regression.session.HTTPSConnection") as https,
        ):
            with self.assertRaises(ContextError):
                github_id_token(PROFILE["account"])
        https.assert_not_called()

    def test_same_cursor_requires_exact_values_for_both_user_types(self):
        for agent, value in ((False, REFERENCE_VALUE), (True, MASKED_VALUE)):
            with self.subTest(agent=agent):
                profile = dict(
                    PROFILE, user_type="SERVICE_AGENT" if agent else "SERVICE"
                )
                cursor = self.make_cursor(profile, agent, value)
                self.assertEqual(verify_session(cursor, profile), "10.8.0")
                self.assertEqual(
                    [call.args for call in cursor.execute.call_args_list],
                    [
                        ("USE SECONDARY ROLES NONE",),
                        (CONTEXT_SQL,),
                        (
                            TICKET_SQL,
                            ("EXAMPLE_DB.EXAMPLE_SCHEMA.PILOT_TICKETS", TICKET_ID),
                        ),
                    ],
                )

    def test_context_mismatch_never_reaches_ticket_query(self):
        for agent, secondary in (
            (True, '{"roles":"","value":""}'),
            (False, '{"roles":"","value":"ALL"}'),
            (False, None),
        ):
            with self.subTest(agent=agent, secondary=secondary):
                cursor = self.make_cursor(PROFILE, agent, REFERENCE_VALUE, secondary)
                with self.assertRaises(ContextError):
                    verify_session(cursor, PROFILE)
                self.assertEqual(cursor.execute.call_count, 2)

    def test_disabled_secondary_roles_requires_observed_empty_values(self):
        self.assertTrue(secondary_roles_disabled('{"roles":"","value":"NONE"}'))
        self.assertFalse(secondary_roles_disabled('{"roles":"OTHER","value":"NONE"}'))
        self.assertFalse(secondary_roles_disabled('{"value":"NONE"}'))
        self.assertFalse(secondary_roles_disabled("null"))

    def test_unmasked_missing_and_duplicate_agent_rows_fail(self):
        profile = dict(PROFILE, user_type="SERVICE_AGENT")
        for rows in (
            [(TICKET_ID, REFERENCE_VALUE)],
            [],
            [(TICKET_ID, MASKED_VALUE)] * 2,
        ):
            with self.subTest(rows=rows):
                cursor = self.make_cursor(profile, True, MASKED_VALUE)
                cursor.execute.return_value.fetchall.return_value = rows
                with self.assertRaises(TicketMismatch):
                    verify_session(cursor, profile)
