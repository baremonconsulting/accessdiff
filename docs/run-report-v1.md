# Run report v1

V1 is the default JSON report format for both suite versions.
Use [run report v2](run-report-v2.md) for UTC attempt times and runtime versions.

Use `--report` with a new filename in a private directory that already exists.
This example uses the provisioned [reference fixture](../examples/reference/README.md)
and [local connection profiles](snowflake-testing.md). From the repository root:

```bash
private_dir="$HOME/.config/baremon-access-regression"
baremon-access-regression test examples/reference/expectations-v1.yaml \
  --profiles "$private_dir/profiles.toml" --connections "$private_dir/connections.toml" \
  --report "$private_dir/report-example-42.json" --run-id example-42 --attempt 1 \
  --tool-revision 0123456789abcdef0123456789abcdef01234567 \
  --policy-revision team-visibility-v1 --context-revision example-profiles-v1
```

[JSON Schema](run-report-v1.schema.json) uses Draft 2020-12. Consumers should
dispatch on the integer `schema_version` and reject versions they do not
support before interpreting results. The reference reports show
[PASS](../examples/reports/pass.json), [FAIL](../examples/reports/fail.json),
[ERROR](../examples/reports/error.json) and
[INCOMPLETE](../examples/reports/incomplete.json) using synthetic sessions.
See the [shared contract examples](../examples/reports/README.md) for accepted
and rejected input in both report versions.

## Provenance

- `run_id` defaults to a new UUID. `attempt` is a positive integer of at most
  38 digits and defaults to 1. Use the same
  pair for independently scheduled profiles in one run and increment the
  attempt on a retry. Within the run, identify a result by `(profile, test_id)`.
- `tool.version` is the installed Baremon Access Regression package version. It is
  `null` when running an uninstalled checkout. `tool.revision` is the
  full Git commit ID of the tool supplied by the runner, or `null`. Replace
  the illustrative revision in the command with the actual installed source
  revision.
- `revisions.data`, `revisions.expectations` and
  `revisions.baseline_policy` come from the validated suite. They are
  `null` if the suite could not be loaded. `revisions.policy` records the
  applied policy revision supplied by the runner. Use the actual revision for
  both the baseline and a changed policy. The value is `null` when
  unspecified.
- `revisions.context` is an optional, non-sensitive revision label for the
  entire profile configuration. The runner must change it when the expected
  connection context of any profile changes and reuse it across independent
  jobs using the same profile configuration. For comparisons, use matching
  data, expectations and known context revisions and matching verified
  context flags for the paired tests. The tool records the supplied labels
  as assertions by the runner. Maintain them against the actual inputs because
  matching labels alone cannot establish that live data, reviewed queries or
  the effective access context were unchanged.
- A present `context` confirms Snowflake's account, user, primary role,
  warehouse, database, schema and agent state matched the expected profile,
  with secondary roles disabled. `agent_activated` is the verified
  Boolean state. The profile's declared `user_type` supplies the expected flag.
  The catalog user type and the actual agent execution path are outside this
  context verification. A `null` context means verification did not finish.

## Coverage and outcome

`required_profiles` and `results` describe the entire validated suite,
including the tests outside a profile selection. `selected_profile` is the
selected alias or `null` for the whole suite or an unresolved selection.
Each planned test appears once. Consumers should check that the required
profiles and test identities match the expected suite manifest.

| Test status | Meaning | Diagnostic |
| --- | --- | --- |
| `PASS` | Exact rows or confirmed expected denial in a verified session. | `null` |
| `FAIL` | A verified test measured different rows, denied expected access or succeeded where denial was expected. | `ROW_COUNT_MISMATCH`, `TICKET_IDS_MISMATCH`, `CONTACT_VALUE_MISMATCH`, `COLUMN_NAMES_MISMATCH`, `ROW_KEYS_MISMATCH`, `ROW_VALUES_MISMATCH`, `ACCESS_DENIED`, `UNEXPECTED_ACCESS` |
| `ERROR` | An attempted test could not finish normally. | `CONNECTION_ERROR`, `CONTEXT_ERROR`, `QUERY_ERROR`, `INTERRUPTED` |
| `NOT_RUN` | No terminal result is available for this planned test. | `null` |

A run is complete once every planned test has a terminal result and there
is no run-level error. Its status is `ERROR` if any test errored,
`FAIL` if any test measured a mismatch, and `PASS` otherwise.
An incomplete run has `complete: false` and `status: "INCOMPLETE"`.
`run_error` distinguishes a configuration failure or interruption from a
profile selection or checkpoint. Available results retain their own status.

The CLI writes an initial incomplete report, then atomically checkpoints
the manifest and completed tests. For a terminated process, use the last
available checkpoint and the process result. For a missing report, coverage
is unknown. Exit codes and text output describe the **requested tests**,
so a successful single-profile job can exit 0 with an incomplete
suite-wide report. When assembling jobs, take terminal results for their
selected profiles, check that metadata and planned tests agree and that
all required profiles returned their reports, then recompute overall
completion and status.

## Report output filesystem

Use a new report path inside an existing writable directory on a filesystem
that supports hard links within that directory and atomic replacement for
checkpoints. The writer reserves a new JSON report by linking a complete
temporary file to the destination. Subsequent checkpoints replace that run's
own report atomically. This preserves existing evidence at a destination that
was already occupied when the run started.

If the filesystem rejects the initial hard link, the CLI returns exit status
2 and reports `ERROR report — use a new writable report path`. The `test`
command stops before opening a Snowflake connection. The writer leaves existing
files intact and attempts to remove its temporary file. Choose an output
directory on a supported filesystem for the next run. The development `merge`
command uses the same JSON writer. The development `junit` command also requires
hard links for exclusive XML creation and returns 2 if it cannot create the
new output. Its source report is preserved.

Public tests exercise normal report writes and simulate a filesystem rejecting
hard links. The latter case verifies the fixed error path, preservation of
existing evidence and removal of the temporary file.

## Data boundary

Default reports have `visibility: "sanitized"` and all `query_id` fields
are `null`. Only reviewed reports with non-sensitive aliases, test IDs, run
IDs and revision labels are suitable for publication. Choose those labels
before running the suite, using identifiers that contain no private data.

`--include-query-ids` marks the entire report `internal`. This includes the
Snowflake query ID for a test when the connector provides it, including on a
query error. The field stays `null` if the test query did not yield an ID.
Keep internal reports in restricted storage. On POSIX, the CLI writes both
report modes with file permissions limited to the caller. The report fields omit source and expected
values, ticket identifiers, SQL, query tags, actual connection identifiers,
authentication data and raw exception text.
