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
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from accessdiff.profiles import ACCOUNT, validate_profiles
from accessdiff.report import (
    DEVIATION_MESSAGES,
    MAX_ATTEMPT,
    TOOL_REVISION,
    CaseResult,
    RunReport,
    valid_runtime,
    valid_timestamp,
)
from accessdiff.runner import EXIT_CODES, run
from accessdiff.session import github_id_token, github_oidc_audience, verify_context
from accessdiff.suite import load_suite

from examples.reference import check_phase

SUITE = check_phase.FIXTURE / "expectations-v1.yaml"
PHASES = check_phase.PHASES | {"operational_error", "missing_profile"}
WRITER_PROFILE = "results_writer"
WRITER_OIDC_SUBJECT = "repo:baremonconsulting@263133107/accessdiff@1490453653:environment:acd8-results-writer"
WRITER_SCOPE = {
    "user": "ACCESSDIFF_ACD8_CI_WRITER",
    "user_type": "SERVICE",
    "role": "ACCESSDIFF_ACD7_WRITER",
    "warehouse": "ACCESSDIFF_ACD4_WH",
    "database": "ACCESSDIFF_ACD7",
    "schema": "REPORTING",
}
IMPORT_SQL = "CALL ACCESSDIFF_ACD7.REPORTING.INGEST_RUN_REPORT_V1(?)"
REPORT_NAME = "report.json"
EXIT_NAME = "exit-code.txt"
CONTEXT_REVISION = "acd4-wif-profiles-v1"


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
        phase = os.environ["ACCESSDIFF_REFERENCE_PHASE"]
        if not re.fullmatch(r"[1-9][0-9]{0,37}:[1-9][0-9]{0,37}", f"{run}:{attempt}"):
            raise ValueError("Invalid run identity")
        if not TOOL_REVISION.fullmatch(revision) or phase not in PHASES:
            raise ValueError("Invalid source revision or reference phase")
        return cls(f"acd8-{run}", int(attempt), revision, phase)

    @property
    def query_tag(self):
        return f"ACD8:{self.run_id}:{self.attempt}:{self.phase}"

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
            context = "acd4-wif-context-error-v1"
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
        # The existing ACD-4 secret contains exactly this profile.
        document = os.environ.pop("ACCESSDIFF_PROFILE_TOML", "")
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


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Repeated report field")
    return result


def read_case(item, report_version=1):
    status, diagnostic, context = item["status"], item["diagnostic"], item["context"]
    agent = None
    if context is not None:
        agent = context["agent_activated"]
        if (
            type(agent) is not bool
            or context["verified"] is not True
            or context["secondary_roles_disabled"] is not True
        ):
            raise ValueError("Invalid verified context")
    if status == "PASS":
        valid = diagnostic is None and agent is not None
    elif status == "NOT_RUN":
        valid = diagnostic is None and agent is None
    elif status == "FAIL":
        valid = diagnostic in tuple(DEVIATION_MESSAGES) and agent is not None
    elif status == "ERROR":
        valid = (
            (diagnostic in ("CONNECTION_ERROR", "CONTEXT_ERROR") and agent is None)
            or (diagnostic == "QUERY_ERROR" and agent is not None)
            or diagnostic == "INTERRUPTED"
        )
    else:
        valid = False
    runtime = None
    if report_version == 2:
        runtime = item.get("runtime")
        if (runtime is None) != (context is None) or (
            runtime is not None and not valid_runtime(runtime)
        ):
            raise ValueError("Invalid verified runtime")
    result = CaseResult(status, diagnostic, agent, runtime=runtime)
    summary = result.summary_v2 if report_version == 2 else result.summary
    if not valid or item != summary(
        item["test_id"], item["profile"], include_query_ids=False
    ):
        raise ValueError("Unexpected report fields or outcome")
    return result


