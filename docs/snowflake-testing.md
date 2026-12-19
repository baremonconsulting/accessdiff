# Test a Snowflake access suite

This guide follows the development checkout on `main`. For the released
v0.1.0 CLI, follow the
[released installation](../README.md#install-the-released-version) and the
[v0.1.0 guide](https://github.com/baremonconsulting/baremon-access-regression/blob/v0.1.0/docs/snowflake-testing.md).
For development, install from the checkout that corresponds to your intended
revision and use the matching
[supported environment](../README.md#supported-environments).

For a first single-table test and local template validation, start with the
[user quickstart](quickstart.md).

Use the isolated [manual reference fixture](../examples/reference/README.md)
for this example. Install from the repository root. Add the `snowflake`
extra to run tests in Snowflake. The
[dependency matrix](ci-supply-chain.md#dependency-range-policy) records
the supported metadata bounds and the exact protected live CI combination.

```bash
python -m pip install '.[snowflake]'
```

## Scope and limitations

The session and result boundaries below apply to the released v0.1.0 CLI and
this development checkout.

- A `PASS` is evidence that a selected query met its declared expectation in
  the checked direct SQL session. The result is an exact row match or expected
  denial confirmed under the runner's documented criteria. `FAIL` records a
  measured mismatch, and `ERROR` records a connection, context, query or other
  operational failure. A suite `PASS` requires every planned test to pass and
  no run-level error. Missing terminal results or a run-level error make the
  suite `INCOMPLETE`, even when a selected profile passes.
- Every test checks the account, user, primary role, warehouse, database, schema
  and agent-active flag with secondary roles disabled, then uses that verified
  cursor for the query. The [profile declaration](#profiles-and-session-context)
  supplies the expected flag. The Snowflake user catalog type and the actual
  Cortex Agent execution path are outside this verification.
- Use [synthetic control rows](#synthetic-control-rows) for exact expected values.
  Version-controlled YAML is an input containing those values. Real personal,
  customer and other sensitive values belong outside the suite and repository.
- Compare attempts with matching declared data, expectation and profile context
  revisions, planned tests and verified agent flags. Maintain those revision
  labels against the underlying inputs. The comparison does not independently
  establish equality of live data, queries or the entire effective access model.
- Treat the `SELECT`/`WITH` prefix check and single-statement constraint as
  limited input validation. They are not a security sandbox. Use reviewed SQL
  from a trusted source revision and dedicated, least-privilege test identities
  in an authorized isolated environment.
- The resulting evidence covers the chosen identities, queries and expectations.
  Account-wide access discovery, exhaustive privilege or policy coverage,
  end-to-end Cortex Agent evaluation and regulatory compliance certification are
  outside its scope.

## Profiles and session context

Keep `profiles.toml`, `connections.toml`, private keys and generated reports
outside the checkout. Use independently provisioned Snowflake users with
restricted reader roles. The [example TOML](../examples/profiles.toml) shows
the fields. Define `a_service`, `a_agent` and `b_service` for the
reference suite. Use the uppercase `ORGANIZATION-ACCOUNT` form and the exact
expected user, role, warehouse, database and schema for each session.

`user_type` declares the intended profile and determines the expected value of
`IS_AGENT_ACTIVATED` after conversion to Boolean.

| Profile `user_type` | Expected agent-active flag |
| --- | --- |
| `SERVICE` | `false` |
| `SERVICE_AGENT` | `true` |

The runner verifies the actual flag together with the other session fields. It
requires the flag to match the declaration before executing the test query.
This check does not read the user's catalog `TYPE`. Snowflake can mark an
execution context agent-active through several supported entry points, so the
flag alone cannot establish that catalog type or prove that a Cortex Agent
executed the query. Establish the intended user and privileges separately when
provisioning the lab. See [Snowflake agent identity](https://docs.snowflake.com/en/user-guide/agent-identity)
and [IS_AGENT_ACTIVATED](https://docs.snowflake.com/en/sql-reference/functions/is_agent_activated).

For local key-pair authentication, give each connection its own named section
in `connections.toml`, with the same alias as the corresponding profile. The
[placeholder connection template](../examples/connections.toml) matches the
ordinary `service` profile used by the single-table quickstart.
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

On each invocation, use a new report filename in an existing writable directory
on a filesystem that supports hard links. See the
[report filesystem requirements](run-report-v1.md#report-output-filesystem).
For GitHub Actions workload identity federation, omit `--connections` in the
configured runner. Each
[upstream trusted workflow](trusted-snowflake-ci.md) runs its profile with a
separate identity. The [automated lab](../examples/lab/README.md) has its own
parameterized fixture and configuration. It uses `SNOWFLAKE_REGRESSION_LAB_CONFIG`.
The prepared reference workflow uses `SNOWFLAKE_REFERENCE_PROFILE_TOML`.

## Write expectations

A separate [aggregate and range expectation design](aggregate-expectations-design.md)
describes a proposed future suite version. The current suite reader accepts
the existing exact-row and denial expectations.

A v2 suite declares data, expectations and baseline policy revisions and a
non-empty list of tests. Use a reviewed `SELECT` or `WITH` statement in each
relative SQL file. Baremon Access Regression disables secondary roles, verifies the session
context and runs the test query on the verified cursor.

### Synthetic control rows

Have the data owner prepare a small synthetic fixture with stable non-sensitive
keys and intentionally chosen dummy values. Define the expected visible keys,
column types and exact values separately for each test profile. Include a known
control outcome for the behavior you want to detect. Keep the fixture and
expectations under revision control.

For example, the [reference fixture](../examples/reference/README.md) uses
`A-001` with the dummy contact `synthetic-a-one` for the ordinary service and
`***MASKED***` for the agent-active profile. A separate Team B control checks
an unaffected part of the fixture. Losing a key, returning the wrong mask,
returning SQL NULL, returning no rows and being denied access have distinct
expectations or outcomes. Derive and review the intended expectations before
executing the suite.

The YAML below uses only invented item data. Versioned expectations contain
literal values even when the generated report is sanitized. Never commit actual
customer records, personal identifiers, production secrets or other protected
values as test inputs or expectations. Use synthetic values that exercise the
same policy behavior instead.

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
matches those names and compares exact values by key. The result contract covers
those declared columns and supported values received from the connector. Full
physical SQL schema and metadata validation are outside that contract. Use a one-element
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
resolution comparable. Arrange comparable operating conditions for both
sessions, including the warehouse, and record their verified contexts. The
confirmation classifies the observed denial for that test under the documented
criteria. A general determination of the cause of an access error is outside
that classification. Missing or unsuccessful controls, SQL errors, timeouts and
unverified contexts produce execution errors.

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

## Assemble and store reports from separate CI jobs

**Development checkout (unreleased).** The `merge` and `store` CLI commands
are available on `main`. The released v0.1.0 CLI does not have these subcommands.
Install the development package from the reviewed revision used by the trusted CI. The
YAML suite and explicitly declared profile types form the expected test
manifest. Obtain these inputs, the run ID, attempt and revision labels from
trusted CI configuration. Keep them independent of downloaded profile
artifacts.

Each profile job selects its own identity using `test --profile`. Keep its
sanitized report in `report.json` and its actual process exit code in
`exit-code.txt` (a single line containing `0`, `1` or `2`). Archive both even
when a test fails. The following Bash fragments illustrate a shared plan
for the synthetic reference suite. Use the same `plan` arguments in every
job, with the run ID, attempt and policy revision supplied by that job's
trusted orchestration.

```bash
plan=(examples/reference/expectations-v2.yaml
  --run-id synthetic-ci-001 --attempt 1 --report-version 2
  --tool-revision "$(git rev-parse HEAD)"
  --policy-revision team-visibility-v1 --context-revision example-context-v1)
profile_types=(--profile-type a_service=SERVICE
  --profile-type a_agent=SERVICE_AGENT --profile-type b_service=SERVICE)
```

In a protected reader job, set `profile` to its planned alias, `artifact_dir`
to a new output directory and `reader_profiles` to its authorized profile
file. Capture the outcome before submitting the artifact to the trusted
merge job. These example commands use the already configured workload
identity for that job.

```bash
mkdir -p "$artifact_dir"
code=0
baremon-access-regression test "${plan[@]}" \
  --profile "$profile" --profiles "$reader_profiles" \
  --report "$artifact_dir/report.json" || code=$?
printf '%s\n' "$code" > "$artifact_dir/exit-code.txt"
```

Merge in a job that has the trusted suite and downloaded profile directories.
Supply the expected type of every primary test profile exactly once. A
control-only profile has no independent report shard. The producer version
must also match. It defaults to the installed package version, and can be
pinned explicitly with `--tool-version` for historical reports.

```bash
merge_code=0
baremon-access-regression merge "${plan[@]}" "${profile_types[@]}" \
  --artifact a_service=artifacts/a_service \
  --artifact a_agent=artifacts/a_agent \
  --artifact b_service=artifacts/b_service \
  --report merged.json > merge-receipt.json || merge_code=$?
```

`merge` checks shard identity, attempt, source and suite revisions, manifest,
verified context and exit markers using the shared report assembler. Missing
or invalid shards retain their planned `NOT_RUN` tests. The resulting
`INCOMPLETE` report is evidence that the full suite did not produce a verdict.
The command reserves a new report path and emits a JSON receipt with its
SHA-256, profile states and received shard hashes. Both V1 and V2 are supported.
Each archived report, including the merged report, must fit in 1 MiB. An
oversized result returns code `2` without a valid receipt for `store`.
The outcome exits are `0` for `PASS`, `1` for `FAIL`, and `2` for `ERROR`,
`INCOMPLETE` or a command error. A successful write has a receipt even for a
nonzero outcome. Archive the report and pass its digest from the trusted merge
job to the protected writer.

Run `store` only using a dedicated ordinary service writer configured for an
[authorized result store](../examples/results/README.md). Provide a TOML file
with exactly one writer profile and a distinct alias. The writer's configured
database and schema determine the import target. The command accepts a named
connection file with `--connections` for local authentication or uses the
configured workload identity when it is omitted. Keep all connection material
in restricted storage. The database administrator provisions the separate
writer and viewer permissions in advance.

```bash
report_sha256=$(python -c 'import json; print(json.load(open("merge-receipt.json"))["report_sha256"])')
store_code=0
baremon-access-regression store "${plan[@]}" "${profile_types[@]}" \
  --report merged.json --sha256 "$report_sha256" \
  --writer-profiles "$writer_profiles" > store-receipt.json || store_code=$?
```

Only run the writer step when the trusted merge job produced a valid report
and receipt. `store` verifies the digest and full expected manifest before
connecting. It enables autocommit for the dedicated writer session and verifies
its configured context on the same cursor used for the bound, versioned import.
See the [Snowflake Connector for Python API](https://docs.snowflake.com/en/developer-guide/python-connector/python-connector-api)
for connector behavior. The JSON receipt contains `stored: true` and
the report SHA-256 after acceptance. The exit code reflects the stored outcome
using the same `0/1/2` mapping. A storage error returns `2` without a success
receipt. Preserve the merge and store exit codes when gating the CI result,
and retain evidence for nonpassing attempts. If the writer loses its receipt,
retry the same verified report and digest. The result views deduplicate
identical replays. Use the independently authorized viewer to read back the
stored attempt.

The offline reproduction exercises both public commands using synthetic
profile reports, the versioned import handlers and the local result-view
harness. From a clean development checkout with the
[locked test tools](trusted-snowflake-ci.md#reproduce-from-a-clean-checkout)
installed, run:

```bash
python -m unittest discover -s tests -p test_report_commands.py -v
```

## Export JUnit XML for CI

**Development checkout (unreleased).** The `junit` CLI command on `main`
converts a validated, sanitized V1 or V2 JSON report offline. Use the
development installation for this export. The original JSON remains
available as the full run summary.
For CI jobs that collect separate profiles, convert the assembled report so
the XML represents the entire planned attempt.

```bash
baremon-access-regression junit examples/reports/v2/pass.json --output junit.xml
```

The output has one suite and one testcase for each planned profile and test ID.
Testcases are ordered by profile and test ID. Their class names have the form
`baremon_access_regression.<profile>`. Use reviewed, non-sensitive aliases in the
suite and profiles, as required by the JSON report contract.

| JSON result | JUnit testcase |
| --- | --- |
| `PASS` | No failure, error or skipped element |
| `FAIL` | `failure` with the fixed deviation diagnostic |
| `ERROR` | `error` with the fixed operational diagnostic |
| `NOT_RUN` | `skipped` with message `NOT_RUN` |

An `INCOMPLETE` report also contains a reserved run-level testcase named
`__run__` in class `baremon_access_regression.run`, with a run error
(`CONFIGURATION_ERROR`, `INTERRUPTED` or `INCOMPLETE`). This makes even a
skipped-only or empty attempt unsuccessful in JUnit. The suite and root counts
include this additional testcase. Suite properties retain `report_status`,
`planned_tests` and `report_schema_version`.

V2 includes an attempt timestamp and elapsed seconds when the corresponding
timestamps are known. Per-test timings and unknown timestamps are omitted.
The XML includes only sanitized aliases, outcome codes, aggregate counts and
known attempt timing. It omits SQL, source or expected values, query IDs,
connection details, runtime versions, run IDs and revision labels.

The command writes a new XML file atomically and leaves both the input JSON and
any existing output file intact. It rejects internal or invalid JSON reports.
Use an existing writable output directory on a filesystem that supports hard
links. See [report output requirements](run-report-v1.md#report-output-filesystem).

| Exit status | Outcome |
| --- | --- |
| `0` | `PASS`; JUnit XML written. |
| `1` | `FAIL`; JUnit XML written. |
| `2` | `ERROR` or `INCOMPLETE` with XML written, or conversion/write failure with no new output. |

Capture the exit code so CI can publish both artifacts even for unsuccessful
outcomes. For example, after a trusted merge job has produced `merged.json`:

```bash
junit_code=0
baremon-access-regression junit merged.json --output junit.xml || junit_code=$?
# Archive merged.json and the new junit.xml, if created, even on failure.
# Gate the job on the original run/merge result and the JUnit conversion result.
```

Run the offline projection tests from the development checkout with the
[locked test tools](trusted-snowflake-ci.md#reproduce-from-a-clean-checkout):

```bash
python -m unittest discover -s tests -p test_junit_command.py -v
```

## Inspect a mismatch locally

The development CLI offers a private diagnostic mode for an authorized
operator working with a synthetic fixture and a separately configured named
local connection. Use `--local-details keys` on the existing local `test`
invocation to see the keys absent from the returned sample, unexpected and
duplicate keys, and names of differing columns for matched keys. Column-name
mismatches also identify missing, unexpected and duplicate column names.

Choose `--local-details values` explicitly if the operator needs the compared
expected and returned values of differing cells with an unambiguous matching
key. An invalid returned value type is described without echoing that value.
Unexpected rows are identified by their keys. The mode uses only the rows
already fetched by the test. When the expected-row-count-plus-one sentinel
is reached, the diagnostic describes the bounded sample and the full set of
missing or excess keys remains unverified. A success with an expected denial
does not fetch rows for display. Operational errors retain their sanitized
diagnostic.

The details appear on standard error in addition to the ordinary CLI status.
An unavailable diagnostic stream leaves the measured result intact.
For example, a synthetic mismatch in an item label can show differing column
`LABEL` for key `(1,)`. The explicit values mode can also show the synthetic
expected label and its differing returned value. This information may be
sensitive, including the key values in the keys mode. Use the mode in a
restricted local terminal or protect any captured output. The CLI requires a
named local connection and rejects the mode when `GITHUB_ACTIONS=true` or
`CI=true` or `CI=1` is set. Keep captured details out
of public logs, report artifacts, shared CI jobs and the repository.

Both modes preserve the usual test outcome, exit status, query scope and
sanitized [V1](run-report-v1.md) and [V2](run-report-v2.md) JSON report contract.
Use the ordinary test mode for CI and report generation.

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
matching known data, expectation and profile context revision labels, matching
required profiles and planned tests, and matching verified agent flags for each
measured result. The output shows each policy revision, so the policy under test
can change. These revision labels are supplied by the suite or the caller.
Maintain them against the actual fixture data, reviewed queries, expectations
and profile configuration. Matching labels alone cannot prove the underlying
inputs or effective privileges stayed the same. Record the reviewed tool
revision and the actual applied policy separately. A test absent from one
manifest is a coverage change. A planned test with `NOT_RUN` is incomplete.
Execution errors have their own outcome.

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
offline comparison. The comparison module uses the standard library and the
main source checkout is tested on Python 3.11, 3.12 and 3.13 in the offline
viewer matrix. Installing the full CLI package requires Python 3.12 or newer.
