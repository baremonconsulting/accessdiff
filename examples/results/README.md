# Snowflake result storage

The V1 result store consumes the [V1 JSON report](../../docs/run-report-v1.md) and
provides `RESULTS_V1` for the application. It needs a Snowflake warehouse and
standard tables. The importer is a Python 3.12 owner-rights procedure using the
Snowpark package provided by Snowflake.

## Install in the synthetic lab

Use a disposable Snowflake account or schema. The scripts below use the
[reference fixture](../reference/README.md) warehouse and keep the result objects
in a separate transient database.

1. Run [00-provision-lab.sql](sql/00-provision-lab.sql) as the lab administrator.
   It creates the dedicated database, schema and three result roles. Provide
   the existing fixture warehouse `BAREMON_ACCESS_REFERENCE_WH`.
2. Connect as `BAREMON_ACCESS_RESULTS_OWNER`, select that warehouse and run
   `USE SCHEMA BAREMON_ACCESS_RESULTS.REPORTING`. Run [10-report-artifacts-v1.sql](sql/10-report-artifacts-v1.sql),
   [20-ingest-report-v1.sql](sql/20-ingest-report-v1.sql),
   [30-results-v1.sql](sql/30-results-v1.sql), then [40-grant-lab.sql](sql/40-grant-lab.sql).
   Provision once in a new namespace. The create statements stop on existing
   names.
3. Assign the dedicated roles to approved identities. The fixture reader
   reads the synthetic source. The result writer can call one import
   procedure. The result viewer can select the secure view. Each runtime role
   needs usage of its parent database, schema and warehouse. Keep the roles
   separate and the result object owner out of runtime sessions.

| Role | Granted access |
| --- | --- |
| `BAREMON_ACCESS_REFERENCE_READER` | Read the policy-protected fixture. |
| `BAREMON_ACCESS_RESULTS_WRITER` | Call `INGEST_RUN_REPORT_V1(VARCHAR)`. |
| `BAREMON_ACCESS_RESULTS_VIEWER` | Select `RESULTS_V1`. |

For a deployment-specific namespace, install the three versioned result
scripts (10, 20 and 30) under its owner using the selected target schema,
then grant only the respective usage and select privileges from the
[lab grant script](sql/40-grant-lab.sql) to the deployment roles.

## Import

Call `INGEST_RUN_REPORT_V1` using one bound string argument containing a
sanitized v1 JSON report. With the Snowflake Python connector configured
with `paramstyle="qmark"` and the writer role:

```python
from pathlib import Path

payload = Path("report.json").read_text(encoding="utf-8")
status, = cursor.execute(
    "CALL BAREMON_ACCESS_RESULTS.REPORTING.INGEST_RUN_REPORT_V1(?)", (payload,)
).fetchone()
if status != "ACCEPTED":
    raise ValueError("Baremon Access Regression report was rejected")
```

The procedure validates the report and binds the normalized data in one insert.
`ACCEPTED` means the artifact is available to the result reducer, even for
a replay or a failing test. `INVALID_REPORT` means nothing was written.
Unknown versions, internal reports, raw fields, unsupported diagnostics and
inconsistent manifests are rejected. Use reports generated with non-sensitive
run IDs, test IDs, profile aliases and revision labels.
The attempt counter is a positive Snowflake `NUMBER(38, 0)`.

Identical receipts usually share one storage row. Simultaneous imports can
leave identical receipts in the private table. The view folds them together
and has one result per test key regardless of import order or replay.
An importer can safely retry if the outcome of its call is unknown. Use a new
attempt number to record a new execution. Keep `run_id` stable across attempts.

## Read the result view

```sql
SELECT RUN_ID, ATTEMPT, PREVIOUS_ATTEMPT, RUN_STATUS,
       PROFILE, PROFILE_REPORTED, TEST_ID, TEST_STATUS, DIAGNOSTIC
FROM BAREMON_ACCESS_RESULTS.REPORTING.RESULTS_V1
ORDER BY RUN_ID, ATTEMPT, PROFILE, TEST_ID;
```

- The run key is `(RUN_ID, ATTEMPT)`. A test row adds `(PROFILE, TEST_ID)`.
  Run-level columns repeat on each test row. With no valid manifest, the
  view shows a single attempt row with null test identity and coverage
  counts, so the attempt remains visible.
- `PREVIOUS_ATTEMPT` identifies the previous stored attempt under the same
  run ID, or SQL null. A gap in attempt numbers is valid.
- `RUN_STATUS` is `PASS`, `FAIL`, `ERROR` or `INCOMPLETE`. Complete runs
  use error precedence over mismatches. Missing results, conflicting
  evidence and run-level failures keep the attempt incomplete.
