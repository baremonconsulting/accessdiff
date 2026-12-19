"""Maintainer-only deployment and readback of the reviewed Streamlit viewer."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

PROFILE_DIGEST = "03c1c7f1f5bf9b8d376fc90b5f3d074f54b38bc9d88a14e60d504c83e8974047"
CLI_INPUT = Path("tests/requirements-snowflake-cli.in")
APP_NAME = "BAREMON_ACCESS_VIEWER"
RUNTIME = "SYSTEM$WAREHOUSE_RUNTIME"
DEPENDENCIES = Path("examples/streamlit/environment.yml")
DEPLOY_MESSAGE = "Streamlit successfully deployed and available under "
RESULTS_ARCHIVE = "49521477619"
ARCHIVE_STATUS = {
    "baseline": "PASS",
    "row-loss": "FAIL",
    "mask-loss": "FAIL",
    "baseline-missing-profile": "INCOMPLETE",
    "restored": "PASS",
}


def expected_cli_version(source):
    requirements = [
        line.strip()
        for line in (source / CLI_INPUT).read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if len(requirements) != 1:
        raise ValueError("Expected one exact deployment CLI requirement")
    name, separator, version = requirements[0].partition("==")
    if (
        name != "snowflake-cli"
        or separator != "=="
        or not version
        or any(character.isspace() for character in version)
    ):
        raise ValueError("Expected an exact Snowflake CLI version pin")
    return version


def command(args, source, environment=None):
    return subprocess.run(
        args,
        cwd=source,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
        timeout=300,
    ).stdout


def load_profile():
    profile = json.loads(os.environ["SNOWFLAKE_STREAMLIT_DEPLOY_PROFILE"])
    encoded = json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()
    if hashlib.sha256(encoded).hexdigest() != PROFILE_DIGEST:
        raise ValueError("Unexpected deployment profile")
    return profile


def verify_trigger():
    expected = {
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_REPOSITORY_ID": "1490453653",
        "GITHUB_REPOSITORY_OWNER_ID": "263133107",
    }
    if any(os.environ.get(key) != value for key, value in expected.items()):
        raise ValueError("Unexpected workflow trigger")


class Snow:
    def __init__(self, source, profile, issue_token):
        self.source = source
        self.profile = profile
        self.issue_token = issue_token
        self.executable = Path(sys.executable).parent / "snow"
        self.environment = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("SNOWFLAKE_", "ACTIONS_ID_TOKEN_REQUEST_"))
            # Historical profile-name mapping: never forward its value.
            and key != "ACD10_SNOWFLAKE_DEPLOY_PROFILE"
        }
        self.environment.update(
            {f"SNOWFLAKE_{key.upper()}": value for key, value in profile.items()}
        )
        self.environment.update(
            SNOWFLAKE_AUTHENTICATOR="WORKLOAD_IDENTITY",
            SNOWFLAKE_WORKLOAD_IDENTITY_PROVIDER="OIDC",
        )

    def run(self, *args):
        environment = dict(
            self.environment, SNOWFLAKE_TOKEN=self.issue_token(self.profile["account"])
        )
        return json.loads(
            command(
                [
                    self.executable,
                    *args,
                    "--temporary-connection",
                    "--secondary-roles",
                    "NONE",
                    "--format",
                    "json",
                    "--silent",
                ],
                self.source,
                environment,
            )
        )

    def query(self, statement):
        return self.run("sql", "--query", statement)


def verify_results(snow, namespace):
    views = snow.query(f"SHOW VIEWS LIKE 'RESULTS_V2' IN SCHEMA {namespace}")
    if not any(
        row["name"] == "RESULTS_V2" and str(row["is_secure"]).lower() == "true"
        for row in views
    ):
        raise ValueError("The secure results view is missing")

    expected = {
        f"snowflake-regression-{RESULTS_ARCHIVE}-{suffix}": status
        for suffix, status in ARCHIVE_STATUS.items()
    }
    ids = ", ".join(f"'{run_id}'" for run_id in expected)
    rows = snow.query(
        "SELECT RUN_ID, SCHEMA_VERSION, RUN_STATUS, COUNT(*) AS RESULT_COUNT,"
        " COUNT(DISTINCT PROFILE) AS PROFILE_COUNT"
        f" FROM {namespace}.RESULTS_V2 WHERE RUN_ID IN ({ids}) AND ATTEMPT = 1"
        " GROUP BY RUN_ID, SCHEMA_VERSION, RUN_STATUS"
    )
    actual = {
        (
            row["RUN_ID"],
            row["SCHEMA_VERSION"],
            row["RUN_STATUS"],
            row["RESULT_COUNT"],
            row["PROFILE_COUNT"],
        )
        for row in rows
    }
    if len(rows) != len(expected) or actual != {
        (run_id, 2, status, 3, 3) for run_id, status in expected.items()
    }:
        raise ValueError("The approved V2 results archive did not match")


def read_live_app(snow, app, profile):
    (metadata,) = snow.query(f"DESCRIBE STREAMLIT {app}")
    if (
        metadata["runtime_name"],
        metadata["main_file"],
        metadata["query_warehouse"],
    ) != (RUNTIME, "snowflake_app.py", profile["warehouse"]):
        raise ValueError("Unexpected live Streamlit runtime or warehouse")
    stage = str(metadata["live_version_location_uri"]).lower().rstrip("/")
    if not stage.startswith("snow://streamlit/") or not stage.endswith(
        "/versions/live"
    ):
        raise ValueError("No versioned live stage")
    grants = sorted(
        (
            row["privilege"],
            row["granted_to"],
            row["grantee_name"],
            str(row["grant_option"]),
        )
        for row in snow.query(f"SHOW GRANTS ON STREAMLIT {app}")
    )
    owners = [
        name
        for privilege, grantee, name, _ in grants
        if privilege == "OWNERSHIP" and grantee == "ROLE"
    ]
    if owners != [profile["role"]]:
        raise ValueError("Unexpected live Streamlit owner")
    return stage, metadata.get("url_id"), grants


def main(source):
    phase = "workflow and revision"
    try:
        verify_trigger()
        operation = os.environ.get("STREAMLIT_DEPLOY_OPERATION")
        if operation not in ("deploy", "update", "smoke", "verify"):
            raise ValueError("Unexpected deployment operation")
        revision = command(["git", "rev-parse", "HEAD"], source).strip()
        approved_revision = os.environ.get("STREAMLIT_DEPLOY_REVISION", "")
        if revision != os.environ["GITHUB_SHA"] or (
            (operation in ("update", "smoke") or approved_revision)
            and revision != approved_revision
        ):
            raise ValueError("Unexpected application source revision")
        if command(["git", "status", "--porcelain"], source).strip():
            raise ValueError("Unexpected changes in the application checkout")
        dependency_digest = hashlib.sha256(
            (source / DEPENDENCIES).read_bytes()
        ).hexdigest()
        sys.path.insert(0, str(source / "src"))
        from baremon_access_regression.session import (
            github_id_token,
            secondary_roles_disabled,
        )

        phase = "deployment configuration"
        cli_version = expected_cli_version(source)
        profile = load_profile()
        snow = Snow(source, profile, github_id_token)
        if (
            command([snow.executable, "--version"], source).strip()
            != f"Snowflake CLI version: {cli_version}"
        ):
            raise ValueError("Unexpected Snowflake CLI version")

        phase = "Snowflake context"
        (context,) = snow.query(
            "SELECT UPPER(CURRENT_ORGANIZATION_NAME() || '-' || CURRENT_ACCOUNT_NAME()) AS ACCOUNT_NAME,"
            " CURRENT_USER() AS USER_NAME, CURRENT_ROLE() AS ROLE_NAME, CURRENT_DATABASE() AS DATABASE_NAME,"
            " CURRENT_SCHEMA() AS SCHEMA_NAME, CURRENT_WAREHOUSE() AS WAREHOUSE_NAME,"
            " TO_VARCHAR(CURRENT_SECONDARY_ROLES()) AS SECONDARY_ROLES"
        )
        if any(
            context[f"{key.upper()}_NAME"] != value for key, value in profile.items()
        ):
            raise ValueError("Unexpected Snowflake context")
        if not secondary_roles_disabled(context["SECONDARY_ROLES"]):
            raise ValueError("Unexpected secondary roles")

        namespace = f"{profile['database']}.{profile['schema']}"
        app = f"{namespace}.{APP_NAME}"
        phase = "approved results archive"
        verify_results(snow, namespace)

        previous = None
        previous_url = None
        if operation in ("verify", "smoke"):
            phase = "live application URL"
            resource_url = snow.run("streamlit", "get-url", app)["message"]
        else:
            if operation == "update":
                phase = "live target before Streamlit update"
                previous = read_live_app(snow, app, profile)
                previous_url = snow.run("streamlit", "get-url", app)["message"].strip()
                options = ("--replace",)
            else:
                phase = "first Streamlit deployment"
                names = snow.query(
                    f"SHOW STREAMLITS LIKE '{APP_NAME}' IN SCHEMA {namespace}"
                )
                if any(item["name"] == APP_NAME for item in names):
                    raise ValueError("The target application already exists")
                options = ()
            phase = "Streamlit deployment or update"
            response = snow.run(
                "streamlit",
                "deploy",
                "regression_viewer",
                "--env",
                f"query_warehouse={profile['warehouse']}",
                *options,
            )
            message = response["message"]
            if not message.startswith(DEPLOY_MESSAGE):
                raise ValueError("Snowflake CLI did not return an application URL")
            resource_url = message.removeprefix(DEPLOY_MESSAGE)

        url = urlsplit(resource_url.strip())
        if (
            url.scheme != "https"
            or url.username
            or not (url.hostname or "").endswith(
                (".snowflake.com", ".snowflakecomputing.com")
            )
            or unquote(url.fragment) != f"/streamlit-apps/{app}"
        ):
            raise ValueError("Snowflake CLI returned an unexpected application URL")

        phase = "live metadata readback"
        current = read_live_app(snow, app, profile)
        if previous is not None and (
            current != previous or url.geturl() != previous_url
        ):
            raise ValueError(
                "The Streamlit update changed the live object or its access"
            )
        if operation == "smoke":
            phase = "headless Streamlit startup"
            response = snow.run("streamlit", "execute", app)
            if response["message"] != f"Streamlit {app} executed.":
                raise ValueError("Snowflake CLI did not confirm the headless execution")
    except Exception:
        # Workflow logs are public. Keep provider replies, identifiers and authentication local to the job.
        raise SystemExit(
            f"Streamlit viewer deployment check failed at {phase}. Reconcile live state before retrying."
        ) from None

    receipt = {
        "status": "Streamlit viewer metadata verified",
        "source_revision": revision,
        "dependency_manifest_sha256": dependency_digest,
        "snowflake_cli": cli_version,
        "runtime": RUNTIME,
        "operation": operation,
        "reference_archive": RESULTS_ARCHIVE,
        "schema_version": 2,
        "app_url_sha256": hashlib.sha256(url.geturl().encode()).hexdigest(),
    }
    if operation == "smoke":
        receipt["headless_startup"] = True
    print(json.dumps(receipt))


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
