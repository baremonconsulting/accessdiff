"""Tie phase observations and stored reports to one approved lab run."""

import json
import os
import platform
import subprocess
import sys
from dataclasses import dataclass, replace
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from baremon_access_regression.evaluation import RowExpectation
from baremon_access_regression.report import RunReport, RunSummaryV2, valid_timestamp
from baremon_access_regression.report_assembly import (
    EXIT_NAME,
    REPORT_NAME,
    assemble_profiles,
    read_report,
    report_digest,
    unique_object,
)
from baremon_access_regression.report_storage import import_report, store_report
from baremon_access_regression.runner import EXIT_CODES, run_case
from baremon_access_regression.suite import ExpectationCase, load_suite
from examples.lab import database
from examples.lab.config import READER_TYPES, Config, LabError, digest, match, require
from examples.reference.ci_run import render_summary
from examples.reports.contract import scoped_examples

WORKFLOW = ".github/workflows/lab-lifecycle.yml"
SUITE = database.REFERENCE_SQL.parent / "expectations-v2.yaml"
COMMIT = r"[0-9a-f]{40}"
HASH = r"[0-9a-f]{64}"
RUN_ID = r"[1-9][0-9]{0,37}"
EVIDENCE_SIZE = 1024 * 1024
A_PROFILES = {"a_service", "a_agent"}
AGENT_FLAGS = {name: kind == "SERVICE_AGENT" for name, kind in READER_TYPES.items()}
MISSING_PROFILE = "a_agent"
MISSING_REPORT = "missing-profile.json"
MISSING_RUN_SUFFIX = "-missing-profile"


@dataclass(frozen=True)
class Run:
    number: str
    revision: str
    config_sha256: str

    @classmethod
    def from_env(cls):
        number = os.environ.get("GITHUB_RUN_ID")
        revision = os.environ.get("GITHUB_SHA")
        config_sha256 = os.environ.get("LAB_CONFIG_SHA256")
        repository = os.environ.get("GITHUB_REPOSITORY")
        require(
            match(RUN_ID, number) and os.environ.get("GITHUB_RUN_ATTEMPT") == "1",
            "Exercise the lab with a fresh workflow dispatch",
        )
        require(
            match(COMMIT, revision)
            and os.environ.get("LAB_EXPECTED_REVISION") == revision,
            "The run does not match the approved source revision",
        )
        require(
            match(HASH, config_sha256), "The approved configuration digest is required"
        )
        require(
            os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
            and os.environ.get("GITHUB_REF") == "refs/heads/main"
            and os.environ.get("GITHUB_WORKFLOW_REF")
            == f"{repository}/{WORKFLOW}@refs/heads/main",
            "Use the lab lifecycle workflow on main",
        )
        return cls(number, revision, config_sha256)

    def prior(self, number, revision=None):
        require(
            match(RUN_ID, number) and number != self.number,
            "Specify the original workflow run ID",
        )
        require(
            revision is None or match(COMMIT, revision),
            "Specify the original full source SHA",
        )
        return replace(self, number=number, revision=revision or self.revision)

    def load_config(self):
        config = Config.load(os.environ.pop("SNOWFLAKE_REGRESSION_LAB_CONFIG", ""))
        require(
            config.fingerprint == self.config_sha256,
            "The environment configuration digest does not match",
        )
        require(
            (
                os.environ.get("GITHUB_REPOSITORY"),
                os.environ.get("GITHUB_REPOSITORY_OWNER_ID"),
                os.environ.get("GITHUB_REPOSITORY_ID"),
            )
            == (config.repository, config.owner_id, config.repository_id),
            "The workflow repository does not match the configured OIDC identity",
        )
        return config

    @property
    def marker(self):
        return f"Baremon Access Regression lab run {self.number} {self.config_sha256}"

    def receipt(self, kind, **fields):
        return {
            "kind": kind,
            "workflow_run_id": self.number,
            "attempt": 1,
            "source_revision": self.revision,
            "config_sha256": self.config_sha256,
            **fields,
        }

    def tag(self, step):
        return f"snowflake-regression:{self.number}:1:{step}"


