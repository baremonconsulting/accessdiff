# Baremon Access Regression

[![Public checks](https://github.com/baremonconsulting/baremon-access-regression/actions/workflows/public-checks.yml/badge.svg?branch=main)](https://github.com/baremonconsulting/baremon-access-regression/actions/workflows/public-checks.yml)

Baremon Access Regression checks selected Snowflake data-access outcomes against
versioned expectations. It verifies each direct SQL session before running its
test query. Separately configured ordinary and agent-active sessions let a team
check whether a policy change affects the rows and masked values observed by
the tested identities.

## Supported environments

The published v0.1.0 and the development checkout have separate qualification
matrices. Linux x64 is Ubuntu 24.04 in CI. The development macOS jobs use
macOS 15 on arm64 (Apple Silicon).

| Component | Released v0.1.0 qualification | Development checkout on `main` |
| --- | --- | --- |
| CLI / Python API (installed base package, offline checks) | CPython 3.12, 3.13 on Linux x64 | CPython 3.12, 3.13 on Linux x64 and macOS arm64 |
| CLI with Snowflake connector (live CI) | CPython 3.12 on Linux x64 | CPython 3.12 on Linux x64 is the trusted live-workflow target, using the pinned connector |
| Offline Streamlit demo (source checkout) | CPython 3.11, 3.12 on Linux x64 | CPython 3.11, 3.12, 3.13 on Linux x64 and macOS arm64 |
| Stored-run viewer in Snowflake | Snowflake warehouse runtime, its default Python 3.11 and Streamlit 1.52.2 | Same warehouse deployment target, with a separate offline viewer test harness in public CI |
| GitHub setup Action | Introduced after v0.1.0 | Linux x64 with CPython 3.12 selected by the Action, which installs the released CLI |

The installed package requires Python 3.12 or newer, with qualification limited
to the versions and platforms in the table. The offline demo imports source and
can also run on Python 3.11 without installing the CLI package. The Snowflake
viewer runs in a Snowflake-managed warehouse and opens in Snowsight.
Native Windows is currently unsupported for the local CLI, demo and setup Action.
Intel macOS, Linux arm64 and newer Python versions are outside the qualified
matrix. The local instructions use a POSIX shell. Live Snowflake checks have
separate evidence and use the Linux x64 workflow target above.

The development package metadata supports PyYAML `>=6.0.2,<=6.0.5` and
the optional Snowflake Connector for Python `>=4.8.1,<=5.4.0`. Public CI
qualifies hash-locked lower and upper endpoints. The protected live
workflow uses PyYAML 6.0.4 and connector 5.3.0. The v0.1.0 release has its
own version-specific dependency metadata. The
[tested dependency matrix](docs/ci-supply-chain.md#dependency-range-policy)
records the offline, live and tool-installation combinations.

New JSON reports and the development JUnit XML export require an existing
writable output directory on a filesystem that supports hard links. JSON report
checkpoints also require atomic replacement. A filesystem that rejects the initial
hard link cannot reserve a new output file. See the
[report filesystem requirements](docs/run-report-v1.md#report-output-filesystem).

See the [public CLI checks](.github/workflows/public-checks.yml),
[offline viewer checks](.github/workflows/offline-streamlit.yml) and
[warehouse viewer guide](examples/streamlit/README.md#stored-runs-in-snowflake).

## Install the released version

GitHub Releases is the default distribution channel. Production PyPI
publication is deferred until a separate release decision.

Install the latest release,
[v0.1.0](https://github.com/baremonconsulting/baremon-access-regression/releases/tag/v0.1.0),
from its published wheel.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install \
  'https://github.com/baremonconsulting/baremon-access-regression/releases/download/v0.1.0/baremon_access_regression-0.1.0-py3-none-any.whl#sha256=9c949016728d06d0f004883aeacfd023428c71fc430f4204081f009f44bd97eb'
baremon-access-regression --version
```

The expected version is `0.1.0`. The URL includes the published SHA-256
digest for pip to verify the wheel. The release includes the wheel, source
distribution and `SHA256SUMS` for
[checksum verification](docs/release.md#publish-the-same-files).

Use the matching tagged checkout for the bundled examples:

```bash
git clone --branch v0.1.0 --depth 1 https://github.com/baremonconsulting/baremon-access-regression.git
cd baremon-access-regression
baremon-access-regression check-profiles examples/profiles.toml
```

Try the [v0.1.0 offline Streamlit demo](https://github.com/baremonconsulting/baremon-access-regression/blob/v0.1.0/examples/streamlit/README.md)
to compare bundled synthetic reports. The released demo is qualified from source
on Python 3.11 or 3.12 on Linux x64 and requires no Snowflake account.

## Run and inspect the released version

- [CLI and Python guide (v0.1.0)](https://github.com/baremonconsulting/baremon-access-regression/blob/v0.1.0/docs/snowflake-testing.md)
  covers offline suite validation, execution in Snowflake and comparison of
  V1 and V2 reports with `baremon-access-regression diff`.
- The [manual reference fixture (v0.1.0)](https://github.com/baremonconsulting/baremon-access-regression/blob/v0.1.0/examples/reference/README.md)
  exercises row loss. The [automated synthetic lab (v0.1.0)](https://github.com/baremonconsulting/baremon-access-regression/blob/v0.1.0/examples/lab/README.md)
  exercises both row loss and a masking regression.
- [Run report v1](https://github.com/baremonconsulting/baremon-access-regression/blob/v0.1.0/docs/run-report-v1.md)
  and [run report v2](https://github.com/baremonconsulting/baremon-access-regression/blob/v0.1.0/docs/run-report-v2.md)
  define the JSON formats. The [versioned result store](https://github.com/baremonconsulting/baremon-access-regression/blob/v0.1.0/examples/results/README.md)
  documents import and readback in Snowflake.
- [Trusted Snowflake runs (v0.1.0)](https://github.com/baremonconsulting/baremon-access-regression/blob/v0.1.0/docs/trusted-snowflake-ci.md)
  explains the upstream live CI setup. Public pull-request checks run offline.
- The [release quickstart (v0.1.0)](https://github.com/baremonconsulting/baremon-access-regression/blob/v0.1.0/docs/quickstart.md)
  covers a clean-checkout walkthrough, a live Snowflake exercise and an
  expectation for another table.

## Scope and limitations

These limits apply to the released v0.1.0 CLI and the development checkout.

- A test `PASS` means the specified query returned the exact expected rows and
  values, or the expected denial was confirmed under the runner's documented
  criteria, in its verified session. A measured mismatch is `FAIL`, and an
  operational error is `ERROR`. A suite `PASS` requires every planned test to
  pass and no run-level error. Missing terminal results or a run-level error
  make the suite `INCOMPLETE`, even when a selected profile passes.
- The runner checks the account, user, primary role, warehouse, database, schema
  and `IS_AGENT_ACTIVATED` in the same session used by the query, with secondary
  roles disabled. Profile `user_type` declares the expected agent flag
  (`SERVICE` means false, `SERVICE_AGENT` means true). Snowflake supports
  multiple agent-active execution contexts. The catalog user type and actual
  Cortex Agent tool calls are outside this verification.
- Keep expectations limited to synthetic control rows with stable keys and
  dummy values. Versioned expectation YAML contains exact expected values.
  Keep real personal, customer and other sensitive values out of the repository.
- Comparing attempts depends on accurate declared data, expectation and profile
  context revisions, matching test coverage and matching verified agent flags.
  Equal revision labels alone cannot establish that the underlying data,
  queries and effective access context are unchanged.
- The `SELECT`/`WITH` prefix check and single-statement execution constraint
  provide limited query validation. The runner provides no security sandbox.
  Security depends on reviewed SQL from a trusted revision and dedicated
  least-privilege test identities in an authorized, isolated test environment.
- Results cover the tested query, identity, context and expectation. Account-wide
  access inventory, exhaustive grant or policy coverage, end-to-end Cortex Agent
  validation and regulatory compliance assessment are outside the product scope.

See the [detailed boundaries and synthetic-row pattern](docs/snowflake-testing.md#scope-and-limitations)
and [Snowflake agent identity](https://docs.snowflake.com/en/user-guide/agent-identity).

## Development checkout (unreleased)

The `main` branch currently builds the development version `0.2.0.dev0`.
Use a separate checkout and virtual environment when developing or evaluating
unreleased functionality.

```bash
git clone --branch main https://github.com/baremonconsulting/baremon-access-regression.git baremon-access-regression-dev
cd baremon-access-regression-dev
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install .
baremon-access-regression --version
```

The development checkout adds the standalone `merge` and `store` commands
for [trusted CI report pipelines](docs/snowflake-testing.md#assemble-and-store-reports-from-separate-ci-jobs)
and the [sanitized `junit` XML export](docs/snowflake-testing.md#export-junit-xml-for-ci).
These commands are unreleased and require the development installation.

The [GitHub Action setup guide](docs/github-action.md) also describes an
unreleased addition to `main`. The Action currently installs the verified
v0.1.0 wheel, so its CLI has the released command set.

## Project status

The package includes the CLI and typed Python modules. To run suites in
Snowflake, install `.[snowflake]` from the checkout matching your chosen
version. Keep that checkout for the example suites, reports and Streamlit demo.
The [roadmap](docs/roadmap.md) tracks released and development scope, and
[the changelog](CHANGELOG.md) records releases. Maintainers can follow the
[release procedure](docs/release.md) to qualify and publish distributions.

Maintainer [`baremonconsulting`](https://github.com/baremonconsulting).
See [support](SUPPORT.md), [contributing](CONTRIBUTING.md) and the
[security policy](SECURITY.md). Baremon Access Regression is licensed under
[Apache License 2.0](LICENSE). See [NOTICE](NOTICE) for copyright and
project affiliation information.

The [migration guide](docs/migration.md) maps the former names and explains
how to find earlier reports with their original IDs.
