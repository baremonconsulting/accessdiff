# Reproducible Snowflake lab

The [Synthetic Snowflake lab lifecycle](../../.github/workflows/lab-lifecycle.yml)
workflow creates a synthetic fixture and a V1 result store in two dedicated
schemas. It verifies both policies, collects results under three separate
identities, writes and reads back the reports, and removes the objects made
for that run.

## One-time setup

Use a disposable Snowflake Enterprise Edition or higher lab account. Start
with a new namespace in [the example configuration](config.example.toml).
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
| `accessdiff-lab-owner` | `SERVICE` | `owner` |
| `accessdiff-lab-a_service` | `SERVICE` | `reader` |
| `accessdiff-lab-a_agent` | `SERVICE_AGENT` | `reader` |
| `accessdiff-lab-b_service` | `SERVICE` | `reader` |
| `accessdiff-lab-results_writer` | `SERVICE` | `writer` |
| `accessdiff-lab-results_viewer` | `SERVICE` | `viewer` |

Create the six environments with a custom deployment branch rule for the
`main` branch. Use the repository's deployment approval settings. Configure
the same reviewed TOML as the environment-scoped `ACCESSDIFF_LAB_CONFIG`
secret in each. The OIDC binding gives each job a distinct subject.
[GitHub deployment environments](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)

Generate and review the one-time SQL, the configuration digest and the cleanup
plan from the repository root. Use the same Python 3.12 install as for the
[offline tests](../../README.md).

```bash
umask 077
python -m examples.lab bootstrap /path/to/private/lab.toml > bootstrap.sql
python -m examples.lab fingerprint /path/to/private/lab.toml
python -m examples.lab cleanup-plan /path/to/private/lab.toml
```

An administrator runs the reviewed `bootstrap.sql` as `ACCOUNTADMIN` in the
chosen account. The SQL checks account and primary role and checks for
collisions before creating objects. Review any partial setup if a statement
fails. Snowflake commits its DDL as each statement succeeds.

The bootstrap creates the database, warehouse, schema boundaries and role
bindings. It also creates a foreign control table, owned by `ACCOUNTADMIN`, in
the fixture schema. The lab owner can read the control and owns the two lab
schemas. The reader can query the policy-protected fixture, the writer can call
the result import procedure, and the viewer can select the secure result view.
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

A planned FAIL appears as FAIL in the V1 report. The phase passes its
qualification only when every expected row observation and diagnostic matches.
The writer imports the archived report and a separate viewer checks every
stored test result against it. Policy receipts, profile proofs, reports,
writer receipts and readback are available as workflow artifacts. Runtime
versions and query tags allow correlation with restricted Snowflake history.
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

If a phase fails, the workflow attempts to restore the baseline and keeps the
fixture and the available evidence for review. If the run was cancelled,
dispatch `operation=restore` with the original run ID and the same approved
revision and configuration. Restoration checks ownership and recognizes only
the versioned policy pairs from this example.

If cleanup was interrupted after verified readback was archived, dispatch
`operation=cleanup` with the original run ID and the same revision and
configuration. It downloads that run's readback, checks provenance and
ownership, and resumes the remaining deletions. A collision stops the
operation. If preparation was interrupted before readback, review the
Snowflake inventory and retained evidence with the administrator using the
generated cleanup plan. Use a fresh dispatch after the reserved objects are
clear.