@dataclass(frozen=True)
class Phase:
    run: Run
    phase: str
    attempt: int = 1

    def report(self, path, selected=None):
        report = RunReport(
            path,
            run_id=f"snowflake-regression-{self.run.number}-{self.phase}",
            attempt=self.attempt,
            tool_revision=self.run.revision,
            policy_revision=database.POLICIES[self.phase],
            context_revision=f"lab-{self.run.config_sha256}",
            include_query_ids=False,
            report_version=2,
        )
        report.plan(load_suite(SUITE), selected)
        return report

    def receipt(self, kind, **fields):
        return self.run.receipt(
            kind, phase=self.phase, policy=database.POLICIES[self.phase], **fields
        )

    @property
    def prefix(self):
        return f"lab-{self.phase}"


@dataclass(frozen=True)
class ArchivedPhase:
    report: RunSummaryV2
    sha256: str
    qualified: bool
    foreign_control: str
    missing_profile: tuple[RunSummaryV2, str] | None = None


def write_json(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=True, indent=2, sort_keys=True)
        stream.write("\n")


def read_json(path):
    with path.open(encoding="utf-8") as stream:
        data = stream.read(EVIDENCE_SIZE + 1)
    require(len(data) <= EVIDENCE_SIZE, "Lab evidence exceeds the size limit")
    return json.loads(data, object_pairs_hook=unique_object)


def metadata(server):
    return {
        "snowflake": server,
        "connector": version("snowflake-connector-python"),
        "python": platform.python_version(),
    }


def runtime_is_valid(runtime):
    return (
        isinstance(runtime, dict)
        and runtime.keys() == {"snowflake", "connector", "python"}
        and all(
            match(r"[0-9]+(?:\.[0-9]+){1,3}", release) for release in runtime.values()
        )
    )


def prepared_foreign(run, path):
    artifact = read_json(path)
    foreign = artifact.get("foreign_control")
    runtime = artifact.get("runtime")
    require(
        match(HASH, foreign)
        and runtime_is_valid(runtime)
        and artifact
        == run.receipt("prepared", foreign_control=foreign, runtime=runtime),
        "Preparation evidence does not match the lab run",
    )
    return foreign


def prepared_recovery_receipt(original, recovery, prepared, artifact_id):
    require(
        type(artifact_id) is int and artifact_id > 0, "Invalid preparation artifact ID"
    )
    return original.receipt(
        "prepared-recovery",
        foreign_control=prepared_foreign(original, prepared),
        prepared_sha256=report_digest(prepared),
        artifact_id=artifact_id,
        recovery_run_id=recovery.number,
        recovery_source_revision=recovery.revision,
    )


