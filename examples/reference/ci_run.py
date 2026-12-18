"""Collect, assemble, and store reports from the trusted reference workflow."""

import argparse
import json
import logging
import os
import re
import sys
import tomllib
from base64 import b64decode
from contextlib import closing
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from baremon_access_regression.profiles import ACCOUNT, validate_profiles
from baremon_access_regression.report import TOOL_REVISION, RunReport
from baremon_access_regression.report_assembly import (
    EXIT_NAME,
    REPORT_NAME,
    assemble_profiles,
    report_digest,
    unique_object,
)
from baremon_access_regression.report_assembly import read_report as load_report
from baremon_access_regression.report_storage import store_report
from baremon_access_regression.runner import EXIT_CODES, run
from baremon_access_regression.session import (
    github_id_token,
    github_oidc_audience,
    verify_context,
)
from baremon_access_regression.suite import load_suite
from examples.reference import check_phase

SUITE = check_phase.FIXTURE / "expectations-v1.yaml"
PHASES = check_phase.PHASES | {"operational_error", "missing_profile"}
AGENT_FLAGS = {
    name: kind == "SERVICE_AGENT" for name, (_, kind) in check_phase.IDENTITIES.items()
}
WRITER_PROFILE = "results_writer"
WRITER_ENVIRONMENT = "snowflake-reference-results-writer"
WRITER_SCOPE = {
    "user": "BAREMON_ACCESS_REFERENCE_CI_WRITER",
    "user_type": "SERVICE",
    "role": "BAREMON_ACCESS_RESULTS_WRITER",
    "warehouse": "BAREMON_ACCESS_REFERENCE_WH",
    "database": "BAREMON_ACCESS_RESULTS",
    "schema": "REPORTING",
}
CONTEXT_REVISION = "snowflake-reference-profiles-v1"


@dataclass(frozen=True)
class Invocation:
    run_id: str
    attempt: int
    revision: str
    phase: str

    @classmethod
    def from_env(cls):
        run = os.environ["GITHUB_RUN_ID"]
        attempt = os.environ["GITHUB_RUN_ATTEMPT"]
        revision = os.environ["GITHUB_SHA"]
        phase = os.environ["SNOWFLAKE_REFERENCE_PHASE"]
        if not re.fullmatch(r"[1-9][0-9]{0,37}:[1-9][0-9]{0,37}", f"{run}:{attempt}"):
            raise ValueError("Invalid run identity")
        if not TOOL_REVISION.fullmatch(revision) or phase not in PHASES:
            raise ValueError("Invalid source revision or reference phase")
        return cls(f"snowflake-reference-{run}", int(attempt), revision, phase)

    @property
    def query_tag(self):
        return f"{self.run_id}:{self.attempt}:{self.phase}"

    def report(self, path, selected=None):
        suite = load_suite(SUITE)
        reference = check_phase.load_suite(SUITE)
        policy = (
            reference["regression"]["policy"]
            if self.phase == "regression"
            else suite.revisions["baseline_policy"]
        )
        context = CONTEXT_REVISION
        if self.phase == "operational_error":
            context = "snowflake-reference-context-error-v1"
        report = RunReport(
            path,
            run_id=self.run_id,
            attempt=self.attempt,
            tool_revision=self.revision,
            policy_revision=policy,
            context_revision=context,
            include_query_ids=False,
        )
        report.plan(suite, selected)
        if selected is not None and report.selected_profile != selected:
            raise ValueError("Unknown reference profile")
        return report


def collect(invocation, name, directory):
    report = invocation.report(directory / REPORT_NAME, name)
    if not report.write():
        return 2
    try:
        # The environment secret contains exactly this profile.
        document = os.environ.pop("SNOWFLAKE_REFERENCE_PROFILE_TOML", "")
        profile = check_phase.select_profile(document, name)
        if invocation.phase == "operational_error" and name == "a_service":
            # Use the real WIF identity and query. Require the opposite agent
            # flag so verification fails on the authenticated session.
            profile["user_type"] = "SERVICE_AGENT"
        with TemporaryDirectory() as work:
            config = Path(work) / "profile.toml"
            text = "\n".join(
                f"{key} = {json.dumps(value)}" for key, value in profile.items()
            )
            config.write_text(f"[profiles.{name}]\n{text}\n", encoding="utf-8")
            code = run(
                SUITE, config, name, query_tag=invocation.query_tag, report=report
            )
    except (OSError, ValueError):
        report.run_error = "CONFIGURATION_ERROR"
        report.write()
        print("ERROR reference profile configuration", file=sys.stderr)
        code = 2
    with (directory / EXIT_NAME).open("x", encoding="utf-8") as marker:
        print(code, file=marker)
    return code