def read_report(expected):
    limit = 1024 * 1024
    with expected.path.open(encoding="utf-8") as source:
        text = source.read(limit + 1)
    if len(text) > limit:
        raise ValueError("Report exceeds the size limit")
    report = json.loads(text, object_pairs_hook=unique_object)
    try:
        if (
            type(report["schema_version"]) is not int
            or report["schema_version"] != expected.report_version
            or type(report["attempt"]) is not int
            or not 1 <= report["attempt"] <= MAX_ATTEMPT
        ):
            raise ValueError("Invalid report version or attempt")
        if type(report["complete"]) is not bool or report["run_error"] not in (
            None,
            "INTERRUPTED",
            "CONFIGURATION_ERROR",
        ):
            raise ValueError("Invalid report completion or error")
        results = {}
        for case in report["results"]:
            key = (case["test_id"], case["profile"])
            if key not in expected.results or key in results:
                raise ValueError("Unknown or repeated test identity")
            result = read_case(case, expected.report_version)
            if result.agent_activated is not None and result.agent_activated != (
                check_phase.IDENTITIES[key[1]][1] == "SERVICE_AGENT"
            ):
                raise ValueError("Report context does not match the reference profile")
            if (
                expected.selected_profile not in (None, key[1])
                and result.status != "NOT_RUN"
            ):
                raise ValueError("Report includes tests from an unselected profile")
            if (
                result.diagnostic == "INTERRUPTED"
                and report["run_error"] != "INTERRUPTED"
            ):
                raise ValueError("Missing interruption status")
            results[key] = result
        if results.keys() != expected.results.keys():
            raise ValueError("Incomplete test manifest")
        if expected.report_version == 2:
            started, finished = report["started_at"], report["finished_at"]
            if (
                (started is not None and not valid_timestamp(started))
                or (
                    finished is not None
                    and (
                        not valid_timestamp(finished)
                        or started is None
                        or finished < started
                    )
                )
                or (
                    started is None
                    and any(result.status != "NOT_RUN" for result in results.values())
                )
            ):
                raise ValueError("Invalid attempt timestamps")
            expected.started_at, expected.finished_at = started, finished
        expected.results = {key: results[key] for key in expected.results}
        expected.run_error = report["run_error"]
        # Compare closed provenance and manifest fields as well as the derived outcome.
        report["results"] = sorted(
            report["results"], key=lambda case: (case["profile"], case["test_id"])
        )
        profiles = report["required_profiles"]
        if not isinstance(profiles, list):
            raise ValueError("Malformed profile manifest")
        report["required_profiles"] = sorted(profiles)
        canonical = expected.summary()
        canonical["results"].sort(key=lambda case: (case["profile"], case["test_id"]))
        if report != canonical:
            raise ValueError("Report does not match the authorized run")
    except (KeyError, TypeError) as error:
        raise ValueError("Malformed report") from error
    return expected


def profile_completion(report, profile, marker):
    selected = [result for key, result in report.results.items() if key[1] == profile]
    states = {result.status for result in selected}
    error = report.run_error
    try:
        marker_text = marker.read_text(encoding="ascii")
    except FileNotFoundError:
        return "INTERRUPTED"
    expected_exit = (
        2 if error or "NOT_RUN" in states else max(EXIT_CODES[s] for s in states)
    )
    if marker_text not in ("0\n", "1\n", "2\n") or marker_text.strip() != str(
        expected_exit
    ):
        return "CONFIGURATION_ERROR"
    if "NOT_RUN" in states and error is None:
        return "INTERRUPTED"
    return error


def assemble(invocation, incoming, destination, *, prefix="acd8"):
    combined = invocation.report(destination)
    profile_states = {}
    errors = set()
    start_times, finish_times = [], []
    for profile in sorted({profile for _, profile in combined.results}):
        directory = incoming / f"{prefix}-profile-{profile}-{invocation.attempt}"
        try:
            shard = read_report(invocation.report(directory / REPORT_NAME, profile))
        except FileNotFoundError:
            profile_states[profile] = "MISSING_REPORT"
            continue
        except (OSError, ValueError, RecursionError):
            profile_states[profile] = "INVALID_REPORT"
            errors.add("CONFIGURATION_ERROR")
            continue
        try:
            problem = profile_completion(shard, profile, directory / EXIT_NAME)
        except (OSError, ValueError):
            problem = "CONFIGURATION_ERROR"
        if problem is not None:
            errors.add(problem)
        profile_states[profile] = problem or "RECEIVED"
        combined.results.update(
            (key, result) for key, result in shard.results.items() if key[1] == profile
        )
        if shard.started_at is not None:
            start_times.append(shard.started_at)
        if shard.finished_at is not None:
            finish_times.append(shard.finished_at)
    combined.run_error = next(
        (error for error in ("CONFIGURATION_ERROR", "INTERRUPTED") if error in errors),
        None,
    )
    if combined.report_version == 2:
        combined.started_at = min(start_times, default=None)
        if len(finish_times) == len(profile_states):
            combined.finished_at = max(finish_times, default=None)
    if not combined.write():
        raise OSError("Could not save final report")
    return combined.summary(), profile_states


def report_digest(path):
    with path.open("rb") as source:
        payload = source.read(1024 * 1024 + 1)
    if len(payload) > 1024 * 1024:
        raise ValueError("Report exceeds the size limit")
    return sha256(payload).hexdigest()


def render_summary(invocation, report, profile_states):
    message = [
        f"## AccessDiff reference run — {report['status']}",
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
    matches = {
        "iss": claims.get("iss") == "https://token.actions.githubusercontent.com",
        "sub": claims.get("sub") == WRITER_OIDC_SUBJECT,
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


def persist(invocation, path):
    phase = "report validation"
    try:
        # Check provenance before requesting a token or opening a Snowflake session.
        report = read_report(invocation.report(path)).summary()
        phase = "writer profile"
        profile = writer_profile(
            tomllib.loads(os.environ.pop("ACCESSDIFF_PROFILE_TOML", ""))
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
                payload = json.dumps(report, ensure_ascii=True, separators=(",", ":"))
                if cursor.execute(IMPORT_SQL, (payload,)).fetchone() != ("ACCEPTED",):
                    raise ValueError("Result store rejected the report")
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
        if report_digest(args.report) != args.sha256:
            raise ValueError("The archived report differs from the assembled report")
        return persist(invocation, args.report)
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
