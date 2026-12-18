# Use Baremon Access Regression in GitHub Actions

**Development checkout (unreleased).** The setup Action is available in
reviewed revisions of `main` and was added after the v0.1.0 tag. The definition
is separate from the version of the CLI it installs.

Use the setup action from the consumer repository. It installs the v0.1.0
wheel from GitHub Releases in a job-local virtual environment, checks its
SHA-256 and installs binary dependencies from the repository's hash-locked
requirements. The runner needs access to GitHub Releases and a package index
serving the locked wheels. The supported runner is Linux x64 with Python 3.12,
which the action selects. See the
[CLI and demo support matrix](../README.md#supported-environments).

Pin the action to the full commit SHA you reviewed. Replace
`<FULL_ACTION_COMMIT_SHA>` in the examples with that SHA. The action returns
the executable as `cli-path` and the installed build's source SHA as
`tool-revision`. The `snowflake` input defaults to `false`. The installed
CLI uses the v0.1.0 command set.

## Public checks

In the consumer repository, commit a suite, its queries and a profile file
with placeholder identities. For example, copy `items.yaml` and `items.sql`
from [the v0.1.0 quickstart](https://github.com/baremonconsulting/baremon-access-regression/tree/v0.1.0/examples/quickstart)
to `checks/` and copy [`examples/profiles.toml` from v0.1.0](https://github.com/baremonconsulting/baremon-access-regression/blob/v0.1.0/examples/profiles.toml)
to `checks/profiles.example.toml`. The `validate` command checks this setup
locally. Use `diff` for comparisons of sanitized report fixtures.

```yaml
name: Validate access expectations
on:
  pull_request:
  push:
    branches: [main]
permissions:
  contents: read
jobs:
  validate:
    runs-on: ubuntu-24.04
    timeout-minutes: 5
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - uses: baremonconsulting/baremon-access-regression@<FULL_ACTION_COMMIT_SHA>
        id: setup
      - name: Validate the consumer suite
        env:
          BAREMON_CLI: ${{ steps.setup.outputs.cli-path }}
        run: '"$BAREMON_CLI" validate checks/items.yaml --profiles checks/profiles.example.toml'
```

## Protected live checks

Put live execution in a separate manually dispatched workflow. Configure
the named GitHub environment to allow `main` and require review. The job
checks the selected ref and the full approved consumer SHA before checkout.
Store one Snowflake profile in the environment secret
`BAREMON_SNOWFLAKE_PROFILE_TOML`. Its `service` alias must match the sample
suite. The lab owner provides the synthetic fixture and a reader with
warehouse, database and schema usage and select on the fixture.

Bind the reader's Snowflake workload identity to the consumer repository
and environment with the approved issuer, immutable subject and account
audience. The CLI obtains the short-lived token and verifies the expected
context in the session it uses to run the test. For several identities,
use separate jobs, environments and bindings. See the [WIF setup and
evidence procedure](trusted-snowflake-ci.md).

```yaml
name: Run approved Snowflake access checks
on:
  workflow_dispatch:
    inputs:
      expected_revision:
        description: Full approved SHA of the consumer repository
        required: true
        type: string
permissions: {}
jobs:
  check:
    if: github.ref == 'refs/heads/main' && inputs.expected_revision == github.sha
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    environment: snowflake-regression-reader
    permissions:
      contents: read
      id-token: write
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          ref: ${{ github.sha }}
          persist-credentials: false
      - uses: baremonconsulting/baremon-access-regression@<FULL_ACTION_COMMIT_SHA>
        id: setup
        with:
          snowflake: "true"
      - name: Run the approved read-only suite
        env:
          BAREMON_CLI: ${{ steps.setup.outputs.cli-path }}
          BAREMON_TOOL_REVISION: ${{ steps.setup.outputs.tool-revision }}
          BAREMON_SNOWFLAKE_PROFILE: ${{ secrets.BAREMON_SNOWFLAKE_PROFILE_TOML }}
        run: |
          umask 077
          test -n "$BAREMON_SNOWFLAKE_PROFILE"
          profile_path=$(mktemp "$RUNNER_TEMP/access-regression-profile.XXXXXX")
          printf '%s\n' "$BAREMON_SNOWFLAKE_PROFILE" > "$profile_path"
          unset BAREMON_SNOWFLAKE_PROFILE
          status=0
          "$BAREMON_CLI" test checks/items.yaml --profiles "$profile_path" \
            --tool-revision "$BAREMON_TOOL_REVISION" --report-version 2 \
            --run-id "consumer-$GITHUB_RUN_ID" --attempt "$GITHUB_RUN_ATTEMPT" \
            --report "$RUNNER_TEMP/access-regression-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT.json" \
            > "$RUNNER_TEMP/access-regression.log" 2>&1 || status=$?
          printf 'Baremon Access Regression exited with status %s\n' "$status"
          exit "$status"
```

The public job uses `contents: read` and placeholder profiles. Reserve
`id-token: write` for the protected job. Treat every step in that job as
trusted because GitHub grants OIDC permission to the job. Keep raw logs
and connection details within your approved private evidence storage.
Export only reviewed, sanitized reports when you add retention.

## Maintenance

Update the wheel version, source SHA, digest and matching dependency locks
together when adopting another release. Verify setup both with and without
the connector, run validation from a clean consumer checkout, and check
the documented `0`, `1` and `2` exit statuses with synthetic reports.
Review the producer commit before updating the consumer's `uses` pin.
Verify live execution separately after approving the account, GitHub
environment and exact revisions. Check the actual job outcome before treating
a dispatch as evidence.
