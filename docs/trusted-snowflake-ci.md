# Trusted Snowflake runs

This procedure follows `main` and its reviewed development revisions.
For the v0.1.0 release workflow, see the
[versioned guide](https://github.com/baremonconsulting/baremon-access-regression/blob/v0.1.0/docs/trusted-snowflake-ci.md).

Dispatch **Snowflake reference checks** from `main` with the full approved
commit in `expected_revision`. It reads an already prepared fixture and
persists the report. The [Snowflake access regression lab](../examples/lab/README.md)
provisions, verifies and cleans up its own synthetic fixtures.
The read-only **Public checks** workflow validates pull requests offline.
Live jobs request GitHub OIDC only for their isolated Snowflake identities.

## Environments and identities

Provision the [reference fixture](../examples/reference/README.md) and
[versioned result store](../examples/results/README.md) in a disposable lab.
Give each identity a separate GitHub environment with a deployment branch
policy allowing only `main`.

| Profile | GitHub environment | Snowflake user | Snowflake role |
| --- | --- | --- | --- |
| `a_service` | `snowflake-reference-reader-a-service` | `BAREMON_ACCESS_REFERENCE_A_SERVICE` | `BAREMON_ACCESS_REFERENCE_READER` |
| `a_agent` | `snowflake-reference-reader-a-agent` | `BAREMON_ACCESS_REFERENCE_A_AGENT` | `BAREMON_ACCESS_REFERENCE_READER` |
| `b_service` | `snowflake-reference-reader-b-service` | `BAREMON_ACCESS_REFERENCE_B_SERVICE` | `BAREMON_ACCESS_REFERENCE_READER` |
| `results_writer` | `snowflake-reference-results-writer` | `BAREMON_ACCESS_REFERENCE_CI_WRITER` | `BAREMON_ACCESS_RESULTS_WRITER` |

Bind each Snowflake user to its issued subject with the immutable form
`repo:OWNER@OWNER-ID/REPOSITORY@REPOSITORY-ID:environment:ENVIRONMENT`.
Use `https://token.actions.githubusercontent.com` as the issuer and the
Snowflake account URL as the audience. After creating the reader users,
set their workload identities in the approved account. The following
example uses placeholder account and repository identifiers.

```sql
ALTER USER BAREMON_ACCESS_REFERENCE_A_SERVICE SET WORKLOAD_IDENTITY = (
  TYPE = OIDC
  ISSUER = 'https://token.actions.githubusercontent.com'
  SUBJECT = 'repo:example@123456/project@789012:environment:snowflake-reference-reader-a-service'
  OIDC_AUDIENCE_LIST = ('https://example-org-example-account.snowflakecomputing.com')
);
```

Repeat with the corresponding user and subject for the other readers. The
agent reader is created as `SERVICE_AGENT` by the fixture setup. An administrator
runs [ci-writer.sql](../examples/results/ci-writer.sql) with the approved account
and writer subject. Check each resulting binding with
`SHOW USER WORKLOAD IDENTITY AUTHENTICATION METHODS FOR USER <name>`.
[GitHub immutable subjects](https://docs.github.com/en/actions/reference/security/oidc#immutable-subject-claims) ·
[Snowflake workload identity setup](https://docs.snowflake.com/en/user-guide/workload-identity-federation)

Set one profile per environment in `SNOWFLAKE_REFERENCE_PROFILE_TOML`.
Use the lab's canonical organization-account ID in place of the example value.
The writer profile has the following fields.
The short-lived WIF token is exchanged at runtime. Keep the profile details
and Snowflake query history in restricted storage.

```toml
[profiles.results_writer]
account = "EXAMPLE_ORG-EXAMPLE_ACCOUNT"
user = "BAREMON_ACCESS_REFERENCE_CI_WRITER"
user_type = "SERVICE"
role = "BAREMON_ACCESS_RESULTS_WRITER"
warehouse = "BAREMON_ACCESS_REFERENCE_WH"
database = "BAREMON_ACCESS_RESULTS"
schema = "REPORTING"
```

The `user_type` field declares the expected agent flag. The runner checks
that flag and the expected session context as described in the
[profile guide](snowflake-testing.md#profiles-and-session-context).
The writer calls only the import procedure. Read back results through
`RESULTS_V1` with the separate result-viewer role.

## Approved validation sequence

Prepare the phase in the [synthetic reference fixture](../examples/reference/README.md)
before dispatch. Keep the same data, suite and profile settings for the
comparison between baseline, regression and restored. Wait for a run to
finish before changing the policy. Record the approved revision and the run ID
for each execution. The phase supplies the policy revision recorded in the
report, so it must match the applied SQL.

| Phase input | Lab condition | Expected stored outcome |
| --- | --- | --- |
| `baseline` | Apply the baseline row policy. | `PASS` in all three profiles. |
| `regression` | Apply the versioned policy that omits one synthetic ticket. | `FAIL` with `ROW_COUNT_MISMATCH` in both team A profiles, and `PASS` for team B. |
| `restored` | Reapply the baseline policy on the same data. | `PASS` in all three profiles. |
| `operational_error` | Keep the baseline policy. The job deliberately checks the authenticated ordinary service against the agent flag. | `ERROR` with `CONTEXT_ERROR` for `a_service`. |
| `missing_profile` | Keep the baseline policy. The job omits the `a_agent` report. | `INCOMPLETE`, with `a_agent` missing and its test `NOT_RUN`. |

The report key uses `snowflake-reference-<GitHub run ID>` and the GitHub attempt number.
Use **Re-run all jobs** for a fresh attempt of the same approved run and fixture
phase. An individual rerun may omit successful jobs from an earlier attempt,
so those reports are treated as missing from the new attempt.
[GitHub reruns](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/re-run-workflows-and-jobs)

## Read the evidence

Each profile writes a [versioned report](run-report-v1.md) and a process
exit status. Collection, archival and assembly continue after an individual
test failure. The reference checks and automated lab use `baremon_access_regression.report_assembly` to
check run identity, revision, attempt, manifest and verified profile context.
The unreleased development CLI on `main` also exposes
[standalone merge and store commands](snowflake-testing.md#assemble-and-store-reports-from-separate-ci-jobs)
for trusted CI in other repositories. The final JSON artifact and the Actions
summary show available tests, diagnostics and missing profile reports. A missing profile retains its planned
tests as `NOT_RUN` and sets the assembled run to `INCOMPLETE`.
For CI consumers that accept JUnit, the unreleased development CLI also
offers an [offline JUnit export](snowflake-testing.md#export-junit-xml-for-ci) of the
assembled sanitized JSON. Archive both formats and preserve the original
process outcome.

The final job saves the assembled report even when its outcome is `FAIL`,
`ERROR` or `INCOMPLETE`. It checks the SHA-256 of the bytes it validates
against the archived assembly hash before opening a writer session.
`baremon_access_regression.report_storage` binds the sanitized report to the matching
import procedure. The workflow fails for unsuccessful outcomes, with the
specific status in the summary. If submission itself fails, use the archived
JSON to recover the result. A reader can use the run ID and attempt to confirm
status and coverage in `RESULTS_V1`. The test jobs do not alter the fixture.
Use restricted Snowflake query history for query IDs.

GitHub logs, summaries and artifacts contain synthetic identifiers, fixed
diagnostics and revisions. Connection profiles, SQL exceptions, raw rows
and query IDs stay in restricted evidence.

## Maintainer Streamlit deployment

The manually dispatched **Maintainer Streamlit viewer deployment** workflow uses
the `snowflake-streamlit-deploy` environment on `main`. Its Snowflake
service identity holds the dedicated app owner role and uses the
environment-specific immutable OIDC subject. Keep the approved deployment
profile in the environment secret `SNOWFLAKE_STREAMLIT_DEPLOY_PROFILE`.
The [environment migration](migration.md#maintainer-streamlit-deployment)
documents the historical secret-name mapping. The deployment helper and
workflow belong to the maintainer's reviewed repository checkout.

Select `deploy` for the first deployment of the reviewed `main` revision.
Select `update` with the full approved `revision` SHA to update the existing
versioned app in place. The update checks the owner and runtime before upload
and verifies the live stage, app URL and grants after upload. Select `verify`
for a read-only check of the application and stored V2 reference runs. Select
`smoke` with the full approved `revision` SHA to run the existing application
headlessly through Snowflake CLI after those checks. The job reports the CLI
version, runtime and a digest of the app URL. Verify ordinary viewer access
separately in Snowsight.

## Reproduce from a clean checkout

Check out the revision under review and install the package with the locked
test dependencies in a fresh environment. The commands below run offline
against synthetic inputs and the import handler and view harness.

```bash
python3.12 -m venv .venv-reproduction
. .venv-reproduction/bin/activate
python -m pip install --only-binary=:all: --require-hashes \
  -r tests/requirements-reference.txt -r tests/requirements-quality.txt
python -m pip install --no-index --no-build-isolation --check-build-dependencies --no-deps .
python -m unittest discover -s tests -p test_report_pipeline.py -v
python -m unittest discover -s tests -p test_report_commands.py -v
python -m unittest discover -s tests -p test_reference_ci.py -v
python -m unittest discover -s tests -p test_lab_lifecycle.py -v
```

The tests cover complete and missing-profile assembly, report identity and
integrity checks, and readback after import. For live reproduction, follow the
[automated lab procedure](../examples/lab/README.md) on the same approved
revision and retain its archived reports, writer receipts and viewer result.

See [historical run lookup](migration.md#historical-runs) for reports from the previous workflows.