def read_report(expected, *, expected_sha256=None):
    report, _ = load_report(expected, AGENT_FLAGS, expected_sha256=expected_sha256)
    return report


def assemble(invocation, incoming, destination, *, prefix="reference"):
    planned = invocation.report(destination)
    artifacts = {
        profile: incoming / f"{prefix}-profile-{profile}-{planned.attempt}"
        for profile in planned.summary()["required_profiles"]
    }
    assembly = assemble_profiles(planned, artifacts, AGENT_FLAGS)
    if not assembly.report.write():
        raise OSError("Could not save final report")
    return assembly.report.summary(), assembly.profile_states


def render_summary(invocation, report, profile_states):
    message = [
        f"## Baremon Access Regression reference run — {report['status']}",
        "",
        f"Run {report['run_id']}, attempt {report['attempt']}, phase {invocation.phase}.",
        f"Source revision `{report['tool']['revision']}`.",
        "",
        "| Profile | Artifact | Test | Result | Diagnostic |",
        "| --- | --- | --- | --- | --- |",
    ]
    for result in sorted(
        report["results"], key=lambda test: (test["profile"], test["test_id"])
    ):
        profile = result["profile"]
        diagnostic = result["diagnostic"] or "—"
        message.append(
            f"| {profile} | {profile_states[profile]} | {result['test_id']} | {result['status']} | {diagnostic} |"
        )
    if report["run_error"] is not None:
        message.extend(("", f"Run diagnostic `{report['run_error']}`."))
    return "\n".join(message)


def writer_profile(document):
    profiles = validate_profiles(document)
    if profiles.keys() != {WRITER_PROFILE}:
        raise ValueError("Expected the dedicated writer profile")
    profile = profiles[WRITER_PROFILE]
    if not ACCOUNT.fullmatch(profile["account"]) or any(
        profile[key] != val for key, val in WRITER_SCOPE.items()
    ):
        raise ValueError("Writer profile is outside the result store")
    return profile


def writer_oidc_diagnostic(token, account):
    """Compare claims for diagnostics only. Snowflake validates the token."""
    try:
        _, payload, _ = token.split(".", maxsplit=3)
        if len(payload) > 32768:
            raise ValueError("Unexpected token payload size")
        padding = "=" * (-len(payload) % 4)
        decoded = b64decode(payload + padding, altchars=b"-_", validate=True)
        claims = json.loads(decoded, object_pairs_hook=unique_object)
    except (ValueError, RecursionError):
        return "Writer OIDC claims unavailable"
    if not isinstance(claims, dict):
        return "Writer OIDC claims unavailable"

    audience = claims.get("aud")
    if isinstance(audience, str):
        audience = [audience]
    expected_audience = github_oidc_audience(account)
    owner, _, repository = os.environ.get("GITHUB_REPOSITORY", "").partition("/")
    owner_id = os.environ.get("GITHUB_REPOSITORY_OWNER_ID")
    repo_id = os.environ.get("GITHUB_REPOSITORY_ID")
    subject = (
        f"repo:{owner}@{owner_id}/{repository}@{repo_id}:environment:{WRITER_ENVIRONMENT}"
        if owner and repository and owner_id and repo_id
        else None
    )
    matches = {
        "iss": claims.get("iss") == "https://token.actions.githubusercontent.com",
        "sub": subject is not None and claims.get("sub") == subject,
        "aud": isinstance(audience, list) and expected_audience in audience,
    }
    checks = ", ".join(
        f"{key}={'yes' if match else 'no'}" for key, match in matches.items()
    )
    return f"Writer OIDC claims match — {checks}"


