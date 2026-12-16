# Test a Snowflake access suite

Use the isolated [manual reference fixture](../examples/reference/README.md)
for this example. Install from the repository root. Add the `snowflake`
extra to run tests in Snowflake.

```bash
python -m pip install '.[snowflake]'
```

Keep `profiles.toml`, `connections.toml`, private keys and generated reports
outside the checkout. Use independently provisioned Snowflake users with
restricted reader roles. The [example TOML](../examples/profiles.toml) shows
the fields. Define `a_service`, `a_agent` and `b_service` for the
reference suite. Use the uppercase `ORGANIZATION-ACCOUNT` form and the exact
user, role, warehouse, database, schema and user type for each session.

For local key-pair authentication, give each connection its own named section
in `connections.toml`, with the same alias as the corresponding profile.
Check the suite and its run configuration locally before connecting. The
`validate` command reads the suite, its referenced SQL and the selected
profiles. When supplied, it checks that the named connections match those
profiles. It returns 0 for valid configuration and 2 for an error. You can
run it with the base installation, `python -m pip install .`.

```bash
private_dir="$HOME/.config/baremon-access-regression"
baremon-access-regression validate examples/reference/expectations-v2.yaml \
  --profiles "$private_dir/profiles.toml" \
  --connections "$private_dir/connections.toml"
```

After provisioning the fixture and the connections, run the suite from the
repository root.

```bash
private_dir="$HOME/.config/baremon-access-regression"
baremon-access-regression test examples/reference/expectations-v2.yaml \
  --profiles "$private_dir/profiles.toml" \
  --connections "$private_dir/connections.toml" \
  --report "$private_dir/run-001.json"
```

Use a new report filename on each invocation. For GitHub Actions workload
identity federation, omit `--connections` in the configured runner. Each
[upstream trusted workflow](trusted-snowflake-ci.md) runs its profile with a
separate identity. The [automated lab](../examples/lab/README.md) has its own
parameterized fixture and configuration. It uses `SNOWFLAKE_REGRESSION_LAB_CONFIG`.
The prepared reference workflow uses `SNOWFLAKE_REFERENCE_PROFILE_TOML`.

## Write expectations

A v2 suite declares data, expectations and baseline policy revisions and a
non-empty list of tests. Use a reviewed `SELECT` or `WITH` statement in each
relative SQL file. Baremon Access Regression disables secondary roles, verifies the session
context and runs the test query on the verified cursor.

```yaml
schema_version: 2
revisions:
  data: data-v1
  expectations: expectations-v2
  baseline_policy: team-visibility-v1
tests:
  - id: visible_items
    profile: item_reader
    query: queries/items.sql
    expect:
      kind: rows
      columns: {TEAM_ID: string, ITEM_ID: integer, LABEL: string}
      key: [TEAM_ID, ITEM_ID]
      rows:
        - {TEAM_ID: demo, ITEM_ID: 1, LABEL: null}
  - id: restricted_items
    profile: restricted_reader
    query: queries/items.sql
    control_profile: item_reader
    expect: {kind: denied}
```

Give each test a unique ID. Use lowercase letters, digits, underscores and
hyphens in IDs and profile aliases and start with a letter or digit. If present,
`required_profiles` lists exactly the primary test profiles.

Declare column names as Snowflake returns them, including case. The runner
matches those names and compares exact values by key. Use a one-element
`key` list for a simple key and a longer list for a composite key. Each
expected key must be unique. Use `rows: []` for an empty result and
`null` for SQL NULL. Query projection order and row order can vary.

Declare `string`, `integer`, `decimal`, `float`, `boolean`, `date`,
`time`, `timestamp` or `binary` column types. Use quoted decimals and ISO
date, time and timestamp strings for their corresponding types. Use finite
YAML floats and quoted hexadecimal strings for binary values. Cast other
Snowflake values to a supported result type in the reviewed query.

