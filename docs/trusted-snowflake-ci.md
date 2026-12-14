# Trusted Snowflake runs

Maintainers dispatch **ACD-8 trusted Snowflake checks** in the upstream
repository from `main` with the full approved commit in `expected_revision`.
The read-only **Public checks** workflow validates pull requests offline.
Live jobs request GitHub OIDC only for their isolated Snowflake identities.
The environment names and OIDC binding below describe the upstream deployment.
The [automated lab](../examples/lab/README.md) uses its own configuration.

## Environments and identities

Use the three main-only ACD-4 GitHub environments and their existing synthetic
fixture profiles. Each runs the tests for its own Snowflake user.

| Profile | GitHub environment | Snowflake role |
| --- | --- | --- |
| `a_service` | `acd4-a-service` | `ACCESSDIFF_ACD4_READER` |
| `a_agent` | `acd4-a-agent` | `ACCESSDIFF_ACD4_READER` |
| `b_service` | `acd4-b-service` | `ACCESSDIFF_ACD4_READER` |
| `results_writer` | `acd8-results-writer` | `ACCESSDIFF_ACD7_WRITER` |

The result job uses a dedicated `SERVICE` user bound to the immutable OIDC
subject, which includes the GitHub owner and repository IDs.
`repo:baremonconsulting@263133107/accessdiff@1490453653:environment:acd8-results-writer`.
Configure
the environment to allow only the `main` branch. In the isolated lab, an
administrator sets up the [versioned result store](../examples/results/README.md)
and creates the writer from
[ci-writer.sql](../examples/results/ci-writer.sql).
Use the [protected environment settings](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)
to limit who can run the writer job.

Supply the profile below as `ACCESSDIFF_PROFILE_TOML` in the writer environment,
substituting the lab's canonical organization-account ID for the example.
The short-lived WIF token is exchanged at runtime. Keep the profile details
and Snowflake query history in restricted storage.

```toml
[profiles.results_writer]
account = "EXAMPLE_ORG-EXAMPLE_ACCOUNT"
user = "ACCESSDIFF_ACD8_CI_WRITER"
user_type = "SERVICE"
role = "ACCESSDIFF_ACD7_WRITER"
warehouse = "ACCESSDIFF_ACD4_WH"
database = "ACCESSDIFF_ACD7"
schema = "REPORTING"
```

The writer calls only the import procedure. Read back results through
`RESULTS_V1` with the separate result-viewer role.

## Approved validation sequence

Prepare the phase in the [ACD-4 synthetic fixture](../examples/reference/README.md)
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

The report key uses `acd8-<GitHub run ID>` and the GitHub attempt number.
Use **Re-run all jobs** for a fresh attempt of the same approved run and fixture
phase. An individual rerun may omit successful jobs from an earlier attempt,
so those reports are treated as missing from the new attempt.
[GitHub reruns](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/re-run-workflows-and-jobs)

## Read the evidence

Each profile writes a [versioned report](run-report-v1.md) and a process
exit status. Collection, archival and assembly continue after an individual
test failure. Both trusted workflows use `accessdiff.report_assembly` to
check run identity, revision, attempt, manifest and verified profile context.
The final JSON artifact and the Actions summary show available tests,
diagnostics and missing profile reports. A missing profile retains its planned
tests as `NOT_RUN` and sets the assembled run to `INCOMPLETE`.

The final job saves the assembled report even when its outcome is `FAIL`,
`ERROR` or `INCOMPLETE`. It checks the SHA-256 of the bytes it validates
against the archived assembly hash before opening a writer session.
`accessdiff.report_storage` binds the sanitized report to the matching
import procedure. The workflow fails for unsuccessful outcomes, with the
specific status in the summary. If submission itself fails, use the archived
JSON to recover the result. A reader can use the run ID and attempt to confirm
status and coverage in `RESULTS_V1`. The test jobs do not alter the fixture.
Use restricted Snowflake query history for query IDs.

GitHub logs, summaries and artifacts contain synthetic identifiers, fixed
diagnostics and revisions. Connection profiles, SQL exceptions, raw rows
and query IDs stay in restricted evidence.

## Reproduce from a clean checkout

Check out the revision under review and install the package with the locked
test dependencies in a fresh environment. The commands below run offline
against synthetic inputs and the import handler and view harness.

```bash
python3.12 -m venv .venv-reproduction
. .venv-reproduction/bin/activate
python -m pip install --only-binary=:all: --require-hashes \
  -r tests/requirements-reference.txt -r tests/requirements-quality.txt
python -m pip install --no-build-isolation --no-deps .
python -m unittest discover -s tests -p test_report_pipeline.py -v
python -m unittest discover -s tests -p test_reference_ci.py -v
python -m unittest discover -s tests -p test_lab_lifecycle.py -v
```

The tests cover complete and missing-profile assembly, report identity and
integrity checks, and readback after import. For live reproduction, follow the
[automated lab procedure](../examples/lab/README.md) on the same approved
revision and retain its archived reports, writer receipts and viewer result.
