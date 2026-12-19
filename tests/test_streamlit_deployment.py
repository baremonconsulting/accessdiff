"""Verify Streamlit deployment, in-place update and read-only checks."""

import hashlib
import io
import json
import os
import runpy
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import yaml

from baremon_access_regression import session

ROOT = Path(__file__).resolve().parents[1]
REVISION = "a" * 40
CLI_LOCK = ROOT / "tests/requirements-snowflake-cli.txt"
LOCKED_CLI_VERSION = next(
    line.split()[0].removeprefix("snowflake-cli==")
    for line in CLI_LOCK.read_text(encoding="utf-8").splitlines()
    if line.startswith("snowflake-cli==")
)
PROFILE = {
    "account": "EXAMPLE_ORG-EXAMPLE_ACCOUNT",
    "user": "EXAMPLE_CI_DEPLOYER",
    "role": "EXAMPLE_VIEWER_OWNER",
    "database": "EXAMPLE_RESULTS",
    "schema": "REPORTING",
    "warehouse": "EXAMPLE_VIEWER_WH",
}
APP = "EXAMPLE_RESULTS.REPORTING.BAREMON_ACCESS_VIEWER"
APP_URL = (
    "https://app.snowflake.com/example_org/example_account/"
    "#/streamlit-apps/EXAMPLE_RESULTS.REPORTING.BAREMON_ACCESS_VIEWER"
)


