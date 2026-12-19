# Reproduce Baremon Access Regression

The current published release is [v0.1.0](https://github.com/baremonconsulting/baremon-access-regression/releases/tag/v0.1.0),
released on 2026-12-17. Use a clean checkout of the revision under test and
record the full commit SHA, Python version and package version in the
reproduction notes. The release tag and published checksums identify the
released source and distributions. The offline example below uses the release
wheel and the matching tagged examples. The `main` branch builds the unreleased
`0.2.0.dev0`. Qualify a development candidate using its own approved revision
and recorded version.

## Compare synthetic reports offline

For a five-command introduction, use the [README offline demo](../README.md#install-the-released-version).
This walkthrough also records the source revision and validates a suite.

Use CPython 3.12 or 3.13 on Linux x64 for the qualified v0.1.0 reproduction.
See the [supported environments](../README.md#supported-environments) for the
separate development matrix. Installation needs package access. The example
comparisons run locally with the bundled reports.

```bash
git clone https://github.com/baremonconsulting/baremon-access-regression.git
cd baremon-access-regression
git switch --detach v0.1.0
git rev-parse HEAD
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install \
  'https://github.com/baremonconsulting/baremon-access-regression/releases/download/v0.1.0/baremon_access_regression-0.1.0-py3-none-any.whl#sha256=9c949016728d06d0f004883aeacfd023428c71fc430f4204081f009f44bd97eb'
baremon-access-regression --version
baremon-access-regression validate examples/quickstart/items.yaml \
  --profiles examples/profiles.toml
baremon-access-regression diff examples/reports/v2/pass.json examples/reports/v2/fail.json
```

For an unpublished release candidate, detach at the approved full SHA in
place of the tag and install from that checkout with `python -m pip install .`
in place of the published-wheel command. Record the candidate revision and
version. The last command prints the two Team A regressions and exits 1.
Compare the same baseline with `pass.json` for exit 0, with `mask-loss.json`
for the agent-only regression, or with `error.json` for execution error and
exit 2. See [the comparison guide](snowflake-testing.md#compare-two-reports)
and the [offline Streamlit demo](../examples/streamlit/README.md).

## Scope and limitations

A test `PASS` covers a selected query in its verified direct SQL session and
an exact match to the expected rows and values or an expected denial confirmed
under the runner's documented criteria. A measured mismatch is `FAIL`, and an
operational error is `ERROR`. A suite `PASS` requires every planned test to pass
and no run-level error. Missing terminal results or a run-level error make the
suite `INCOMPLETE`, even when a selected profile passes.

The runner checks the account, user, primary role, warehouse, database, schema
and agent-active flag on the test session with secondary roles disabled.
The profile's `user_type` declares the expected `IS_AGENT_ACTIVATED` value
(`SERVICE` false, `SERVICE_AGENT` true). Snowflake supports multiple agent-active
execution contexts. The runner does not check the catalog user type or establish
that a Cortex Agent executed the query.

Use stable synthetic control keys and dummy values for the exact expectations
stored in YAML. Keep actual personal, customer and other sensitive values out
of the repository. Hold fixture data, expectations, reviewed queries and
profile settings fixed across the policy comparison. The comparison relies on
matching declared revision labels, planned tests and verified flags. Those
labels require independent maintenance against the inputs.

The `SELECT`/`WITH` prefix and single-statement checks are limited input
validation. The runner provides no security sandbox. Use trusted reviewed SQL
and dedicated least-privilege test identities in an isolated environment. The
evidence covers the tests chosen for the lab.
Whole-account access audits, exhaustive access-model coverage, Cortex Agent
end-to-end evaluation and compliance assessment are outside that scope.

See the [full scope and limitations](snowflake-testing.md#scope-and-limitations),
[profile fields](snowflake-testing.md#profiles-and-session-context) and
[synthetic-row pattern](snowflake-testing.md#synthetic-control-rows).

## Exercise an isolated Snowflake lab

Use a dedicated Snowflake Enterprise Edition or higher lab with synthetic
data and a separate query warehouse. Prepare it with the
[automated lab procedure](../examples/lab/README.md#one-time-setup).
That procedure describes the restricted environment configuration, GitHub
workload identity federation, the account and schema checks, and the cleanup
boundaries. Retain the identity configuration in restricted storage.

The lab owner manages the fixture and policies. The reader identities
use separate logins and share a restricted role. They are Team A `SERVICE`,
Team A `SERVICE_AGENT`, and the Team B `SERVICE` control. A separate results writer
invokes the import procedures. A separate readback identity reads the secure
result views. The Streamlit owner reads the secure V2 projection with an app
owner role, and the person reviewing the app uses a role with app access.

1. Install the release candidate on a fresh checkout. The live CI jobs use
   Python 3.12 and Snowflake Connector for Python 5.3.0. Use Snowflake CLI
   3.34.0 for the [warehouse-runtime viewer](../examples/streamlit/README.md#stored-runs-in-snowflake).
2. On the prepared GitHub repository, run **Snowflake access regression lab**
   with `operation=exercise`, `expected_revision` set to the full approved SHA
   at the tip of `main`, and `config_sha256` set to the digest from:

   ```bash
   python -m examples.lab fingerprint "$HOME/.config/baremon-access-regression/lab.toml"
   ```

   Use the path to your reviewed lab configuration if you saved it elsewhere.
   Select `retain_for_viewer=true` to keep that run's results through app review.
3. Save the run ID, source SHA, phase observations and readback receipt.
   The baseline and both restored phases pass for all three profiles.
   `row-loss` produces `ROW_COUNT_MISMATCH` for both Team A profiles.
   `mask-loss` produces `ROW_VALUES_MISMATCH` for the Team A agent profile.
   Team B passes every phase. The receipts record client and server versions
   and the reports carry the verified agent flags.

Use the [scope and limitations](#scope-and-limitations) when interpreting the
exercise. Keep connection details, query IDs and raw provider output in restricted
storage. Share only synthetic examples and approved sanitized result summaries.

### Review in Streamlit and clean up

Deploy or select the [warehouse-runtime viewer](../examples/streamlit/README.md#stored-runs-in-snowflake)
in the isolated app scope. Ensure its current schema exposes the secure
`RESULTS_V2` view for this exercise and the app owner has the prescribed
view and warehouse grants. Use the independent reviewer's ordinary viewer
role in Snowsight. Select the baseline and each regression by the same run
ID prefix and attempt, inspect the matching diagnostics in **Test detail**,
then compare the restored attempt. Retain the app runtime, role and sanitized
observations with the matching report digests.

After review, use the [lab cleanup procedure](../examples/lab/README.md#recovery)
with `operation=cleanup`, the original run ID, the same approved SHA and
configuration digest, and `retain_for_viewer=false`. The cleanup receipt
checks that the reserved run-owned objects are gone and that the foreign
control is unchanged. For default automated runs, leave
`retain_for_viewer=false` to clean up after successful readback.

### Add an expectation for another table

In a dedicated test schema, have its owner create the small
[synthetic items table](../examples/quickstart/setup.sql). Give an existing
low-privilege test identity `USAGE` on that database and schema and `SELECT`
on the table. Use a separate named connection for that identity. Install the
connector extra with `python -m pip install '.[snowflake]'` and configure
the private profile and connection files as in the
[CLI guide](snowflake-testing.md#test-a-snowflake-access-suite).

Copy [the suite](../examples/quickstart/items.yaml) and
[its query](../examples/quickstart/items.sql) into a working directory.
Choose the profile alias, key, projected column types and expected rows from
your new synthetic table. Edit the SQL when the columns or table change.
Update the data and expectation revisions when their inputs change.
Record what you changed and both CLI outcomes. With the example files and
the `service` profile pointing to the example table, use these commands.
Use the path to your copy when validating and running your own expectation.

```bash
private_dir="$HOME/.config/baremon-access-regression"
baremon-access-regression validate examples/quickstart/items.yaml \
  --profiles "$private_dir/profiles.toml" --connections "$private_dir/connections.toml"
baremon-access-regression test examples/quickstart/items.yaml \
  --profiles "$private_dir/profiles.toml" --connections "$private_dir/connections.toml" \
  --report-version 2 --report "$private_dir/release-items.json"
```

Record a new report filename on each invocation. Have the schema owner remove
the synthetic table according to the test environment's cleanup procedure.
