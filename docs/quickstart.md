# Reproduce Baremon Access Regression

Use a clean checkout of the revision under test. Record the full commit SHA,
Python version and package version in the reproduction notes. The published
`v0.1.0` tag and checksums identify the released source and distributions.
The offline example below defaults to that release. A development candidate
must use its separately approved revision and recorded version.

## Compare synthetic reports offline

The CLI supports Python 3.12 and 3.13. Installation needs package access.
The example comparisons run locally with the bundled reports.

```bash
git clone https://github.com/baremonconsulting/baremon-access-regression.git
cd baremon-access-regression
git switch --detach v0.1.0
git rev-parse HEAD
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install .
baremon-access-regression --version
baremon-access-regression validate examples/quickstart/items.yaml \
  --profiles examples/profiles.toml
baremon-access-regression diff examples/reports/v2/pass.json examples/reports/v2/fail.json
```

During release qualification, use the approved full SHA in place of the tag. The last command prints the two Team A regressions and exits 1.
Compare the same baseline with `pass.json` for exit 0, with `mask-loss.json`
for the agent-only regression, or with `error.json` for execution error and
exit 2. See [the comparison guide](snowflake-testing.md#compare-two-reports)
and the [offline Streamlit demo](../examples/streamlit/README.md).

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

The scope of a PASS is the query, expected result and verified context of the
tested direct SQL session. Evaluations of a Cortex Agent's actual tool calls
and simulations such as `POLICY_CONTEXT` provide different evidence. Keep
connection details, query IDs and raw provider output in restricted storage.
Share only synthetic examples and approved sanitized result summaries.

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
pinned connector with `python -m pip install '.[snowflake]'` and configure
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
