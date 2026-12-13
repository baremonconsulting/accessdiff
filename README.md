# AccessDiff

AccessDiff tests data access in Snowflake. It compares visible tickets and
masked values with versioned expectations in independently verified ordinary
service and agentic SQL sessions.

See the [roadmap](docs/roadmap.md) for planned release milestones.

## Review a policy change in Streamlit

Run the [offline demo](examples/streamlit/README.md) to review synthetic report
pairs, filter regressions, and inspect affected profiles. It runs locally on
Python 3.11 or 3.12.

## Run locally

Use Python 3.12 with venv and pip support. `check-profiles` uses the standard
library. The offline test suite uses a pinned PyYAML wheel for CPython 3.12.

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

## Test a Snowflake access suite

Install the dependencies for live tests with `python -m pip install '.[test]'`.
Use independently provisioned Snowflake users with restricted reader roles.
Copy the [example profile shape](examples/profiles.toml) into a private
`profiles.toml`, using the exact session identifiers returned by Snowflake.
Account names use the uppercase `ORGANIZATION-ACCOUNT` form. For local key-pair
authentication, put each connection in its own named section of a private
Snowflake `connections.toml`, with the same alias as the corresponding
`profiles.toml` entry.

```bash
accessdiff test suite-v1.yaml --profiles profiles.toml --connections connections.toml
```

Without `--connections`, the command uses GitHub OIDC and Snowflake workload
identity federation. The [reference fixture](examples/reference/README.md)
uses protected GitHub environments with one profile per job. Each job specifies
`--profile` to run all cases for that profile. Omit the option for a suite-wide
result. `--query-tag` sets an optional prefix to help find the resulting
Snowflake queries in internal evidence.

A version 1 YAML suite declares `schema_version: 1`, `revisions` (`data`,
`expectations` and `baseline_policy`) and a non-empty list of `tests`. Use the
[versioned fixture suite](examples/reference/expectations-v1.yaml) as an example.
Each test has a unique ID, a profile alias, a relative SQL file under the suite
directory and an expectation with an exact row count, unique ticket IDs and the
expected contact for each ID. IDs and aliases use lowercase letters, digits,
underscores and hyphens, starting with a letter or digit. The optional
`required_profiles` list must cover exactly the profiles used by the tests.
The fixture's optional `controlled_regression` describes a planned policy
change. The test command always compares to the versioned expected rows.

Use reviewed queries with a single `SELECT` or `WITH` statement returning
two columns in order, ticket ID and contact. AccessDiff validates the suite
and required profiles before connecting. For each case, it disables secondary
roles, checks the account, user, primary role, warehouse, database, schema and
agent flag, then queries on that verified connection. It compares exact values,
including masking strings, and prints the test ID and outcome without row data.

| Exit status | Outcome |
| --- | --- |
| `0` | `PASS` for all requested cases. |
| `1` | `FAIL` for at least one result from a verified context. |
| `2` | `ERROR` in configuration, connection, context, query or run completion. This takes precedence over a mismatch. |

Use `--report report.json` to write the [versioned JSON report](docs/run-report-v1.md)
alongside the text output. The report records each test's status, fixture
revisions, verified context flags and coverage of the suite's required profiles.
The contract includes [synthetic examples](examples/reports) for all run outcomes.

To store sanitized reports in Snowflake, install the [versioned result store](examples/results/README.md).
It provides a dedicated import procedure and a read-only projection of
runs, attempts, required profiles and test outcomes.

## GitHub Actions

**Public checks** install the package, run the tests and check the synthetic
configuration on pull requests and pushes to `main`.

**Trusted smoke** is a manual check for an approved commit on `main`. Supply
the full commit SHA as `expected_revision` when dispatching it. It checks out
that revision and records the verified SHA and Python version in the run log.

Both workflows use the example profiles, run without a Snowflake connection,
and grant the workflow token read access to repository contents.

The live workflows receive approved profile metadata from
`ACCESSDIFF_PROFILE_TOML`, an encrypted secret scoped to each identity's
protected GitHub environment. The environment also governs OIDC authentication.

[Trusted Snowflake checks](docs/trusted-snowflake-ci.md) runs the approved
reference suite, assembles sanitized reports for all required profiles and
stores the result in Snowflake even when tests fail.

The [reproducible Snowflake lab](examples/lab/README.md) automates preparation,
two policy regressions, restoration, result verification and cleanup after
one-time setup.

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

## License

AccessDiff is licensed under the [Apache License 2.0](LICENSE).
