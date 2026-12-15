"""Exercise the reference workflow with synthetic reports and limited connections."""

import io
import json
import os
import unittest
from base64 import urlsafe_b64encode
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import yaml

from baremon_access_regression.report import CaseResult
from examples.reference import check_phase, ci_run

ROOT = check_phase.FIXTURE.parents[1]
INVOCATION = ci_run.Invocation("snowflake-reference-1234", 2, "f" * 40, "baseline")
CASES = check_phase.load_suite(ci_run.SUITE)["tests"]


def profile_toml(section, values):
    fields = "\n".join(f"{key} = {json.dumps(value)}" for key, value in values.items())
    return f"[profiles.{section}]\n{fields}\n"


class TrustedWorkflowTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name)
        self.reports = self.directory / "profiles"
        self.report = self.directory / ci_run.REPORT_NAME
        self.writer = {"account": "EXAMPLE_ORG-EXAMPLE_ACCOUNT", **ci_run.WRITER_SCOPE}

    def write_shard(self, profile, result, invocation=INVOCATION, *, marker=True):
        directory = self.reports / f"reference-profile-{profile}-{invocation.attempt}"
        directory.mkdir(parents=True)
        report = invocation.report(directory / ci_run.REPORT_NAME, profile)
        if result is not None:
            report.results[CASES[profile]["id"], profile] = result
        self.assertTrue(report.write())
        if marker:
            code = 2 if result is None else ci_run.EXIT_CODES[result.status]
            (directory / ci_run.EXIT_NAME).write_text(f"{code}\n", encoding="utf-8")
        return report.path

    def fill_shards(self, invocation=INVOCATION, overrides=None):
        for profile in CASES:
            agent = profile == "a_agent"
            result = (overrides or {}).get(
                profile, CaseResult("PASS", agent_activated=agent)
            )
            self.write_shard(profile, result, invocation)

    def test_assembles_all_profiles_before_reporting_success(self):
        self.fill_shards()
        report, states = ci_run.assemble(INVOCATION, self.reports, self.report)
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["attempt"], 2)
        self.assertEqual(report["revisions"]["policy"], "team-visibility-v1")
        self.assertTrue(report["complete"])
        self.assertEqual(set(states.values()), {"RECEIVED"})
        self.assertEqual(sorted(report["required_profiles"]), sorted(CASES))
        self.assertTrue(all(case["query_id"] is None for case in report["results"]))
        self.assertEqual(report, json.loads(self.report.read_text()))

    def test_keeps_measured_failure_and_operational_error_distinct(self):
        scenarios = [
            ("regression", "FAIL", CaseResult("FAIL", "ROW_COUNT_MISMATCH", False)),
            ("operational_error", "ERROR", CaseResult("ERROR", "CONTEXT_ERROR")),
        ]
        for number, (phase, outcome, result) in enumerate(scenarios, start=3):
            with self.subTest(phase=phase):
                invocation = ci_run.Invocation(
                    INVOCATION.run_id, number, INVOCATION.revision, phase
                )
                destination = self.directory / f"{phase}.json"
                self.fill_shards(invocation, {"a_service": result})
                report, states = ci_run.assemble(invocation, self.reports, destination)
                self.assertEqual(report["status"], outcome)
                self.assertTrue(report["complete"])
                self.assertEqual(set(states.values()), {"RECEIVED"})
                text = ci_run.render_summary(invocation, report, states)
                self.assertIn(
                    f"| a_service | RECEIVED | a_service_tickets | {outcome} | {result.diagnostic} |",
                    text,
                )
                self.assertNotIn(self.writer["account"], text)
                self.assertIsNotNone(report["revisions"]["policy"])
                if phase == "regression":
                    self.assertEqual(report["revisions"]["policy"], "omit-a-002-v1")

    def test_no_current_report_marks_profile_missing_even_after_a_pass_on_an_earlier_attempt(
        self,
    ):
        self.fill_shards(
            ci_run.Invocation(INVOCATION.run_id, 1, INVOCATION.revision, "baseline")
        )
        self.write_shard("a_agent", CaseResult("PASS", agent_activated=True))
        self.write_shard("a_service", CaseResult("PASS", agent_activated=False))
        report, states = ci_run.assemble(INVOCATION, self.reports, self.report)
        self.assertEqual(states["b_service"], "MISSING_REPORT")
        self.assertEqual(report["status"], "INCOMPLETE")
        self.assertIn("NOT_RUN", {case["status"] for case in report["results"]})

    def test_all_missing_artifacts_still_save_a_report_with_the_complete_manifest(self):
        report, states = ci_run.assemble(INVOCATION, self.reports, self.report)
        self.assertEqual(set(states.values()), {"MISSING_REPORT"})
        self.assertEqual(report["status"], "INCOMPLETE")
        self.assertEqual(len(report["results"]), len(CASES))
        self.assertTrue(self.report.exists())

    def test_checkpoint_without_a_process_result_cannot_create_a_success(self):
        self.write_shard(
            "a_agent", CaseResult("PASS", agent_activated=True), marker=False
        )
        self.write_shard("a_service", CaseResult("PASS", agent_activated=False))
        self.write_shard("b_service", CaseResult("PASS", agent_activated=False))
        report, states = ci_run.assemble(INVOCATION, self.reports, self.report)
        self.assertEqual(states["a_agent"], "INTERRUPTED")
        self.assertEqual(report["run_error"], "INTERRUPTED")
        self.assertEqual(report["status"], "INCOMPLETE")
        self.assertTrue(all(case["status"] == "PASS" for case in report["results"]))

    def test_import_only_receives_verified_run_and_uses_the_bounded_writer(self):
        self.fill_shards(
            overrides={"a_service": CaseResult("FAIL", "ROW_COUNT_MISMATCH", False)}
        )
        report, _ = ci_run.assemble(INVOCATION, self.reports, self.report)
        self.assertEqual(report["status"], "FAIL")

        access = Mock()
        access.cursor.return_value = cursor = Mock()
        cursor.execute.return_value.fetchone.return_value = ("ACCEPTED",)
        snowflake = SimpleNamespace(
            connector=SimpleNamespace(connect=Mock(return_value=access))
        )
        modules = {"snowflake": snowflake, "snowflake.connector": snowflake.connector}
        with (
            patch.dict("sys.modules", modules),
            patch.dict(
                os.environ,
                {
                    "SNOWFLAKE_REFERENCE_PROFILE_TOML": profile_toml(
                        ci_run.WRITER_PROFILE, self.writer
                    )
                },
            ),
            patch.object(ci_run, "github_id_token", return_value="token") as oidc,
            patch.object(ci_run, "verify_context", return_value="10.44.101") as context,
            patch.object(ci_run, "version", return_value="5.3.0"),
            redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(ci_run.persist(INVOCATION, self.report), 1)
        binding = cursor.execute.call_args.args[1]
        self.assertEqual(
            cursor.execute.call_args.args[0],
            "CALL BAREMON_ACCESS_RESULTS.REPORTING.INGEST_RUN_REPORT_V1(?)",
        )
        self.assertEqual(json.loads(binding[0]), report)
        self.assertEqual(
            snowflake.connector.connect.call_args.kwargs["role"],
            ci_run.WRITER_SCOPE["role"],
        )
        oidc.assert_called_once_with(self.writer["account"])
        context.assert_called_once_with(cursor, self.writer)
        self.assertNotIn(self.writer["account"], output.getvalue())

        altered = dict(report, visibility="internal")
        self.report.write_text(json.dumps(altered), encoding="utf-8")
        with (
            patch.object(ci_run, "github_id_token") as oidc,
            self.assertRaises(ValueError),
        ):
            ci_run.persist(INVOCATION, self.report)
        oidc.assert_not_called()

    def test_rejects_wrong_attempt_wrong_exit_marker_and_internal_artifacts(self):
        profile = "a_agent"
        path = self.write_shard(profile, CaseResult("PASS", agent_activated=True))
        original = json.loads(path.read_text())
        for field, value in [
            ("attempt", 1),
            ("visibility", "internal"),
            ("tool", {"version": "0.1.0", "revision": "a" * 40}),
        ]:
            with self.subTest(field=field):
                path.write_text(
                    json.dumps({**original, field: value}), encoding="utf-8"
                )
                with self.assertRaises(ValueError):
                    ci_run.read_report(INVOCATION.report(path, profile))
        path.write_text(json.dumps(original), encoding="utf-8")
        path.with_name(ci_run.EXIT_NAME).write_text("1\n", encoding="utf-8")
        report, states = ci_run.assemble(INVOCATION, self.reports, self.report)
        self.assertEqual(states[profile], "CONFIGURATION_ERROR")
        self.assertEqual(report["status"], "INCOMPLETE")

    def test_operational_error_exercises_context_verification_for_the_actual_login(
        self,
    ):
        invocation = ci_run.Invocation(
            INVOCATION.run_id, 1, INVOCATION.revision, "operational_error"
        )
        reader = {
            "account": self.writer["account"],
            "user": check_phase.IDENTITIES["a_service"][0],
            "user_type": "SERVICE",
            **check_phase.SCOPE,
        }
        connection = Mock()
        service_cursor = connection.cursor.return_value
        service_cursor.execute.return_value.fetchone.return_value = (
            reader["account"],
            reader["user"],
            reader["role"],
            '{"roles":"","value":""}',
            reader["warehouse"],
            reader["database"],
            reader["schema"],
            False,
            "10.44.101",
        )
        with (
            patch.dict(
                os.environ,
                {"SNOWFLAKE_REFERENCE_PROFILE_TOML": profile_toml("a_service", reader)},
            ),
            patch(
                "baremon_access_regression.runner.connect_profile",
                return_value=connection,
            ) as login,
            redirect_stderr(io.StringIO()),
            redirect_stdout(io.StringIO()),
        ):
            code = ci_run.collect(invocation, "a_service", self.directory)
        self.assertEqual(code, 2)
        _, connected, _, _ = login.call_args.args
        self.assertEqual(connected["user"], reader["user"])
        self.assertEqual((self.directory / ci_run.EXIT_NAME).read_text(), "2\n")
        report = ci_run.read_report(invocation.report(self.report, "a_service"))
        case = report.results[CASES["a_service"]["id"], "a_service"]
        self.assertEqual((case.status, case.diagnostic), ("ERROR", "CONTEXT_ERROR"))
        self.assertEqual(service_cursor.execute.call_count, 2)

    def test_writer_failure_reports_a_fixed_phase_and_codes_without_raw_provider_text(
        self,
    ):
        class LoginError(RuntimeError):
            errno = 390401
            sqlstate = "08001"

        self.fill_shards()
        ci_run.assemble(INVOCATION, self.reports, self.report)
        env = {
            "GITHUB_RUN_ID": "1234",
            "GITHUB_RUN_ATTEMPT": "2",
            "GITHUB_SHA": INVOCATION.revision,
            "SNOWFLAKE_REFERENCE_PHASE": "baseline",
            "SNOWFLAKE_REFERENCE_PROFILE_TOML": profile_toml(
                ci_run.WRITER_PROFILE, self.writer
            ),
        }
        args = [
            "persist",
            str(self.report),
            "--sha256",
            ci_run.report_digest(self.report),
        ]
        failure = LoginError("RAW PROVIDER DETAIL EXAMPLE_ACCOUNT")
        cursor = Mock()
        connection = Mock()
        connection.cursor.return_value = cursor
        connect = Mock(side_effect=failure)
        snowflake = SimpleNamespace(connector=SimpleNamespace(connect=connect))
        with (
            patch.dict(
                "sys.modules",
                {"snowflake": snowflake, "snowflake.connector": snowflake.connector},
            ),
            patch.dict(os.environ, env),
            patch.object(ci_run, "github_id_token", return_value="token"),
            redirect_stderr(io.StringIO()) as output,
        ):
            self.assertEqual(ci_run.main(args), 2)
        self.assertEqual(
            output.getvalue(), "ERROR persist — Snowflake WIF login (390401/08001)\n"
        )

        connect.side_effect = None
        connect.return_value = connection
        with (
            patch.dict(
                "sys.modules",
                {"snowflake": snowflake, "snowflake.connector": snowflake.connector},
            ),
            patch.dict(os.environ, env),
            patch.object(ci_run, "github_id_token", return_value="token"),
            patch.object(
                ci_run, "verify_context", side_effect=ValueError("RAW CONTEXT DETAIL")
            ),
            redirect_stderr(io.StringIO()) as output,
        ):
            self.assertEqual(ci_run.main(args), 2)
        self.assertEqual(
            output.getvalue(), "ERROR persist — Snowflake writer context\n"
        )
        cursor.execute.assert_not_called()

    def test_writer_identity_lookup_failure_reports_only_oidc_claim_matches(self):
        class NoMatchingIdentity(RuntimeError):
            errno = 394729
            sqlstate = "08001"

        self.fill_shards()
        ci_run.assemble(INVOCATION, self.reports, self.report)
        env = {
            "GITHUB_REPOSITORY": "example/project",
            "GITHUB_REPOSITORY_OWNER_ID": "123456",
            "GITHUB_REPOSITORY_ID": "789012",
            "GITHUB_RUN_ID": "1234",
            "GITHUB_RUN_ATTEMPT": "2",
            "GITHUB_SHA": INVOCATION.revision,
            "SNOWFLAKE_REFERENCE_PHASE": "baseline",
            "SNOWFLAKE_REFERENCE_PROFILE_TOML": profile_toml(
                ci_run.WRITER_PROFILE, self.writer
            ),
        }
        args = [
            "persist",
            str(self.report),
            "--sha256",
            ci_run.report_digest(self.report),
        ]
        expected = {
            "iss": "https://token.actions.githubusercontent.com",
            "sub": "repo:example@123456/project@789012:environment:snowflake-reference-results-writer",
            "aud": "https://example-org-example-account.snowflakecomputing.com",
        }
        samples = [
            (expected, "iss=yes, sub=yes, aud=yes"),
            (
                {**expected, "sub": "UNEXPECTED_ENVIRONMENT\nsecret"},
                "iss=yes, sub=no, aud=yes",
            ),
            (
                {**expected, "iss": "UNEXPECTED_ISSUER", "aud": "UNEXPECTED_ACCOUNT"},
                "iss=no, sub=yes, aud=no",
            ),
            ({**expected, "aud": [expected["aud"]]}, "iss=yes, sub=yes, aud=yes"),
            (None, None),
        ]
        connect = Mock(side_effect=NoMatchingIdentity("PRIVATE PROVIDER DETAIL"))
        snowflake = SimpleNamespace(connector=SimpleNamespace(connect=connect))
        modules = {"snowflake": snowflake, "snowflake.connector": snowflake.connector}
        for claims, matches in samples:
            with self.subTest(matches=matches):
                token = "malformed-private-token"
                if claims is not None:
                    payload = (
                        urlsafe_b64encode(json.dumps(claims).encode())
                        .decode()
                        .rstrip("=")
                    )
                    token = f"header.{payload}.signature"
                with (
                    patch.dict("sys.modules", modules),
                    patch.dict(os.environ, env),
                    patch.object(ci_run, "github_id_token", return_value=token),
                    redirect_stdout(io.StringIO()) as stdout,
                    redirect_stderr(io.StringIO()) as stderr,
                ):
                    self.assertEqual(ci_run.main(args), 2)
                self.assertEqual(connect.call_args.kwargs["token"], token)
                self.assertEqual(stdout.getvalue(), "")
                diagnostic = (
                    f"match — {matches}" if matches is not None else "unavailable"
                )
                self.assertEqual(
                    stderr.getvalue(),
                    "ERROR persist — Snowflake WIF login (394729/08001)\n"
                    f"Writer OIDC claims {diagnostic}\n",
                )

    def test_persist_checks_archived_payload_before_opening_a_connection(self):
        env = {
            "GITHUB_RUN_ID": "1234",
            "GITHUB_RUN_ATTEMPT": "2",
            "GITHUB_SHA": INVOCATION.revision,
            "SNOWFLAKE_REFERENCE_PHASE": "baseline",
            "SNOWFLAKE_REFERENCE_PROFILE_TOML": profile_toml(
                ci_run.WRITER_PROFILE, self.writer
            ),
        }
        self.reports.mkdir()
        output = self.directory / "outputs"
        summary = self.directory / "summary"
        self.fill_shards()
        with (
            patch.dict(
                os.environ,
                {
                    **env,
                    "GITHUB_OUTPUT": str(output),
                    "GITHUB_STEP_SUMMARY": str(summary),
                },
            ),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(
                ci_run.main(["assemble", str(self.reports), str(self.report)]), 0
            )
        digest = output.read_text().strip().removeprefix("report_sha256=")
        self.assertIn("— PASS", summary.read_text())
        self.assertEqual(digest, ci_run.report_digest(self.report))

        connection = Mock()
        cursor = connection.cursor.return_value
        cursor.execute.return_value.fetchone.return_value = ("ACCEPTED",)
        connect = Mock(return_value=connection)
        snowflake = SimpleNamespace(connector=SimpleNamespace(connect=connect))
        original = self.report.read_bytes()
        with (
            patch.dict(os.environ, env),
            patch.dict(
                "sys.modules",
                {"snowflake": snowflake, "snowflake.connector": snowflake.connector},
            ),
            patch.object(ci_run, "github_id_token", return_value="token") as oidc,
            patch.object(ci_run, "verify_context", return_value="10.44.101"),
            patch.object(ci_run, "version", return_value="5.3.0"),
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
        ):
            args = ["persist", str(self.report), "--sha256", digest]
            self.report.write_text(json.dumps(json.loads(original)), encoding="utf-8")
            self.assertEqual(ci_run.main(args), 2)
            oidc.assert_not_called()
            connect.assert_not_called()
            self.report.write_bytes(original)
            self.assertEqual(ci_run.main(args), 0)
            connect.assert_called_once()
            self.assertEqual(
                json.loads(cursor.execute.call_args.args[1][0]), json.loads(original)
            )

    def test_writer_oidc_subject_uses_immutable_repository_ids(self):
        workflow = ROOT / ".github/workflows/snowflake-reference-checks.yml"
        jobs = yaml.load(workflow.read_text(), Loader=yaml.BaseLoader)["jobs"]
        environment = jobs["persist"]["environment"]
        setup = (ROOT / "examples/results/ci-writer.sql").read_text()
        self.assertEqual(ci_run.WRITER_ENVIRONMENT, environment)
        self.assertIn(f":environment:{environment}", setup)
        self.assertIn("DEFAULT_SECONDARY_ROLES = ()", setup)
        self.assertIn("OIDC_AUDIENCE_LIST", setup)

    def test_writer_runs_after_assembly_even_if_a_profile_fails(self):
        workflow = ROOT / ".github/workflows/snowflake-reference-checks.yml"
        jobs = yaml.load(workflow.read_text(), Loader=yaml.BaseLoader)["jobs"]
        self.assertEqual(
            jobs["persist"]["if"],
            "${{ !cancelled() && needs.assemble.result == 'success' }}",
        )

    def test_public_and_live_jobs_have_disjoint_access(self):
        workflows = ROOT / ".github/workflows"
        public = yaml.load(
            (workflows / "public-checks.yml").read_text(), Loader=yaml.BaseLoader
        )
        live = yaml.load(
            (workflows / "snowflake-reference-checks.yml").read_text(),
            Loader=yaml.BaseLoader,
        )
        self.assertIn("pull_request", public["on"])
        self.assertEqual(public["permissions"], {"contents": "read"})
        for job in public["jobs"].values():
            self.assertNotIn("environment", job)
            self.assertNotIn("id-token", job.get("permissions", {}))
        self.assertEqual(set(live["on"]), {"workflow_dispatch"})
        self.assertEqual(live["permissions"], {})
        self.assertEqual(live["jobs"]["assemble"]["permissions"], {"contents": "read"})
        self.assertEqual(live["jobs"]["profiles"]["needs"], "verify")
        self.assertEqual(
            live["jobs"]["persist"]["environment"], "snowflake-reference-results-writer"
        )
        self.assertEqual(live["jobs"]["persist"]["needs"], "assemble")


if __name__ == "__main__":
    unittest.main()