- `PROFILE_REPORTED` is true if a report explicitly selected the profile
  or a test for that profile was attempted. A missing required profile
  has false for this flag and its test statuses are `NOT_RUN`.
  `FINISHED_TEST_COUNT` counts terminal, unambiguous results. A received
  profile can still contain an unfinished test.
- Independently produced reports contribute to one attempt when the
  tool, revisions and entire planned test manifest agree. A plan conflict
  produces `PLAN_CONFLICT` and an attempt-only row. Conflicting terminal
  results for the same test give `CONFLICT` with run diagnostic
  `RESULT_CONFLICT`. Keep both conflicting receipts and issue a new attempt.
- The projection has only run and test identifiers, the approved provenance
  fields, completion and diagnostic codes, and the verified context flags.
  It exposes no private artifact table, JSON payload or query IDs.
  Unset flags and labels use SQL null.

## Verification

Run the offline suite from the repository root with the pinned fixture
dependencies described in the [contribution guide](../../CONTRIBUTING.md). The storage
tests execute the procedure's Python handler and the result reduction in
SQLite with a Snowflake syntax adapter.

For a live proof, install the live dependencies with
`python -m pip install '.[snowflake]'`. Provide the lab operator's named connection
from a private Snowflake `connections.toml` outside the checkout. Select the
existing approved lab account and assign the three test roles above to the
operator. The verification uses separate primary-role sessions with secondary
roles disabled. Use `CURRENT_ACCOUNT_NAME()` for `--expected-account`.

```sh
python examples/results/check_storage.py \
  --connections /path/to/private/connections.toml --connection lab-operator \
  --expected-account EXAMPLE_ACCOUNT
```

On an approved lab, add `--provision` to install the objects in the
reserved namespace as `ACCOUNTADMIN`. Then make the writer, viewer and
fixture reader roles available to the test operator and run the command
without the provisioning flag. The output records a synthetic verification
run ID and the outcome of each check. The live proof covers sequential replays, concurrent
profile submissions, previous-attempt linkage, incomplete and failing runs
and access using each limited role. It inserts only reports derived from the
[versioned synthetic report examples](../reports/README.md). Repeated proof executions use a new run ID.

## Version 2

Install the V1 store in the result schema first. From the checkout, render the
V2 importer and view together. The importer uses the same base report validator
as V1.

```sh
python -m examples.results.report_v2 > results-v2.sql
```

Run the rendered statements as the result owner in the selected schema. Grant
procedure usage to the writer role and view selection to the viewer role. For
the roles in the synthetic lab above:

```sql
GRANT USAGE ON PROCEDURE INGEST_RUN_REPORT_V2(VARCHAR) TO ROLE BAREMON_ACCESS_RESULTS_WRITER;
GRANT SELECT ON VIEW RESULTS_V2 TO ROLE BAREMON_ACCESS_RESULTS_VIEWER;
```

Use the [V2 JSON report](../../docs/run-report-v2.md) with
`CALL INGEST_RUN_REPORT_V2(?)` under the writer role. Bind the report as a single
string as in the V1 example. Both importers accept their respective version
and use the same receipt table and attempt identity `(RUN_ID, ATTEMPT)`.
V2 records receive a database-generated UTC import time. The earliest receipt
time is retained through replay and profile submissions. [Snowflake UTC clock](https://docs.snowflake.com/en/sql-reference/functions/sysdate)

Use the secure view to read recorded attempts.

```sql
SELECT RUN_ID, ATTEMPT, SCHEMA_VERSION, RUN_STATUS,
       ATTEMPT_STARTED_AT, ATTEMPT_FINISHED_AT, FIRST_IMPORTED_AT,
       PROFILE, TEST_ID, PYTHON_VERSION, CONNECTOR_VERSION, SNOWFLAKE_VERSION
FROM RESULTS_V2
ORDER BY ATTEMPT_STARTED_AT DESC NULLS LAST, RUN_ID, ATTEMPT DESC, PROFILE, TEST_ID;
```

The timestamp columns are UTC `TIMESTAMP_NTZ` values. Historical V1 attempts
appear with an unknown execution and first-import time. A mixed-version attempt
has unknown version and timing. Version fields are populated for verified,
unambiguous test sessions. An attempt can have a known start and an unknown
finish when required shard evidence is pending.

The [stored-run Streamlit viewer](../streamlit/README.md#stored-runs-in-snowflake)
uses this view for the attempt catalog and reads detail for the two selected
attempts. It shows historical test-session context and the policy revisions
used for comparison.

The [automated synthetic lab](../lab/README.md) exercises the V2 importer as
the result writer and validates replay, ordering, legacy history and runtime
metadata as a separate viewer.