def verify_prepared_recovery(original, recovery, config, metadata, prepared):
    prior = read_json(metadata / "run.json")
    number = int(original.number)
    require(
        prior["id"] == number
        and prior["status"] == "completed"
        and prior["conclusion"] == "failure"
        and prior["event"] == "workflow_dispatch"
        and prior["run_attempt"] == 1
        and prior["path"] == WORKFLOW
        and prior["head_branch"] == "main"
        and prior["head_sha"] == original.revision
        and all(
            prior[key]["full_name"] == config.repository
            and str(prior[key]["id"]) == config.repository_id
            for key in ("repository", "head_repository")
        ),
        "The original run is not an approved failed lab exercise",
    )
    listing = read_json(metadata / "jobs.json")
    jobs = listing["jobs"]
    require(
        len(jobs) == listing["total_count"]
        and len({job["id"] for job in jobs}) == len(jobs)
        and all(
            job["run_id"] == number
            and job["head_sha"] == original.revision
            and job["status"] == "completed"
            for job in jobs
        ),
        "The job list does not match the original run",
    )
    ran = [job for job in jobs if job["conclusion"] != "skipped"]
    expected = {
        "Verify the dispatch": "success",
        "Prepare the isolated fixture and result store": "success",
        "baseline / Verify the applied policy for baseline": "failure",
        "Restore the baseline after an interrupted phase": "success",
    }
    require(
        len(ran) == len(expected)
        and {job["name"]: job["conclusion"] for job in ran} == expected,
        "Recovery requires a baseline policy failure before collection and a successful restore",
    )
    artifacts = read_json(metadata / "artifacts.json")
    require(
        artifacts["total_count"] == len(artifacts["artifacts"]) == 1,
        "Recovery requires exactly the retained preparation artifact",
    )
    entry = artifacts["artifacts"][0]
    source = entry["workflow_run"]
    require(
        entry["name"] == "lab-prepared-1"
        and entry["expired"] is False
        and source["id"] == number
        and source["head_sha"] == original.revision
        and source["head_branch"] == "main"
        and all(
            str(source[key]) == config.repository_id
            for key in ("repository_id", "head_repository_id")
        ),
        "The retained preparation artifact belongs to a different run",
    )
    return prepared_recovery_receipt(original, recovery, prepared, entry["id"])


def prepared_recovery_foreign(original, recovery, proof, prepared):
    receipt = read_json(proof)
    require(
        receipt
        == prepared_recovery_receipt(
            original, recovery, prepared, receipt.get("artifact_id")
        ),
        "The preparation recovery proof does not match this dispatch",
    )
    return receipt["foreign_control"]


def fixture_inputs():
    return {
        label: sha256(path.read_bytes()).hexdigest()
        for label, path in (
            ("data", database.REFERENCE_SQL / "data-v1.sql"),
            ("expectations", SUITE),
        )
    }


def policy_hashes(phase, config):
    bodies = database.policy_bodies(config, database.POLICIES[phase.phase])
    return {
        name: digest(database.sql_tokens(body))
        for name, body in zip(("row", "mask"), bodies, strict=False)
    }


def verify_policy_artifact(phase, path, config=None):
    artifact = read_json(path)
    foreign = artifact.get("foreign_control")
    runtime = artifact.get("runtime")
    body_sha = artifact.get("policy_body_sha256")
    require(
        isinstance(body_sha, dict)
        and body_sha.keys() == {"row", "mask"}
        and all(match(HASH, value) for value in body_sha.values())
        and match(HASH, foreign)
        and runtime_is_valid(runtime)
        and artifact
        == phase.receipt(
            "policy",
            foreign_control=foreign,
            runtime=runtime,
            policy_body_sha256=body_sha,
            inputs_sha256=fixture_inputs(),
        ),
        "Policy evidence does not match the phase",
    )
    if config is not None:
        require(
            body_sha == policy_hashes(phase, config),
            "Policy evidence does not match the lab scope",
        )
    return foreign


def expected_deviation(phase, profile):
    if phase == "row-loss" and profile in A_PROFILES:
        return "ROW_COUNT_MISMATCH"
    if phase == "mask-loss" and profile == "a_agent":
        return "ROW_VALUES_MISMATCH"
    return None


def fixture_contacts(case):
    require(
        isinstance(case, ExpectationCase)
        and isinstance(case.expectation, RowExpectation)
        and tuple(case.expectation.columns.items())
        == (("TICKET_ID", "string"), ("CONTACT_VALUE", "string"))
        and case.expectation.key == ("TICKET_ID",),
        "The synthetic lab requires ticket IDs and contact values",
    )
    return dict(case.expectation.rows.values())


def expected_rows(case, phase):
    expected = fixture_contacts(case)
    if phase == "row-loss" and case.profile in A_PROFILES:
        del expected["A-002"]
    if phase == "mask-loss" and case.profile == "a_agent":
        ordinary = next(
            case for case in load_suite(SUITE).cases if case.profile == "a_service"
        )
        expected["A-002"] = fixture_contacts(ordinary)["A-002"]
    return sorted(expected.items())


