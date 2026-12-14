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
private_dir="$HOME/.config/accessdiff"
accessdiff validate examples/reference/expectations-v1.yaml \
  --profiles "$private_dir/profiles.toml" \
  --connections "$private_dir/connections.toml"
```

After provisioning the fixture and the connections, run the suite from the
repository root.

```bash
private_dir="$HOME/.config/accessdiff"
accessdiff test examples/reference/expectations-v1.yaml \
  --profiles "$private_dir/profiles.toml" \
  --connections "$private_dir/connections.toml" \
  --report "$private_dir/run-001.json"
```

Use a new report filename on each invocation. For GitHub Actions workload
identity federation, omit `--connections` in the configured runner. Each
[upstream trusted workflow](trusted-snowflake-ci.md) runs its profile with a
separate identity. The [automated lab](../examples/lab/README.md) has its own
parameterized fixture and configuration. It uses `ACCESSDIFF_LAB_CONFIG`.
The original upstream reference workflows use `ACCESSDIFF_PROFILE_TOML`.

## Write expectations

A v1 suite declares `schema_version: 1`, data, expectations and baseline
policy revisions, and a non-empty list of tests. Start from the
[reference suite](../examples/reference/expectations-v1.yaml). Each test
names a profile, a unique ID, a relative SQL file under the suite directory,
and the exact row count, unique ticket IDs and contact value for each ID.
Use lowercase letters, digits, underscores and hyphens in IDs and aliases
and start with a letter or digit. When specified, `required_profiles` covers
exactly the profiles used by the tests. The optional `controlled_regression`
documents a planned fixture change. The comparison uses the versioned expected
rows in every phase.

Use a reviewed `SELECT` or `WITH` statement returning ticket ID and contact
in that order. AccessDiff validates the suite and profiles, disables secondary
roles, verifies the session context, and runs the query on that same
connection. Results compare exact values, including the masking string.

## Interpret results

| Exit status | Outcome |
| --- | --- |
| `0` | All requested tests pass. |
| `1` | At least one test measures a mismatch in a verified session. |
| `2` | A configuration, connection, context, query or execution error occurs. This takes precedence over a mismatch. |

Use `--profile` to select one identity. That invocation can pass while its
report marks the full suite `INCOMPLETE`. Use the
[report contract](run-report-v1.md) to interpret coverage and assemble
independently scheduled jobs. Optionally add a `--query-tag` for private
Snowflake evidence. Query IDs belong in restricted storage.

## Use the Python API

Load a suite and validate its run settings in Python without establishing a
Snowflake connection.

```python
from pathlib import Path

from accessdiff.runner import RunPlan, validate_run
from accessdiff.suite import Suite, load_suite

private_dir = Path.home() / ".config/accessdiff"
suite: Suite = load_suite(Path("examples/reference/expectations-v1.yaml"))
plan: RunPlan = validate_run(
    suite,
    private_dir / "profiles.toml",
    connections_file=private_dir / "connections.toml",
)
```

`accessdiff.profiles` also provides `Profile` and `load_profiles`.
`accessdiff.session.verify_context(cursor, profile)` disables secondary
roles, checks the session against its profile and returns the server version.
Run the test query on the verified cursor.
`accessdiff.evaluation.deviation(rows, case.contacts)` compares its rows
with the case's exact expectations and returns a diagnostic code or `None`.