class FirstDeploymentTest(unittest.TestCase):
    def run_workflow(
        self,
        operation,
        *,
        occupied=False,
        wrong_role=False,
        revision=REVISION,
        wrong_owner=False,
        change_grants=False,
        cli_version=LOCKED_CLI_VERSION,
        wrong_profile=False,
    ):
        helper = runpy.run_path(
            str(ROOT / ".github/scripts/deploy_streamlit_viewer.py")
        )
        start = helper["main"]
        private_profile = json.dumps(PROFILE, sort_keys=True, separators=(",", ":"))
        start.__globals__["PROFILE_DIGEST"] = hashlib.sha256(
            private_profile.encode()
        ).hexdigest()

        calls = []

        def fake_command(args, source, environment=None):
            if args[:2] == ["git", "rev-parse"]:
                return REVISION
            if args[:2] == ["git", "status"]:
                return ""
            if args[1:] == ["--version"]:
                return f"Snowflake CLI version: {cli_version}"
            calls.append(args[1:])
            self.assertEqual(environment["SNOWFLAKE_TOKEN"], "fixture-oidc-token")
            self.assertNotIn("ACTIONS_ID_TOKEN_REQUEST_TOKEN", environment)
            self.assertNotIn("SNOWFLAKE_STREAMLIT_DEPLOY_PROFILE", environment)
            # The historical environment alias is also excluded from the child.
            self.assertNotIn("ACD10_SNOWFLAKE_DEPLOY_PROFILE", environment)
            self.assertIn("NONE", args)
            command = args[3]
            if args[1:3] == ["streamlit", "deploy"]:
                self.assertEqual("--replace" in args, operation == "update")
                self.assertNotIn("--prune", args)
                return json.dumps({"message": helper["DEPLOY_MESSAGE"] + APP_URL})
            if args[1:3] == ["streamlit", "get-url"]:
                self.assertEqual(command, APP)
                return json.dumps({"message": APP_URL})
            if args[1:3] == ["streamlit", "execute"]:
                self.assertEqual(command, APP)
                return json.dumps({"message": f"Streamlit {APP} executed."})
            if command.startswith("SELECT UPPER"):
                context = {
                    f"{key.upper()}_NAME": value for key, value in PROFILE.items()
                }
                context["SECONDARY_ROLES"] = '{"roles":"","value":"NONE"}'
                if wrong_role:
                    context["ROLE_NAME"] = "FOREIGN_ROLE"
                return json.dumps([context])
            if command.startswith("SHOW VIEWS"):
                return json.dumps([{"name": "RESULTS_V2", "is_secure": True}])
            if command.startswith("SELECT RUN_ID"):
                return json.dumps(
                    [
                        {
                            "RUN_ID": f"snowflake-regression-{helper['RESULTS_ARCHIVE']}-{suffix}",
                            "SCHEMA_VERSION": 2,
                            "RUN_STATUS": status,
                            "RESULT_COUNT": 3,
                            "PROFILE_COUNT": 3,
                        }
                        for suffix, status in helper["ARCHIVE_STATUS"].items()
                    ]
                )
            if command.startswith("SHOW STREAMLITS"):
                return json.dumps(
                    [{"name": "BAREMON_ACCESS_VIEWER"}] if occupied else []
                )
            if command == f"DESCRIBE STREAMLIT {APP}":
                return json.dumps(
                    [
                        {
                            "runtime_name": "SYSTEM$WAREHOUSE_RUNTIME",
                            "main_file": "snowflake_app.py",
                            "query_warehouse": PROFILE["warehouse"],
                            "live_version_location_uri": f"snow://streamlit/{APP}/versions/live/",
                        }
                    ]
                )
            if command == f"SHOW GRANTS ON STREAMLIT {APP}":
                grants = [
                    {
                        "privilege": "OWNERSHIP",
                        "granted_to": "ROLE",
                        "grantee_name": "OTHER_OWNER"
                        if wrong_owner
                        else PROFILE["role"],
                        "grant_option": True,
                    },
                    {
                        "privilege": "USAGE",
                        "granted_to": "ROLE",
                        "grantee_name": "EXAMPLE_VIEWER_READER",
                        "grant_option": False,
                    },
                ]
                if change_grants and any(
                    call[:2] == ["streamlit", "deploy"] for call in calls
                ):
                    grants.pop()
                return json.dumps(grants)
            raise AssertionError(f"Unexpected command: {args!r}")

        start.__globals__["command"] = fake_command
        environment = {
            "GITHUB_EVENT_NAME": "workflow_dispatch",
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_REPOSITORY_ID": "1490453653",
            "GITHUB_REPOSITORY_OWNER_ID": "263133107",
            "GITHUB_SHA": REVISION,
            "SNOWFLAKE_STREAMLIT_DEPLOY_PROFILE": (
                json.dumps(dict(PROFILE, user="OTHER_FIXTURE"))
                if wrong_profile
                else private_profile
            ),
            "ACD10_SNOWFLAKE_DEPLOY_PROFILE": private_profile,  # Historical alias
            "STREAMLIT_DEPLOY_OPERATION": operation,
            "STREAMLIT_DEPLOY_REVISION": revision,
            "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "fixture-request-token",
        }
        output = io.StringIO()
        with (
            patch.dict(os.environ, environment, clear=True),
            patch.object(sys, "path", sys.path.copy()),
            patch.object(session, "github_id_token", return_value="fixture-oidc-token"),
            redirect_stdout(output),
        ):
            rejected_existing_target = operation in ("update", "smoke") and (
                revision != REVISION or wrong_owner
            )
            if (
                occupied
                or wrong_role
                or rejected_existing_target
                or change_grants
                or cli_version != LOCKED_CLI_VERSION
                or wrong_profile
            ):
                with self.assertRaisesRegex(
                    SystemExit, "Streamlit viewer deployment check failed"
                ):
                    start(ROOT)
            else:
                start(ROOT)
        self.assertNotIn("fixture-oidc-token", output.getvalue())
        self.assertNotIn(APP_URL, output.getvalue())
        return calls, output.getvalue()

    def test_verify_collects_live_evidence_without_deploying(self):
        calls, output = self.run_workflow("verify")
        self.assertFalse(any(args[:2] == ["streamlit", "deploy"] for args in calls))
        receipt = json.loads(output)
        self.assertEqual(receipt["operation"], "verify")
        self.assertEqual(receipt["snowflake_cli"], LOCKED_CLI_VERSION)
        self.assertEqual(receipt["runtime"], "SYSTEM$WAREHOUSE_RUNTIME")
        self.assertEqual(
            receipt["app_url_sha256"], hashlib.sha256(APP_URL.encode()).hexdigest()
        )

    def test_cli_version_mismatch_stops_before_live_operations(self):
        calls, output = self.run_workflow("verify", cli_version="0.0.0")
        self.assertEqual(calls, [])
        self.assertEqual(output, "")

    def test_profile_binding_rejects_mismatched_profile_before_live_operations(self):
        calls, output = self.run_workflow("verify", wrong_profile=True)
        self.assertEqual(calls, [])
        self.assertEqual(output, "")

    def test_first_deployment_uses_the_reviewed_entity(self):
        calls, output = self.run_workflow("deploy")
        (deploy,) = [args for args in calls if args[:2] == ["streamlit", "deploy"]]
        self.assertEqual(deploy[2], "regression_viewer")
        self.assertEqual(json.loads(output)["operation"], "deploy")

    def test_occupied_target_and_incorrect_role_stop_before_deployment(self):
        for conditions in ({"occupied": True}, {"wrong_role": True}):
            with self.subTest(**conditions):
                calls, output = self.run_workflow("deploy", **conditions)
                self.assertFalse(
                    any(args[:2] == ["streamlit", "deploy"] for args in calls)
                )
                self.assertEqual(output, "")

    def test_update_checks_the_existing_object_and_grants_around_upload(self):
        calls, output = self.run_workflow("update")
        self.assertEqual(
            [call[:2] for call in calls if call[0] == "streamlit"],
            [["streamlit", "get-url"], ["streamlit", "deploy"]],
        )
        self.assertEqual(
            sum(call[2] == f"SHOW GRANTS ON STREAMLIT {APP}" for call in calls), 2
        )
        receipt = json.loads(output)
        self.assertEqual(receipt["source_revision"], REVISION)
        self.assertEqual(receipt["operation"], "update")

    def test_update_rejects_an_unapproved_revision_or_unexpected_owner(self):
        for conditions in (
            {"revision": ""},
            {"revision": "b" * 40},
            {"wrong_owner": True},
        ):
            with self.subTest(**conditions):
                calls, output = self.run_workflow("update", **conditions)
                self.assertFalse(
                    any(call[:2] == ["streamlit", "deploy"] for call in calls)
                )
                self.assertEqual(output, "")

    def test_update_does_not_confirm_success_after_a_grant_change(self):
        calls, output = self.run_workflow("update", change_grants=True)
        self.assertTrue(any(call[:2] == ["streamlit", "deploy"] for call in calls))
        self.assertEqual(output, "")

    def test_smoke_executes_the_existing_app_after_live_readback(self):
        calls, output = self.run_workflow("smoke")
        self.assertEqual(calls[-1][:3], ["streamlit", "execute", APP])
        self.assertIn(
            f"SHOW GRANTS ON STREAMLIT {APP}", [call[2] for call in calls[:-1]]
        )
        self.assertFalse(any(call[:2] == ["streamlit", "deploy"] for call in calls))
        self.assertTrue(json.loads(output)["headless_startup"])

    def test_smoke_checks_the_approved_revision_and_owner_before_execution(self):
        for conditions in ({"revision": ""}, {"wrong_owner": True}):
            with self.subTest(**conditions):
                calls, output = self.run_workflow("smoke", **conditions)
                self.assertFalse(
                    any(call[:2] == ["streamlit", "execute"] for call in calls)
                )
                self.assertEqual(output, "")

    def test_workflow_retains_historical_deployment_serialization(self):
        workflow = yaml.safe_load(
            (ROOT / ".github/workflows/streamlit-viewer-deployment.yml").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(
            workflow["concurrency"],
            {"group": "acd10-streamlit-live-deployment", "cancel-in-progress": False},
        )

    def test_manifest_uses_the_warehouse_default_python(self):
        manifest = (ROOT / "examples/streamlit/environment.yml").read_text()
        self.assertNotRegex(manifest, r"(?m)^\s*-\s*python(?:\s|=|$)")
        self.assertIn("streamlit=1.52.2", manifest)
        self.assertIn("snowflake-snowpark-python", manifest)


if __name__ == "__main__":
    unittest.main()