def collect(phase, config, profile, policy_path, directory):
    verify_policy_artifact(phase, policy_path, config)
    report = phase.report(directory / REPORT_NAME, profile)
    require(report.write(), "Could not checkpoint the profile report")
    suite = load_suite(SUITE)
    case = next(case for case in suite.cases if case.profile == profile)
    query = database.render_reference(config, case.query)
    require(
        f"{config.scope('fixture')}.{database.FIXTURE_TABLE}" in query,
        "The fixture query does not target the lab",
    )
    desired_rows = expected_rows(case, phase.phase)
    observation = None

    def observe(rows, server):
        nonlocal observation
        if rows == desired_rows:
            observation = metadata(server)

    result = run_case(
        replace(case, query=query),
        config.profile(profile),
        None,
        phase.run.tag(phase.phase),
        False,
        observe=observe,
        include_runtime=True,
    )
    if result.diagnostic == "INTERRUPTED":
        report.run_error = "INTERRUPTED"
    report.results[case.id, profile] = result
    require(report.finish(), "Could not finalize the profile result")
    (directory / EXIT_NAME).write_text(
        f"{EXIT_CODES[result.status]}\n", encoding="ascii"
    )
    diagnostic = expected_deviation(phase.phase, profile)
    require(
        observation is not None
        and result.diagnostic == diagnostic
        and result.agent_activated is not None
        and result.status == ("PASS" if diagnostic is None else "FAIL"),
        "The reader did not observe the exact planned synthetic rows",
    )
    write_json(
        directory / "observation.json",
        phase.receipt(
            "profile",
            profile=profile,
            report_sha256=report_digest(report.path),
            policy_evidence_sha256=report_digest(policy_path),
            runtime=observation,
            matching_rows=len(desired_rows),
        ),
    )


def qualifies(phase, report):
    return (
        report["complete"] is True
        and valid_timestamp(report["started_at"])
        and valid_timestamp(report["finished_at"])
        and report["started_at"] <= report["finished_at"]
        and len(report["results"]) == len(READER_TYPES)
        and all(
            result["profile"] in READER_TYPES
            and result["status"]
            == (
                "PASS"
                if expected_deviation(phase.phase, result["profile"]) is None
                else "FAIL"
            )
            and result["diagnostic"]
            == expected_deviation(phase.phase, result["profile"])
            and result["context"]
            == {
                "verified": True,
                "secondary_roles_disabled": True,
                "agent_activated": READER_TYPES[result["profile"]] == "SERVICE_AGENT",
            }
            and runtime_is_valid(result["runtime"])
            for result in report["results"]
        )
    )