class WriterImportError(ValueError):
    """Report a fixed phase label while suppressing provider and profile details."""

    def __init__(self, phase, cause, diagnostic=None):
        super().__init__(phase)
        self.diagnostic = diagnostic
        errno = getattr(cause, "errno", None)
        sqlstate = getattr(cause, "sqlstate", None)
        self.code = (
            f" ({errno}/{sqlstate})"
            if type(errno) is int
            and 0 < errno <= 999999
            and isinstance(sqlstate, str)
            and re.fullmatch(r"[A-Z0-9]{5}", sqlstate)
            else ""
        )


def persist(invocation, path, *, expected_sha256=None):
    phase = "report validation"
    try:
        # Check provenance before requesting a token or opening a Snowflake session.
        report = read_report(
            invocation.report(path), expected_sha256=expected_sha256
        ).summary()
        phase = "writer profile"
        profile = writer_profile(
            tomllib.loads(os.environ.pop("SNOWFLAKE_REFERENCE_PROFILE_TOML", ""))
        )
        phase = "Snowflake connector"
        import snowflake.connector

        settings = {key: value for key, value in profile.items() if key != "user_type"}
        phase = "GitHub OIDC"
        token = github_id_token(profile["account"])
        phase = "Snowflake WIF login"
        with closing(
            snowflake.connector.connect(
                **settings,
                connection_name=None,
                authenticator="WORKLOAD_IDENTITY",
                workload_identity_provider="OIDC",
                token=token,
                paramstyle="qmark",
                login_timeout=25,
                connect_timeout=15,
                request_timeout=40,
                retry_timeout=30,
                session_parameters={
                    "QUERY_TAG": f"{invocation.query_tag}:{WRITER_PROFILE}",
                    "STATEMENT_TIMEOUT_IN_SECONDS": 45,
                },
            )
        ) as connection:
            phase = "Snowflake writer context"
            with closing(connection.cursor()) as cursor:
                server = verify_context(cursor, profile)
                phase = "Snowflake report import"
                store_report(
                    cursor, f"{profile['database']}.{profile['schema']}", report
                )
                phase = "Snowflake writer cleanup"
    except Exception as error:
        diagnostic = None
        if phase == "Snowflake WIF login" and getattr(error, "errno", None) == 394729:
            diagnostic = writer_oidc_diagnostic(token, profile["account"])
        raise WriterImportError(phase, error, diagnostic) from None
    print(
        f"Stored {report['run_id']} attempt {report['attempt']} as {report['status']}."
    )
    print(f"Snowflake {server}, connector {version('snowflake-connector-python')}")
    return EXIT_CODES.get(report["status"], 2)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    profile = commands.add_parser("collect")
    profile.add_argument("profile", choices=sorted(check_phase.IDENTITIES))
    profile.add_argument("directory", type=Path)
    merge = commands.add_parser("assemble")
    merge.add_argument("incoming", type=Path)
    merge.add_argument("destination", type=Path)
    save = commands.add_parser("persist")
    save.add_argument("report", type=Path)
    save.add_argument("--sha256", required=True)
    args = parser.parse_args(argv)
    logging.disable(logging.CRITICAL)
    try:
        invocation = Invocation.from_env()
        if args.command == "collect":
            return collect(invocation, args.profile, args.directory)
        if args.command == "assemble":
            report, states = assemble(invocation, args.incoming, args.destination)
            if output := os.environ.get("GITHUB_OUTPUT"):
                with Path(output).open("a", encoding="utf-8") as stream:
                    print(
                        f"report_sha256={report_digest(args.destination)}", file=stream
                    )
            text = render_summary(invocation, report, states)
            print(text)
            if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
                with Path(summary).open("a", encoding="utf-8") as stream:
                    print(text, file=stream)
            return 0
        return persist(invocation, args.report, expected_sha256=args.sha256)
    except WriterImportError as error:
        print(f"ERROR persist — {error}{error.code}", file=sys.stderr)
        if error.diagnostic:
            print(error.diagnostic, file=sys.stderr)
        return 2
    except Exception:
        # GitHub logs may be public. Provider errors can contain private identifiers.
        print(
            f"ERROR {args.command} — reference CI step could not finish",
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    sys.exit(main())