For `kind: denied`, a confirmed denial passes and a successful query fails,
including an empty result. A confirmed denial fails a row expectation.
A missing-or-not-authorized error requires a positive control with the same
query in a separate verified session. The `control_profile` must use the same
account, database and schema with a distinct reader identity or primary role.
Provide its connection alongside the test connection. Use a reader already
authorized for the query and fully qualified object names to keep name
resolution comparable. Missing or unsuccessful controls, SQL errors,
timeouts and unverified contexts produce execution errors.

The [v2 reference suite](../examples/reference/expectations-v2.yaml) exercises
the synthetic fixture. Existing [v1 suites](../examples/reference/expectations-v1.yaml)
accept positional ticket IDs and contact values. Both suite formats use
[V1 run reports](run-report-v1.md) by default. Select
[V2 run reports](run-report-v2.md) with `--report-version 2` to record attempt
times and runtime versions.

For each row expectation, the verifier requests at most the expected number
of rows plus one from the cursor. An extra row produces a count mismatch.
Budget separately for connector batch downloads and buffering. Connection,
query and result-chunk requests each use explicit time limits.

A CLI invocation reuses connections by profile. It disables secondary roles
and verifies the context on every test cursor. A failed connection or cursor
is discarded so a later test opens and verifies a fresh session.

## Interpret results

| Exit status | Outcome |
| --- | --- |
| `0` | All requested tests pass. |
| `1` | At least one test measures a mismatch in a verified session. |
| `2` | A configuration, connection, context, query or execution error occurs. This takes precedence over a mismatch. |

Use `--profile` to select one identity. That invocation can pass while its
report marks the full suite `INCOMPLETE`. Use the
[coverage rules](run-report-v1.md#coverage-and-outcome) to interpret reports
from independently scheduled jobs. Use `--query-tag` for private Snowflake
correlation. The default prefix is `snowflake-access-check`. Query IDs belong
in restricted storage.

## Compare two reports

Run `baremon-access-regression diff` with sanitized JSON reports from two attempts. The command
accepts V1 and V2 reports, including a V1 baseline and a V2 candidate. The
[offline Streamlit demo](../examples/streamlit/README.md) uses the same
comparison function.

```bash
baremon-access-regression diff examples/reports/v2/pass.json examples/reports/v2/fail.json
baremon-access-regression diff examples/reports/v2/pass.json examples/reports/v2/fail.json --format json
```

The comparison pairs results by profile and test ID. Comparability requires
matching data, expectation, and profile context revisions and matching verified
agent flags for each measured result. The output shows each policy revision, so
the policy under test can change. A test absent from one manifest is a coverage
change. A planned test with `NOT_RUN` is incomplete. Execution errors have their
own outcome.

The JSON output contains `baseline` and `candidate` attempt summaries,
`differences` with reasons for incompatible inputs, and `rows` with the paired
test results, change labels, and reasons. A V1 attempt has null time fields.

| Exit status | Outcome |
| --- | --- |
| `0` | All tests are comparable and each comparison is unchanged, fixed, or still failing. |
| `1` | All tests are comparable and at least one test regressed. |
| `2` | Input is invalid or an execution error, incomplete attempt, coverage change, or incompatible input prevents a full comparison. Valid inputs still produce the requested output. |

## Use the Python API

Load a suite and validate its run settings in Python without establishing a
Snowflake connection.

```python
from pathlib import Path

from baremon_access_regression.runner import RunPlan, validate_run
from baremon_access_regression.suite import Suite, load_suite

private_dir = Path.home() / ".config/baremon-access-regression"
suite: Suite = load_suite(Path("examples/reference/expectations-v2.yaml"))
plan: RunPlan = validate_run(
    suite,
    private_dir / "profiles.toml",
    connections_file=private_dir / "connections.toml",
)
```

`baremon_access_regression.profiles` also provides `Profile` and `load_profiles`.
`baremon_access_regression.session.verify_context(cursor, profile)` disables secondary
roles, checks the session against its profile and returns the server version.
Use `baremon_access_regression.runner.run_case` to execute an expectation on the verified
session. It returns a sanitized outcome and accepts a control profile for
ambiguous access errors.

Use `baremon_access_regression.compare.read_report` and `baremon_access_regression.compare.compare_runs` for
offline comparison. The comparison module uses the standard library and runs
from source on Python 3.11 and 3.12.
