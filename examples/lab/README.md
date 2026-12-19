# Reproducible Snowflake lab

The [Snowflake access regression lab](../../.github/workflows/lab-lifecycle.yml)
workflow creates a synthetic fixture and a versioned result store in two dedicated
schemas. It verifies both policies, collects results under three separate
identities, writes and reads back the reports, and removes the objects made
for that run. An exercise can retain the verified result store temporarily for
the [release qualification's Streamlit review](../../docs/release-qualification.md#review-in-streamlit-and-clean-up).

## One-time setup

Use a disposable Snowflake Enterprise Edition or higher lab account. Start
with a fresh namespace beginning with `BAREMON_ACCESS_LAB_` in
[the example configuration](config.example.toml).
Supply the uppercase organization-account identifier, two schema names, four
role names and six user names. The database is named for the namespace and the
warehouse has the same prefix with a `_WH` suffix. Keep the filled configuration
in restricted storage. It includes identity and account metadata.

Use GitHub immutable OIDC subjects. The `[oidc]` table declares the owner and
repository names and their numeric IDs. The expected subject for each job
includes its environment. Confirm these claims against the actual repository
before provisioning. [GitHub OIDC subject reference](https://docs.github.com/en/actions/reference/security/oidc) · [Snowflake workload identity setup](https://docs.snowflake.com/en/user-guide/workload-identity-federation)

| GitHub environment | Snowflake user type | Role in configuration |
| --- | --- | --- |
| `snowflake-lab-owner` | `SERVICE` | `owner` |
| `snowflake-lab-reader-a-service` | `SERVICE` | `reader` |
| `snowflake-lab-reader-a-agent` | `SERVICE_AGENT` | `reader` |
| `snowflake-lab-reader-b-service` | `SERVICE` | `reader` |
| `snowflake-lab-results-writer` | `SERVICE` | `writer` |
| `snowflake-lab-results-viewer` | `SERVICE` | `viewer` |

Create the six environments with a custom deployment branch rule for the
`main` branch. Use the repository's deployment approval settings. Configure
the same reviewed TOML as the environment-scoped `SNOWFLAKE_REGRESSION_LAB_CONFIG`
secret in each. Each role has one immutable subject with the configured repository and its own environment.
[GitHub deployment environments](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)

Generate and review the one-time SQL, the configuration digest and the cleanup
plan from the repository root. Use the Python 3.12 installation from the
[quickstart](../../README.md#install-the-released-version). Install the pinned fixture
dependency before generating the SQL. Put the private TOML and generated
outputs in a restricted directory outside the checkout.

```bash
python -m pip install --only-binary=:all: --require-hashes -r tests/requirements-reference.txt
umask 077
private_dir="$HOME/.config/baremon-access-regression"
python -m examples.lab bootstrap "$private_dir/lab.toml" > "$private_dir/bootstrap.sql"
python -m examples.lab fingerprint "$private_dir/lab.toml"
python -m examples.lab cleanup-plan "$private_dir/lab.toml" > "$private_dir/cleanup-plan.txt"
```

An administrator runs the reviewed `bootstrap.sql` as `ACCOUNTADMIN` in the
chosen account. The SQL checks account and primary role and checks for
collisions before creating objects. Review any partial setup if a statement
fails. Snowflake commits its DDL as each statement succeeds.

The bootstrap creates the database, warehouse, schema boundaries and role
bindings. It also creates a foreign control table, owned by `ACCOUNTADMIN`, in
the fixture schema. The lab owner can read the control and owns the two lab
schemas. The reader can query the policy-protected fixture, the writer can call
the versioned result import procedures, and the viewer can select the secure result views.
Runtime connections use OIDC and verify the full session context with secondary
roles disabled.

## Exercise and rebuild

Dispatch the lifecycle workflow on `main` with `operation=exercise`, the full
approved commit SHA and the digest from `fingerprint`. Leave `recovery_run_id`
empty. Keep the configured schemas dedicated to the workflow and serialize any
administrative maintenance with its runs. The workflow serializes its own
dispatches and starts each exercise from an empty set of reserved object names.

The policy owner reads both deployed policy bodies and their bindings before the
readers start each phase. Readers observe the exact synthetic rows with the same
data, expectations and verified connection profiles throughout.

| Phase | `a_service` | `a_agent` | `b_service` |
| --- | --- | --- | --- |
| `baseline` | PASS | PASS | PASS |
| `row-loss` | FAIL with `A-002` missing | FAIL with `A-002` missing | PASS |
| `row-restored` | PASS | PASS | PASS |
| `mask-loss` | PASS | FAIL with the exact synthetic contact for `A-002` visible | PASS |
| `restored` | PASS | PASS | PASS |

A planned FAIL appears as FAIL in the V2 report. The phase passes its
qualification only when every expected row observation and diagnostic matches.
The writer imports the archived report and a separate viewer checks every
stored test result against it. In the development workflow on `main`, the
writer repeats the baseline import through the unreleased standalone `store`
command using the same dedicated identity. The job checks the exact receipt
and records its report SHA-256. The v0.1.0 lab uses its workflow's built-in
import step for this replay. The writer also submits a separate V1 baseline
receipt. The viewer checks the retained first
import time, UTC attempt order and unknown timestamps on the V1 receipt.
The baseline writer also submits the [shared report examples](../reports/README.md)
to both importer versions. The viewer verifies accepted results and the absence
of result rows for each rejected report in both safe views. The readback job log
records the accepted and rejected case counts.

Baseline assembly also uses the same verified profile artifacts to produce a
separate `missing-profile.json`, omitting the `a_agent` shard. It uses a distinct
run ID ending in `-missing-profile`. Compare that report with the baseline
`qualification.json` and `stored.json` using `missing_profile_sha256`. The
viewer checks both result views for the report's run ID and attempt, including
`INCOMPLETE` for the run, `NOT_RUN` for `a_agent`, and `PASS` for the other
profiles. The viewer log records the verified digest. See the
[clean-checkout reproduction](../../docs/trusted-snowflake-ci.md#reproduce-from-a-clean-checkout)
for the offline checks.

The report ID is `snowflake-regression-<GitHub run ID>-<phase>`. Policy receipts,
profile proofs, reports, writer receipts and readback are workflow artifacts.
The query tag uses `snowflake-regression:<GitHub run ID>:1:<step>:<identity>`.
Use it with the original workflow run ID and source revision when reading
restricted Snowflake history.
Keep private query IDs and connection or account metadata in restricted
evidence.

The workflow archives verified readback before cleanup. Cleanup checks the
account, primary role, schema markers, ownership and run markers on
the reserved objects. It deletes the listed run objects in dependency order.
It verifies the same foreign control before and after the deletions and checks
that the reserved objects are gone. The bootstrap resources stay available
for the next exercise. Repeat the dispatch on the same approved target to
verify a successful rebuild and confirm the foreign-control identity in both
cleanup receipts. Retain the artifacts from both runs before they expire.

## Recovery

Use a fresh dispatch for recovery. Keep the approved revision at the tip of
`main` through verification and cleanup. The dispatch checks that the current
revision matches the requested revision.

If a phase fails, the workflow attempts to restore the baseline and keeps the
fixture and the available evidence for review. If the run was cancelled,
dispatch `operation=restore` with the original run ID and the same approved
revision and configuration. Restoration checks ownership and recognizes only
the versioned policy pairs from this example.

If cleanup was deferred for viewer review or interrupted after verified readback, dispatch
`operation=cleanup` with the original run ID and the same revision and
configuration. Recovery cleanup reads the original `lab-readback-1` artifact,
retained for 14 days. It checks provenance and ownership before resuming the
remaining deletions. A collision stops the operation.

Use `operation=cleanup-prepared` after a successful preparation, a baseline
policy job failure before collection, and a successful restore. Set
`recovery_run_id` and `recovery_revision` to the original run ID and its full
source SHA. Set `expected_revision` to the approved recovery commit on `main`
and use the original configuration digest. The workflow verifies and archives
the original `lab-prepared-1` artifact and checks that the result store is
empty before cleanup.

For a revision mismatch in `restore` or `cleanup`, an unavailable artifact,
or another failure before readback, review the retained evidence and generated
cleanup plan with the lab administrator. Verify the reserved objects are clear
before starting a fresh exercise.

For earlier lab runs, use their original configuration and source revision.
The [migration guide](../../docs/migration.md#historical-runs) maps the previous
identifiers to the current workflows.