def assemble(phase, policy_path, incoming, directory):
    foreign = verify_policy_artifact(phase, policy_path)
    policy_digest = report_digest(policy_path)
    report_path = directory / REPORT_NAME
    artifacts = {
        profile: incoming / f"{phase.prefix}-profile-{profile}-{phase.attempt}"
        for profile in READER_TYPES
    }
    assembly = assemble_profiles(phase.report(report_path), artifacts, AGENT_FLAGS)
    require(assembly.report.write(), "Could not save final report")
    report, states = assembly.report.summary(), assembly.profile_states
    qualified = qualifies(phase, report) and all(
        state == "RECEIVED" for state in states.values()
    )
    if qualified:
        runtimes = {
            result["profile"]: result["runtime"] for result in report["results"]
        }
        for case in load_suite(SUITE).cases:
            shard = artifacts[case.profile]
            try:
                observation = read_json(shard / "observation.json")
                runtime = observation.get("runtime")
                expected = phase.receipt(
                    "profile",
                    profile=case.profile,
                    report_sha256=assembly.profile_digests[case.profile],
                    policy_evidence_sha256=policy_digest,
                    runtime=runtime,
                    matching_rows=len(expected_rows(case, phase.phase)),
                )
                qualified &= (
                    observation == expected and runtime == runtimes[case.profile]
                )
            except (OSError, ValueError, AttributeError):
                qualified = False
    fields = {}
    if phase.phase == "baseline" and qualified:
        subset = {
            profile: path
            for profile, path in artifacts.items()
            if profile != MISSING_PROFILE
        }
        incomplete = assemble_profiles(
            phase.report(directory / MISSING_REPORT), subset, AGENT_FLAGS
        )
        require(
            incomplete.profile_digests
            == {profile: assembly.profile_digests[profile] for profile in subset}
            and qualifies_missing_profile(incomplete.report.summary()),
            "The missing-profile report does not match the baseline shards",
        )
        incomplete.report.run_id += MISSING_RUN_SUFFIX
        require(
            incomplete.report.write(), "Could not archive the missing-profile report"
        )
        fields["missing_profile_sha256"] = report_digest(incomplete.report.path)
    write_json(
        directory / "qualification.json",
        phase.receipt(
            "qualification",
            qualified=qualified,
            report_sha256=report_digest(report_path),
            policy_evidence_sha256=policy_digest,
            foreign_control=foreign,
            **fields,
        ),
    )
    print(render_summary(phase, report, states))


def qualifies_missing_profile(report):
    return (
        report["status"] == "INCOMPLETE"
        and report["complete"] is False
        and report["run_error"] is None
        and report["finished_at"] is None
        and {row["profile"]: row["status"] for row in report["results"]}
        == {
            profile: "NOT_RUN" if profile == MISSING_PROFILE else "PASS"
            for profile in READER_TYPES
        }
    )


def checked_report(phase, directory):
    path = directory / REPORT_NAME
    qualification = read_json(directory / "qualification.json")
    expected_sha = qualification.get("report_sha256")
    require(match(HASH, expected_sha), "Missing the archived report digest")
    validated, sha = read_report(
        phase.report(path), AGENT_FLAGS, expected_sha256=expected_sha
    )
    report = validated.summary()
    qualified = qualification.get("qualified")
    policy_sha = qualification.get("policy_evidence_sha256")
    foreign = qualification.get("foreign_control")
    missing_sha = qualification.get("missing_profile_sha256")
    has_missing_profile = phase.phase == "baseline" and qualified is True
    require(
        type(qualified) is bool
        and match(HASH, foreign)
        and match(HASH, policy_sha)
        and (match(HASH, missing_sha) if has_missing_profile else missing_sha is None)
        and qualification
        == phase.receipt(
            "qualification",
            qualified=qualified,
            report_sha256=sha,
            policy_evidence_sha256=policy_sha,
            foreign_control=foreign,
            **({"missing_profile_sha256": missing_sha} if has_missing_profile else {}),
        )
        and (not qualified or qualifies(phase, report)),
        "Archived report or qualification does not match the phase",
    )
    missing_profile = None
    if has_missing_profile:
        expected = phase.report(directory / MISSING_REPORT)
        expected.run_id += MISSING_RUN_SUFFIX
        missing, digest = read_report(
            expected, AGENT_FLAGS, expected_sha256=missing_sha
        )
        result = missing.summary()
        require(qualifies_missing_profile(result), "Unexpected missing-profile report")
        missing_profile = (result, digest)
    return ArchivedPhase(report, sha, qualified, foreign, missing_profile)


def legacy_report(report):
    """Use a separate attempt identity to witness a historical v1 projection."""
    legacy = {
        key: value
        for key, value in report.items()
        if key not in {"started_at", "finished_at"}
    }
    legacy.update(schema_version=1, run_id=report["run_id"] + "-v1")
    legacy["results"] = [
        {key: value for key, value in result.items() if key != "runtime"}
        for result in report["results"]
    ]
    return legacy


