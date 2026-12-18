# Run report v2

Select JSON report V2 with `--report-version 2`. A version 1 or version 2
YAML suite can produce this report. Use a new report filename as in the
[V1 example](run-report-v1.md) and follow the same
[report output filesystem requirements](run-report-v1.md#report-output-filesystem).

```bash
private_dir="$HOME/.config/baremon-access-regression"
baremon-access-regression test examples/reference/expectations-v2.yaml \
  --profiles "$private_dir/profiles.toml" --connections "$private_dir/connections.toml" \
  --report "$private_dir/report-example-42-v2.json" --report-version 2
```

The [V2 JSON Schema](run-report-v2.schema.json) is self-contained and uses
Draft 2020-12. The report carries the same manifests, provenance, outcomes and
sanitized fields as [V1](run-report-v1.md), with these additions.

- `started_at` records when the producing attempt started. `finished_at` is
  null in a checkpoint and records the time when execution terminates in a
  finalized report. Both use UTC with six fractional digits and a trailing
  `Z`. A combined report uses the earliest observed shard start and the last
  observed finish when all scheduled shards have a finish time. A combined
  report with no valid shard has an unknown start and end.
- A result with verified context records the Python, connector and Snowflake
  releases in `runtime`. This records the environment of the verified session
  used for that test's profile. An unverified or pending test has null runtime.
  The connector field is null when its installed release metadata is unavailable.
- A checkpoint and its final report share the same run ID and attempt. Use the
  same report version for all shards in an attempt. Increment the attempt
  number for another execution of the same run ID.

The [V2 result store](../examples/results/README.md#version-2) records the first
import time separately. It reads legacy attempts with an unknown execution time
and exposes only sanitized result fields.

The [shared contract examples](../examples/reports/README.md) pair the V1
reference reports with their V2 counterparts and test both import procedures.
