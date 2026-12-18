"""Exercise the lab proof and cleanup gates without a Snowflake account."""

import json
import re
import sqlite3
import subprocess
import sys
import tempfile
import tomllib
import unittest
from contextlib import closing, contextmanager, nullcontext
from itertools import count
from pathlib import Path
from unittest.mock import Mock, patch

import yaml
from jsonschema import Draft202012Validator, FormatChecker

from baremon_access_regression.session import CONTEXT_SQL
from baremon_access_regression.suite import load_suite

from examples.lab import database, run
from examples.lab.__main__ import main as lab_main
from examples.lab.config import (
    ENVIRONMENTS,
    Config,
    LabError,
    READER_TYPES,
    bootstrap_sql,
)
from examples.results import report_v2
from local_result_store import SQL, LocalSession, install_local_store, load_handler
from test_report_storage import ROOT

CONFIG_FILE = Path(__file__).resolve().parents[1] / "examples/lab/config.example.toml"
CONFIG_TEXT = CONFIG_FILE.read_text(encoding="utf-8")
RUNTIME = {"snowflake": "10.44.101", "connector": "5.3.0", "python": "3.12.3"}
FOREIGN = "f" * 64


def sqlite_rows(config, phase, profile):
    row_policy, mask = database.policy_bodies(config, database.POLICIES[phase])
    prefix = config.scope("fixture") + "."
    seed = database.render_reference(
        config, (database.REFERENCE_SQL / "data-v1.sql").read_text()
    )
    inserts = re.findall(r"INSERT INTO .*?;", seed, flags=re.DOTALL)
    if len(inserts) != 2:
        raise AssertionError("Expected the two fixture inserts")
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.create_function("CURRENT_USER", 0, lambda: config.users[profile])
        connection.create_function(
            "SYS_CONTEXT", 2, lambda *_: int(profile == "a_agent")
        )
        connection.executescript(
            "CREATE TABLE TEAM_MEMBERS (LOGIN_NAME, TEAM_ID); "
            "CREATE TABLE TICKETS (TICKET_ID, TEAM_ID, CONTACT_VALUE); "
            + "\n".join(inserts).replace(prefix, "")
        )
        query = (
            f"SELECT TICKET_ID, {mask.replace('::BOOLEAN', '')} "
            "FROM (SELECT TICKET_ID, TEAM_ID AS TICKET_TEAM, "
            "TICKET_ID AS POLICY_TICKET_ID, CONTACT_VALUE AS VAL FROM TICKETS) "
            f"WHERE {row_policy.replace(prefix, '')} ORDER BY TICKET_ID"
        )
        return connection.execute(query).fetchall()