def store_contract_examples(cursor, config, run):
    for case in scoped_examples(f"lab-{run.number}"):
        response = import_report(
            cursor, config.scope("results"), case.report, version=case.version
        )
        expected = "ACCEPTED" if case.accepted else "INVALID_REPORT"
        require(
            response == (expected,),
            f"Import disagrees with V{case.version} {case.name}",
        )


def verify_contract_examples(cursor, config, run):
    accepted = 0
    rejected = []
    for case in scoped_examples(f"lab-{run.number}"):
        if case.accepted:
            database.verify_result_store(cursor, config, case.report)
            accepted += 1
        else:
            rejected.append(case.report["run_id"])
    database.verify_no_results(cursor, config, rejected)
    print(
        f"PASS V1 and V2 report contract with {accepted} stored cases and {len(rejected)} rejected cases without results"
    )


def stored_receipt(phase, archived, runtime, replayed_after):
    receipt = phase.receipt(
        "stored",
        report_sha256=archived.sha256,
        qualified=archived.qualified,
        foreign_control=archived.foreign_control,
        runtime=runtime,
        replayed_after=replayed_after,
    )
    if archived.missing_profile is not None:
        receipt["missing_profile_sha256"] = archived.missing_profile[1]
    return receipt


def replay_with_cli(phase, config, path, archived):
    """Exercise the installed standalone writer using the already approved lab identity."""
    expected = phase.report(path)
    try:
        with TemporaryDirectory(prefix="lab-writer-") as work:
            profile_path = Path(work) / "writer.toml"
            profile_path.write_text(
                "[profiles.results_writer]\n"
                + "\n".join(
                    f"{key} = {json.dumps(value)}"
                    for key, value in config.profile("results_writer").items()
                ),
                encoding="utf-8",
            )
            args = [
                sys.executable,
                "-m",
                "baremon_access_regression",
                "store",
                str(SUITE),
                "--report",
                str(path),
                "--sha256",
                archived.sha256,
                "--run-id",
                expected.run_id,
                "--attempt",
                str(expected.attempt),
                "--tool-revision",
                phase.run.revision,
                "--report-version",
                "2",
                "--policy-revision",
                database.POLICIES[phase.phase],
                "--context-revision",
                f"lab-{phase.run.config_sha256}",
                "--writer-profiles",
                str(profile_path),
                "--query-tag",
                phase.run.tag(f"{phase.phase}-cli-replay"),
            ]
            for name, kind in READER_TYPES.items():
                args.extend(("--profile-type", f"{name}={kind}"))
            completed = subprocess.run(
                args, capture_output=True, text=True, timeout=180, check=False
            )
            receipt = json.loads(completed.stdout, object_pairs_hook=unique_object)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        raise LabError(
            "Standalone store replay did not return a valid receipt"
        ) from None
    require(
        completed.returncode == EXIT_CODES.get(archived.report["status"], 2)
        and isinstance(receipt, dict)
        and type(receipt.get("attempt")) is int
        and receipt.get("stored") is True
        and receipt
        == {
            "run_id": expected.run_id,
            "attempt": expected.attempt,
            "status": archived.report["status"],
            "report_sha256": archived.sha256,
            "stored": True,
        },
        "Standalone store replay receipt does not match the archived report",
    )
    print(f"PASS standalone store replay SHA-256 {archived.sha256}")


def persist(phase, config, directory, output):
    archived = checked_report(phase, directory)
    scope = config.scope("results")
    replayed_after = None
    with database.session(config, "results_writer", phase.run.tag(phase.phase)) as (
        cursor,
        server,
    ):
        store_report(cursor, scope, archived.report)
        if archived.missing_profile is not None:
            database.verify_result_permissions(cursor, config, writer=True)
            replayed_after = database.current_utc(cursor)
            replay_with_cli(phase, config, directory / REPORT_NAME, archived)
            store_report(cursor, scope, legacy_report(archived.report))
            store_report(cursor, scope, archived.missing_profile[0])
            store_contract_examples(cursor, config, phase.run)
    write_json(
        output,
        stored_receipt(phase, archived, metadata(server), replayed_after),
    )
    require(
        archived.qualified,
        "The archived report was stored but does not qualify the phase",
    )


