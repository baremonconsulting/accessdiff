# AccessDiff

AccessDiff is a project for regression testing data access in Snowflake. This
initial baseline installs a Python CLI and checks the shape of fictitious
profiles for ordinary service and agentic SQL sessions.

## Run locally

Use Python 3.12 with venv and pip support. The build backend is pinned in `pyproject.toml`, and the CLI
has no runtime dependencies. The reference-fixture tests use a pinned PyYAML
wheel for CPython 3.12.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install .
python -m pip install --only-binary=:all: --require-hashes -r tests/requirements-reference.txt
accessdiff check-profiles examples/profiles.toml
python -m unittest discover -s tests -v
```

The example uses a common role and separate identities. Each entry supplies
`account`, `user`, `user_type`, `role`, `warehouse`, `database` and `schema`.
The command checks these fields locally. It prints a count on success and exits
with status 2 when the file is unreadable or invalid.

## GitHub Actions

**Public checks** install the package, run the tests and check the synthetic
configuration on pull requests and pushes to `main`.

**Trusted smoke** is a manual check for an approved commit on `main`. Supply
the full commit SHA as `expected_revision` when dispatching it. It checks out
that revision and records the verified SHA and Python version in the run log.

Both workflows use the example profiles, run without a Snowflake connection,
and grant the workflow token read access to repository contents.

For the later live pilot, each approved profile will come from
`ACCESSDIFF_PROFILE_TOML`, an encrypted secret scoped to that identity's
protected GitHub environment. Store connection metadata in the profile.
Configure authentication separately within the environment. The bootstrap
workflows use no Snowflake profiles or credentials from the environment.

## Snowflake feasibility pilot

Use **ACD-3 Snowflake pilot** from an approved commit on `main`. The two jobs
use environment-scoped profiles for independent `SERVICE` and `SERVICE_AGENT`
connections authenticated through GitHub OIDC and Snowflake workload identity
federation. Configure `ACCESSDIFF_PROFILE_TOML` with exactly one matching
`profiles.service` or `profiles.service_agent` entry in each environment.

The pilot is scoped to an isolated synthetic fixture. It verifies the primary
role, disabled secondary roles and agent flag before querying the same ticket
through that session. The service profile must see the reference contact value,
and the agent profile must see the exact mask. GitHub logs report the result and
tool versions. A query tag based on the run ID, attempt and profile lets the
administrator obtain query IDs in Snowflake for the internal test record.

## Reference fixture

The [ACD-4 reference fixture](examples/reference/README.md) defines versioned
synthetic tickets, expected access results and a controlled policy change.