class LabConfigTests(unittest.TestCase):
    def test_scoped_bootstrap_is_parameterized_and_stops_before_ddl_on_collisions(self):
        config = Config.load(CONFIG_TEXT.replace("EXAMPLE_ACCOUNT", "OTHER_ACCOUNT"))
        script = bootstrap_sql(config)
        self.assertIn("EXAMPLE_ORG-OTHER_ACCOUNT", script)
        self.assertIn(
            "https://example-org-other-account.snowflakecomputing.com", script
        )
        self.assertEqual(
            len({config.subject(identity) for identity in config.users}), 6
        )
        for identity in config.users:
            self.assertIn(config.subject(identity), script)
        self.assertIn(
            f"CREATE USER {config.users['a_agent']} TYPE = SERVICE_AGENT", script
        )
        self.assertLess(
            script.rindex("RAISE name_collision"), script.index("CREATE ROLE")
        )
        self.assertNotRegex(
            script,
            r"GRANT .* ON ACCOUNT|(?:DROP|REPLACE) (?:DATABASE|SCHEMA|ROLE|USER)",
        )
        self.assertIn(
            f"GRANT SELECT ON TABLE {config.scope('fixture')}.FOREIGN_CONTROL TO ROLE {config.roles['owner']}",
            script,
        )

    def test_github_job_environments_match_bootstrapped_oidc_subjects(self):
        config = Config.load(CONFIG_TEXT)
        workflows = ROOT / ".github/workflows"
        lifecycle = yaml.load(
            (workflows / "lab-lifecycle.yml").read_text(),
            Loader=yaml.BaseLoader,
        )["jobs"]
        phase = yaml.load(
            (workflows / "lab-phase.yml").read_text(),
            Loader=yaml.BaseLoader,
        )["jobs"]
        self.assertEqual(
            {job["environment"] for job in lifecycle.values() if "environment" in job},
            {ENVIRONMENTS["owner"], ENVIRONMENTS["results_viewer"]},
        )
        self.assertEqual(phase["policy"]["environment"], ENVIRONMENTS["owner"])
        self.assertEqual(
            phase["persist"]["environment"], ENVIRONMENTS["results_writer"]
        )
        self.assertEqual(phase["profiles"]["environment"], "${{ matrix.environment }}")
        self.assertEqual(
            {
                entry["profile"]: entry["environment"]
                for entry in phase["profiles"]["strategy"]["matrix"]["include"]
            },
            {identity: ENVIRONMENTS[identity] for identity in READER_TYPES},
        )
        for identity, environment in ENVIRONMENTS.items():
            self.assertEqual(
                config.subject(identity),
                f"repo:example@123456/baremon-access-regression@789012:environment:{environment}",
            )

    def test_external_or_ambiguous_names_are_rejected(self):
        for changed in (
            CONFIG_TEXT.replace('fixture = "REFERENCE"', 'fixture = "REPORTING"'),
            CONFIG_TEXT.replace('fixture = "REFERENCE"', 'fixture = "PUBLIC"'),
            CONFIG_TEXT.replace('BAREMON_ACCESS_LAB_EXAMPLE_OWNER"', 'ACCOUNTADMIN"'),
            CONFIG_TEXT.replace(
                'BAREMON_ACCESS_LAB_EXAMPLE_CI_WRITER"',
                'BAREMON_ACCESS_LAB_EXAMPLE_CI_OWNER"',
            ),
            CONFIG_TEXT.replace('"123456"', '"123\n456"'),
        ):
            with self.subTest(changed=changed), self.assertRaises(LabError):
                Config.load(changed)

    def test_dispatch_requires_approved_source_workflow_attempt_and_configuration(self):
        config = Config.load(CONFIG_TEXT)
        env = {
            "GITHUB_EVENT_NAME": "workflow_dispatch",
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_RUN_ID": "123",
            "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_SHA": "a" * 40,
            "GITHUB_WORKFLOW_REF": f"{config.repository}/{run.WORKFLOW}@refs/heads/main",
            "GITHUB_REPOSITORY": config.repository,
            "GITHUB_REPOSITORY_ID": config.repository_id,
            "GITHUB_REPOSITORY_OWNER_ID": config.owner_id,
            "LAB_EXPECTED_REVISION": "a" * 40,
            "LAB_CONFIG_SHA256": config.fingerprint,
            "SNOWFLAKE_REGRESSION_LAB_CONFIG": CONFIG_TEXT,
        }
        with patch.dict("os.environ", env, clear=True):
            self.assertEqual(run.Run.from_env().load_config(), config)
        for key, wrong in (
            ("GITHUB_RUN_ATTEMPT", "2"),
            ("GITHUB_REF", "refs/heads/feature"),
            ("GITHUB_WORKFLOW_REF", "reusable.yml"),
            ("LAB_EXPECTED_REVISION", "b" * 40),
        ):
            with (
                patch.dict("os.environ", {**env, key: wrong}, clear=True),
                self.assertRaises(LabError),
            ):
                run.Run.from_env()
        for key, wrong in (
            ("GITHUB_REPOSITORY_ID", "333"),
            ("LAB_CONFIG_SHA256", "0" * 64),
        ):
            with (
                patch.dict("os.environ", {**env, key: wrong}, clear=True),
                self.assertRaises(LabError),
            ):
                run.Run.from_env().load_config()


class LabLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.config = Config.load(CONFIG_TEXT)
        self.invocation = run.Run("123", "a" * 40, self.config.fingerprint)

    def test_seed_and_two_candidates_make_only_the_planned_changes(self):
        for case in load_suite(run.SUITE).cases:
            with self.subTest(profile=case.profile):
                baseline = sqlite_rows(self.config, "baseline", case.profile)
                row_loss = sqlite_rows(self.config, "row-loss", case.profile)
                mask_loss = sqlite_rows(self.config, "mask-loss", case.profile)
                self.assertEqual(baseline, run.expected_rows(case, "baseline"))
                if case.profile in ("a_service", "a_agent"):
                    self.assertEqual(
                        [row for row in baseline if row not in row_loss], [baseline[1]]
                    )
                    self.assertEqual(baseline[1][0], "A-002")
                else:
                    self.assertEqual(baseline, row_loss)
                if case.profile == "a_agent":
                    self.assertEqual(
                        mask_loss,
                        [("A-001", "***MASKED***"), ("A-002", "synthetic-a-two")],
                    )
                else:
                    self.assertEqual(mask_loss, baseline)
                for restore in ("row-restored", "restored"):
                    self.assertEqual(
                        sqlite_rows(self.config, restore, case.profile), baseline
                    )

    def fake_reader(self, profile, rows):
        definition = self.config.profile(profile)
        context = (
            *(definition[name] for name in ("account", "user", "role")),
            '{"roles":"","value":"NONE"}',
            *(definition[name] for name in ("warehouse", "database", "schema")),
            profile == "a_agent",
            RUNTIME["snowflake"],
        )
        cursor = Mock()
        cursor.description = [("TICKET_ID",), ("CONTACT_VALUE",)]
        cursor.execute.return_value = cursor
        cursor.fetchone.return_value = context
        cursor.fetchmany.side_effect = lambda size: rows[:size]
        connection = Mock()
        connection.cursor.return_value = cursor
        return connection, cursor

    def phase_evidence(self, phase_name, root, wrong_rows=False):
        phase = run.Phase(self.invocation, phase_name)
        policy = root / f"{phase_name}.json"
        run.write_json(
            policy,
            phase.receipt(
                "policy",
                foreign_control=FOREIGN,
                runtime=RUNTIME,
                policy_body_sha256=run.policy_hashes(phase, self.config),
                inputs_sha256=run.fixture_inputs(),
            ),
        )
        for profile in READER_TYPES:
            destination = root / f"{phase.prefix}-profile-{profile}-1"
            destination.mkdir()
            rows = sqlite_rows(self.config, phase_name, profile)
            wrong = wrong_rows and profile == "a_service"
            if wrong:
                rows = [
                    ("A-002", "synthetic-a-two")
                ]  # Same mismatch code, wrong missing ticket.
            connection, cursor = self.fake_reader(profile, rows)
            with (
                patch(
                    "baremon_access_regression.runner.connect_profile",
                    return_value=connection,
                ),
                patch(
                    "baremon_access_regression.runner.runtime_versions",
                    return_value=RUNTIME,
                ),
                patch.object(run, "metadata", return_value=RUNTIME),
            ):
                if wrong:
                    with self.assertRaisesRegex(
                        LabError, "exact planned synthetic rows"
                    ):
                        run.collect(phase, self.config, profile, policy, destination)
                else:
                    run.collect(phase, self.config, profile, policy, destination)
            issued = [call.args[0] for call in cursor.execute.call_args_list]
            self.assertEqual(issued[:2], ["USE SECONDARY ROLES NONE", CONTEXT_SQL])
            self.assertIn(self.config.scope("fixture") + ".TICKETS", issued[2])
            self.assertEqual(len(issued), 3)
        directory = root / f"lab-report-{phase_name}-1"
        directory.mkdir()
        run.assemble(phase, policy, root, directory)
        return phase, directory

    def test_five_phases_flow_through_the_real_report_ingest_and_view(self):
        validator = Draft202012Validator(
            json.loads((ROOT / "docs/run-report-v2.schema.json").read_text()),
            format_checker=FormatChecker(),
        )
        with (
            tempfile.TemporaryDirectory() as work,
            closing(sqlite3.connect(":memory:")) as connection,
        ):
            root = Path(work)
            ticks = count()
            install_local_store(
                connection, clock=lambda: f"2026-01-02T03:04:05.{next(ticks):06d}Z"
            )
            handlers = {
                database.IMPORT: load_handler(
                    (SQL / "20-ingest-report-v1.sql").read_text(), "ingest"
                ),
                database.IMPORT_V2: load_handler(report_v2.ingest_ddl(), "ingest_v2"),
            }
            importer = LocalSession(connection)
            identities = []

            @contextmanager
            def storage_session(config, identity, tag):
                self.assertEqual(config, self.config)
                self.assertTrue(tag.startswith("snowflake-regression:123:1:"))
                identities.append(identity)
                cursor = Mock()

                def execute(sql, params=()):
                    scope = config.scope("results") + "."
                    if sql.startswith("CALL "):
                        self.assertEqual(identity, "results_writer")
                        name = sql.removeprefix(f"CALL {scope}").removesuffix("(?)")
                        cursor.fetchone.return_value = (
                            handlers[name](importer, params[0]),
                        )
                        return cursor
                    return connection.execute(sql.replace(scope, ""), params)

                cursor.execute.side_effect = execute
                yield cursor, RUNTIME["snowflake"]

            def cli_store(args, **options):
                self.assertEqual(
                    args[:5],
                    [
                        sys.executable,
                        "-m",
                        "baremon_access_regression",
                        "store",
                        str(run.SUITE),
                    ],
                )
                self.assertTrue(options["capture_output"])
                self.assertTrue(options["text"])
                self.assertFalse(options["check"])

                def option(name):
                    return args[args.index(name) + 1]

                profile = tomllib.loads(
                    Path(option("--writer-profiles")).read_text(encoding="utf-8")
                )
                self.assertEqual(
                    profile,
                    {
                        "profiles": {
                            "results_writer": self.config.profile("results_writer")
                        }
                    },
                )
                self.assertEqual(
                    option("--run-id"), "snowflake-regression-123-baseline"
                )
                self.assertEqual(option("--attempt"), "1")
                self.assertEqual(option("--tool-revision"), self.invocation.revision)
                self.assertEqual(option("--report-version"), "2")
                self.assertEqual(
                    option("--policy-revision"), database.POLICIES["baseline"]
                )
                self.assertEqual(
                    option("--context-revision"), f"lab-{self.invocation.config_sha256}"
                )
                self.assertEqual(
                    {
                        args[i + 1]
                        for i, value in enumerate(args)
                        if value == "--profile-type"
                    },
                    {f"{name}={kind}" for name, kind in READER_TYPES.items()},
                )
                path = Path(option("--report"))
                checksum = run.report_digest(path)
                self.assertEqual(option("--sha256"), checksum)
                self.assertEqual(
                    handlers[database.IMPORT_V2](
                        importer, path.read_text(encoding="utf-8")
                    ),
                    "ACCEPTED",
                )
                receipt = {
                    "run_id": option("--run-id"),
                    "attempt": 1,
                    "status": "PASS",
                    "report_sha256": checksum,
                    "stored": True,
                }
                return subprocess.CompletedProcess(args, 0, json.dumps(receipt), "")

            with (
                patch.object(database, "session", storage_session),
                patch.object(database, "verify_result_permissions") as permissions,
                patch.object(run, "metadata", return_value=RUNTIME),
                patch.object(run.subprocess, "run", side_effect=cli_store) as replay,
            ):
                for name in database.PHASES:
                    phase, directory = self.phase_evidence(name, root)
                    stored = root / f"lab-stored-{name}-1"
                    stored.mkdir()
                    run.persist(phase, self.config, directory, stored / "stored.json")
                    archived = run.checked_report(phase, directory)
                    report = archived.report
                    self.assertEqual(
                        report["status"], "FAIL" if name.endswith("-loss") else "PASS"
                    )
                    self.assertTrue(archived.qualified)
                    self.assertEqual(report["schema_version"], 2)
                    validator.validate(report)
                    sanitized = json.dumps(report)
                    for value in (
                        self.config.account,
                        self.config.users["a_agent"],
                        "synthetic-a-two",
                    ):
                        self.assertNotIn(value, sanitized)
                proof = root / "readback.json"
                run.readback(self.invocation, self.config, root, proof)
                missing = connection.execute(
                    "SELECT RUN_STATUS, MISSING_PROFILE_COUNT, PROFILE, TEST_STATUS "
                    "FROM RESULTS_V2 WHERE RUN_ID = ? AND ATTEMPT = 1 ORDER BY PROFILE",
                    ("snowflake-regression-123-baseline-missing-profile",),
                ).fetchall()
                self.assertEqual(
                    missing,
                    [
                        ("INCOMPLETE", 1, "a_agent", "NOT_RUN"),
                        ("INCOMPLETE", 1, "a_service", "PASS"),
                        ("INCOMPLETE", 1, "b_service", "PASS"),
                    ],
                )
            replay.assert_called_once()
            self.assertEqual(identities, ["results_writer"] * 5 + ["results_viewer"])
            self.assertEqual(importer.calls, 18)
            self.assertEqual(
                [call.kwargs["writer"] for call in permissions.call_args_list],
                [True, False],
            )
            self.assertEqual(run.cleanup_foreign(self.invocation, proof), FOREIGN)
            proof_data = run.read_json(proof)
            proof_data["phases"].pop("restored")
            proof.write_text(json.dumps(proof_data))
            with self.assertRaisesRegex(LabError, "archived result readback"):
                run.cleanup_foreign(self.invocation, proof)

    def test_standalone_store_replay_rejects_unrelated_or_wrongly_typed_receipts(self):
        with tempfile.TemporaryDirectory() as work:
            phase, directory = self.phase_evidence("baseline", Path(work))
            archived = run.checked_report(phase, directory)
            valid = {
                "run_id": archived.report["run_id"],
                "attempt": archived.report["attempt"],
                "status": archived.report["status"],
                "report_sha256": archived.sha256,
                "stored": True,
            }
            for change in (
                {"report_sha256": "0" * 64},
                {"attempt": True},
                {"stored": 1},
            ):
                with self.subTest(change=change):
                    result = subprocess.CompletedProcess(
                        [], 0, json.dumps({**valid, **change}), ""
                    )
                    with (
                        patch.object(run.subprocess, "run", return_value=result),
                        self.assertRaisesRegex(LabError, "receipt does not match"),
                    ):
                        run.replay_with_cli(
                            phase, self.config, directory / run.REPORT_NAME, archived
                        )

    def test_the_same_report_diagnostic_does_not_prove_a_wrong_row_loss(self):
        with tempfile.TemporaryDirectory() as work:
            phase, directory = self.phase_evidence(
                "row-loss", Path(work), wrong_rows=True
            )
            archived = run.checked_report(phase, directory)
            self.assertEqual(archived.report["status"], "FAIL")
            self.assertFalse(archived.qualified)

    def test_wrong_predecessor_cannot_change_policy(self):
        cursor = Mock()
        with (
            patch.object(database, "check_scope", return_value=FOREIGN),
            patch.object(database, "inventory", return_value=database.OBJECTS),
            patch.object(
                database, "read_policy_revision", return_value=database.ROW_LOSS
            ),
            self.assertRaisesRegex(LabError, "preceding phase"),
        ):
            database.apply_phase(
                cursor, self.config, self.invocation.marker, "mask-loss", FOREIGN
            )
        cursor.execute.assert_not_called()

    def test_prepared_recovery_verifies_the_failed_run_and_binds_the_cleanup_dispatch(
        self,
    ):
        recovery = self.invocation
        original = recovery.prior("122", "b" * 40)
        repository = {
            "id": int(self.config.repository_id),
            "full_name": self.config.repository,
        }
        prior = {
            "id": 122,
            "status": "completed",
            "conclusion": "failure",
            "event": "workflow_dispatch",
            "run_attempt": 1,
            "path": run.WORKFLOW,
            "head_branch": "main",
            "head_sha": original.revision,
            "repository": repository,
            "head_repository": repository,
        }
        source = {
            "id": 122,
            "head_sha": original.revision,
            "head_branch": "main",
            "repository_id": repository["id"],
            "head_repository_id": repository["id"],
        }
        jobs = [
            {
                "id": index,
                "run_id": 122,
                "head_sha": original.revision,
                "status": "completed",
                "name": name,
                "conclusion": result,
            }
            for index, (name, result) in enumerate(
                (
                    ("Verify the dispatch", "success"),
                    ("Prepare the isolated fixture and result store", "success"),
                    ("baseline / Verify the applied policy for baseline", "failure"),
                    ("Restore the baseline after an interrupted phase", "success"),
                    ("baseline / Observe baseline with a_service", "skipped"),
                    ("Verify the stored results as the result viewer", "skipped"),
                ),
                start=1,
            )
        ]
        artifact = {
            "id": 321,
            "name": "lab-prepared-1",
            "expired": False,
            "workflow_run": source,
        }
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            prepared = root / "prepared.json"
            proof = root / "proof.json"
            run.write_json(
                prepared,
                original.receipt("prepared", foreign_control=FOREIGN, runtime=RUNTIME),
            )

            def put(name, data):
                (root / name).write_text(json.dumps(data), encoding="utf-8")

            put("run.json", prior)
            put("jobs.json", {"total_count": len(jobs), "jobs": jobs})
            put("artifacts.json", {"total_count": 1, "artifacts": [artifact]})
            verified = run.verify_prepared_recovery(
                original, recovery, self.config, root, prepared
            )
            run.write_json(proof, verified)
            self.assertEqual(
                run.prepared_recovery_foreign(original, recovery, proof, prepared),
                FOREIGN,
            )
            with self.assertRaisesRegex(LabError, "does not match this dispatch"):
                replacement = run.Run("124", recovery.revision, recovery.config_sha256)
                run.prepared_recovery_foreign(original, replacement, proof, prepared)

            for index, conclusion in ((3, "failure"), (4, "success")):
                changed = [
                    {**job, "conclusion": conclusion} if index == i else job
                    for i, job in enumerate(jobs)
                ]
                put("jobs.json", {"total_count": len(changed), "jobs": changed})
                with self.assertRaisesRegex(LabError, "successful restore"):
                    run.verify_prepared_recovery(
                        original, recovery, self.config, root, prepared
                    )
            put("jobs.json", {"total_count": len(jobs), "jobs": jobs})

            put("run.json", {**prior, "head_sha": "c" * 40})
            with self.assertRaisesRegex(
                LabError, "not an approved failed lab exercise"
            ):
                run.verify_prepared_recovery(
                    original, recovery, self.config, root, prepared
                )
            put("run.json", prior)

            put(
                "artifacts.json",
                {"total_count": 2, "artifacts": [artifact, {"name": "lab-readback-1"}]},
            )
            with self.assertRaisesRegex(
                LabError, "exactly the retained preparation artifact"
            ):
                run.verify_prepared_recovery(
                    original, recovery, self.config, root, prepared
                )
            put(
                "artifacts.json",
                {
                    "total_count": 1,
                    "artifacts": [{**artifact, "workflow_run": {**source, "id": 121}}],
                },
            )
            with self.assertRaisesRegex(LabError, "belongs to a different run"):
                run.verify_prepared_recovery(
                    original, recovery, self.config, root, prepared
                )

            prepared.write_text(json.dumps(run.read_json(prepared)), encoding="utf-8")
            with self.assertRaisesRegex(LabError, "does not match this dispatch"):
                run.prepared_recovery_foreign(original, recovery, proof, prepared)

    def test_prepared_recovery_refuses_to_delete_a_result_store_with_rows(self):
        cursor = Mock()
        cursor.execute.return_value.fetchone.return_value = (1,)
        with (
            patch.object(database, "check_scope", return_value=FOREIGN),
            patch.object(database, "inventory", return_value=database.OBJECTS),
            self.assertRaisesRegex(LabError, "requires verified result readback"),
        ):
            database.remove(
                cursor,
                self.config,
                self.invocation.marker,
                FOREIGN,
                require_empty_store=True,
            )
        cursor.execute.assert_called_once_with(
            f"SELECT 1 FROM {self.config.scope('results')}.RUN_REPORT_ARTIFACTS_V1 LIMIT 1"
        )

    def test_prepared_cleanup_command_uses_the_original_ownership_marker(self):
        recovery = self.invocation
        original = recovery.prior("122", "b" * 40)
        cursor = Mock()
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            prepared = root / "prepared.json"
            proof = root / "proof.json"
            output = root / "cleanup.json"
            run.write_json(
                prepared,
                original.receipt("prepared", foreign_control=FOREIGN, runtime=RUNTIME),
            )
            run.write_json(
                proof, run.prepared_recovery_receipt(original, recovery, prepared, 321)
            )
            env = {
                "LAB_RECOVERY_RUN": original.number,
                "LAB_RECOVERY_REVISION": original.revision,
            }
            args = [
                "examples.lab",
                "cleanup-prepared",
                str(proof),
                str(prepared),
                str(output),
            ]
            with (
                patch.dict("os.environ", env, clear=True),
                patch("sys.argv", args),
                patch("logging.disable"),
                patch.object(run.Run, "from_env", return_value=recovery),
                patch.object(run.Run, "load_config", return_value=self.config),
                patch.object(run, "metadata", return_value=RUNTIME),
                patch.object(
                    database,
                    "session",
                    return_value=nullcontext((cursor, RUNTIME["snowflake"])),
                ) as session,
                patch.object(database, "remove", return_value=9) as remove,
            ):
                self.assertEqual(lab_main(), 0)
            self.assertEqual(
                run.read_json(output),
                original.receipt(
                    "prepared-cleanup",
                    foreign_control=FOREIGN,
                    removed=9,
                    runtime=RUNTIME,
                    recovery_run_id=recovery.number,
                    recovery_source_revision=recovery.revision,
                ),
            )
        session.assert_called_once_with(
            self.config, "owner", recovery.tag("cleanup-prepared")
        )
        remove.assert_called_once_with(
            cursor, self.config, original.marker, FOREIGN, require_empty_store=True
        )

    def test_cleanup_keeps_foreign_control_and_supports_retry_of_an_incomplete_cleanup(
        self,
    ):
        cursor = Mock()
        present = dict.fromkeys(database.OBJECTS)

        def drop(statement):
            obj = next(obj for obj in present if obj.drop(self.config) == statement)
            del present[obj]

        cursor.execute.side_effect = drop
        with (
            patch.object(
                database, "check_scope", return_value=FOREIGN
            ) as checked_scope,
            patch.object(
                database,
                "object_exists",
                side_effect=lambda _, cfg, obj, marker: obj in present,
            ),
            patch.object(
                database, "read_policy_revision", return_value=database.BASELINE_ROW
            ),
        ):
            self.assertEqual(
                database.remove(cursor, self.config, self.invocation.marker, FOREIGN),
                11,
            )
            self.assertEqual(
                database.remove(cursor, self.config, self.invocation.marker, FOREIGN), 0
            )
        self.assertEqual(checked_scope.call_count, 4)
        self.assertEqual(
            [call.args[0] for call in cursor.execute.call_args_list],
            [obj.drop(self.config) for obj in database.OBJECTS],
        )
        self.assertTrue(
            all(
                "FOREIGN_CONTROL" not in call.args[0]
                for call in cursor.execute.call_args_list
            )
        )

    def test_cleanup_preflight_checks_real_table_metadata_before_any_drop(self):
        cursor = Mock()
        cursor.execute.return_value = cursor
        marker = self.invocation.marker
        table = database.OBJECT_BY_NAME["TICKETS"]
        for owner, comment, kind in (
            ("ACCOUNTADMIN", marker, "BASE TABLE"),
            (self.config.roles["owner"], "another run", "BASE TABLE"),
            (self.config.roles["owner"], marker, "VIEW"),
        ):
            cursor.fetchall.return_value = [(kind, owner, comment, None)]
            with self.assertRaisesRegex(
                LabError, "Reserved object collision on TICKETS"
            ):
                database.object_exists(cursor, self.config, table, marker)
        with (
            patch.object(database, "check_scope", return_value=FOREIGN),
            patch.object(
                database,
                "object_exists",
                side_effect=[True] * 8 + [LabError("Reserved object collision")],
            ),
            self.assertRaisesRegex(LabError, "Reserved object collision"),
        ):
            cursor.reset_mock()
            database.remove(cursor, self.config, marker, FOREIGN)
        cursor.execute.assert_not_called()

    def test_foreign_table_identity_requires_accountadmin_ownership_and_the_same_content(
        self,
    ):
        cursor = Mock()
        cursor.execute.return_value = cursor
        scoped = [
            (self.config.roles["owner"], self.config.schema_marker("fixture"), "YES")
        ]
        reporting = [
            (self.config.roles["owner"], self.config.schema_marker("results"), "YES")
        ]
        foreign = [
            ("BASE TABLE", "ACCOUNTADMIN", self.config.foreign_marker, "original")
        ]
        cursor.fetchall.side_effect = [
            scoped,
            reporting,
            foreign,
            [(database.FOREIGN_VALUE,)],
        ]
        proof = database.check_scope(cursor, self.config)
        self.assertEqual(proof, run.digest(["original", database.FOREIGN_VALUE]))

        replacement = [
            (
                "BASE TABLE",
                self.config.roles["owner"],
                self.config.foreign_marker,
                "original",
            )
        ]
        cursor.fetchall.side_effect = [scoped, reporting, replacement]
        with self.assertRaisesRegex(LabError, "Foreign control ownership"):
            database.check_scope(cursor, self.config)

        cursor.fetchall.side_effect = [scoped, reporting, foreign, [("replacement",)]]
        with self.assertRaisesRegex(LabError, "Foreign control contents"):
            database.check_scope(cursor, self.config)

    def test_policy_attachment_requires_the_precise_columns_on_the_lab_table(self):
        name = self.config.namespace
        fixture = self.config.schemas["fixture"]
        row = (
            name,
            fixture,
            database.ROWS,
            name,
            fixture,
            database.FIXTURE_TABLE,
            "TABLE",
            None,
            '["TEAM_ID","TICKET_ID"]',
            None,
            "ACTIVE",
        )
        mask = (
            name,
            fixture,
            database.MASK,
            name,
            fixture,
            database.FIXTURE_TABLE,
            "TABLE",
            "CONTACT_VALUE",
            None,
            None,
            "ACTIVE",
        )
        cursor = Mock()
        cursor.execute.return_value = cursor
        cursor.fetchall.side_effect = [[row, mask], [row], [mask]]
        self.assertEqual(
            database.read_attachments(cursor, self.config),
            {database.ROWS: row, database.MASK: mask},
        )
        wrong_row = (*row[:8], '["TICKET_ID","TEAM_ID"]', *row[9:])
        cursor.fetchall.side_effect = [[wrong_row, mask]]
        with self.assertRaisesRegex(LabError, "Unexpected fixture policy binding"):
            database.read_attachments(cursor, self.config)

    def test_policy_body_comparison_preserves_literal_content_and_token_boundaries(
        self,
    ):
        self.assertEqual(
            database.sql_tokens("value <> 'A-002'"),
            database.sql_tokens("VALUE<>'A-002'"),
        )
        self.assertNotEqual(
            database.sql_tokens("value = 'A-002'"),
            database.sql_tokens("value = 'a-002'"),
        )
        self.assertNotEqual(
            database.sql_tokens("current user"), database.sql_tokens("current_user")
        )


if __name__ == "__main__":
    unittest.main()