def readback(run, config, incoming, output):
    checked = {}
    foreign = None
    for name in database.PHASES:
        phase = Phase(run, name)
        archived = checked_report(phase, incoming / f"lab-report-{name}-1")
        stored = read_json(incoming / f"lab-stored-{name}-1" / "stored.json")
        runtime = stored.get("runtime")
        replayed_after = stored.get("replayed_after")
        require(
            archived.qualified
            and runtime_is_valid(runtime)
            and (
                valid_timestamp(replayed_after)
                if name == "baseline"
                else replayed_after is None
            )
            and stored == stored_receipt(phase, archived, runtime, replayed_after),
            "Missing exact storage receipt",
        )
        require(
            foreign in (None, archived.foreign_control),
            "Foreign control identities differ across phases",
        )
        foreign = archived.foreign_control
        checked[name] = (archived, replayed_after)

    evidence = {}
    with database.session(config, "results_viewer", run.tag("readback")) as (
        cursor,
        server,
    ):
        for name, (archived, replayed_after) in checked.items():
            rows, imported = database.verify_result_store(
                cursor, config, archived.report
            )
            if replayed_after is not None:
                require(
                    imported < replayed_after,
                    "The first import time changed during replay",
                )
                print(
                    f"PASS baseline first import {imported}, replay after {replayed_after}"
                )
            evidence[name] = {"report_sha256": archived.sha256, "result_rows": rows}
        baseline = checked["baseline"][0]
        legacy = legacy_report(baseline.report)
        database.verify_result_store(cursor, config, legacy)
        require(
            baseline.missing_profile is not None, "Missing assembled profile witness"
        )
        incomplete, digest = baseline.missing_profile
        rows, _ = database.verify_result_store(cursor, config, incomplete)
        print(
            f"PASS {MISSING_PROFILE} remains NOT_RUN in the assembled and stored INCOMPLETE report ({rows} planned tests), SHA-256 {digest}"
        )
        verify_contract_examples(cursor, config, run)
        database.verify_result_permissions(cursor, config, writer=False)

        order = [
            checked[name][0].report["run_id"] for name in reversed(database.PHASES)
        ]
        order.append(legacy["run_id"])
        placeholders = ", ".join("?" for _ in order)
        ranked = cursor.execute(
            f"SELECT DISTINCT RUN_ID, ATTEMPT_STARTED_AT FROM {config.scope('results')}.{database.RESULTS_V2} "
            f"WHERE RUN_ID IN ({placeholders}) ORDER BY ATTEMPT_STARTED_AT DESC NULLS LAST, RUN_ID",
            tuple(order),
        ).fetchall()
        require(
            [row[0] for row in ranked] == order, "Stored attempts are out of UTC order"
        )
    print("PASS v2 readback, replay timestamp, legacy projection and separate roles")
    write_json(
        output,
        run.receipt(
            "readback",
            phases=evidence,
            foreign_control=foreign,
            runtime=metadata(server),
        ),
    )


def cleanup_foreign(run, path):
    proof = read_json(path)
    phases = proof.get("phases")
    foreign = proof.get("foreign_control")
    runtime = proof.get("runtime")
    require(
        isinstance(phases, dict)
        and phases.keys() == set(database.PHASES)
        and match(HASH, foreign)
        and runtime_is_valid(runtime)
        and proof
        == run.receipt(
            "readback", phases=phases, foreign_control=foreign, runtime=runtime
        ),
        "Cleanup requires the archived result readback",
    )
    for record in phases.values():
        require(
            isinstance(record, dict)
            and record.keys() == {"report_sha256", "result_rows"}
            and match(HASH, record["report_sha256"])
            and record["result_rows"] == len(READER_TYPES),
            "Cleanup requires a complete readback for every phase",
        )
    return foreign
