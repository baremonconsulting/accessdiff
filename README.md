# Baremon Access Regression

[![Public checks](https://github.com/baremonconsulting/baremon-access-regression/actions/workflows/public-checks.yml/badge.svg?branch=main)](https://github.com/baremonconsulting/baremon-access-regression/actions/workflows/public-checks.yml)

Snowflake access policies can change the rows or masked values a query returns.
Baremon Access Regression helps data-platform, governance and security engineers
catch those regressions by testing selected queries against versioned
expectations in verified ordinary and agent-active direct SQL sessions.

Compare results before and after a policy change to see which expectations
still hold and which need attention.

[Latest release (v0.1.0)](https://github.com/baremonconsulting/baremon-access-regression/releases/tag/v0.1.0) · [Quickstart](#install-the-released-version) · [Offline viewer](#inspect-the-results) · [Apache-2.0](LICENSE)

## Install the released version

Try a masking regression in five commands. Use Git, a POSIX shell and CPython
3.12 with `venv` and pip on Linux x64. On Ubuntu, the `python3.12-venv`
package may be needed. Start in a directory where the new checkout can be
created. Installation needs GitHub and package access. The comparison reads
bundled synthetic reports and needs no Snowflake account.

```bash
git clone --branch v0.1.0 --depth 1 https://github.com/baremonconsulting/baremon-access-regression.git
cd baremon-access-regression
python3.12 -m venv .venv
.venv/bin/python -m pip install \
  'https://github.com/baremonconsulting/baremon-access-regression/releases/download/v0.1.0/baremon_access_regression-0.1.0-py3-none-any.whl#sha256=9c949016728d06d0f004883aeacfd023428c71fc430f4204081f009f44bd97eb'
.venv/bin/baremon-access-regression diff examples/reports/v2/pass.json examples/reports/v2/mask-loss.json
```

The released CLI prints the following result. Exit code `1` is expected for
this deliberate synthetic regression.

```text
Baseline example-pass · attempt 2 · PASS
  Policy team-visibility-v1 · UTC start 2026-01-02T03:04:05.000000Z
Candidate example-mask-loss · attempt 2 · FAIL
  Policy unmask-a-002-v1 · UTC start 2026-01-02T03:04:24.000000Z
a_agent / a_agent_tickets · Regression · PASS -> FAIL (CONTACT_VALUE_MISMATCH)
  The candidate missed an expectation met by the baseline.
a_service / a_service_tickets · Unchanged · PASS -> PASS
  Both attempts met the expectation.
b_service / b_service_tickets · Unchanged · PASS -> PASS
  Both attempts met the expectation.
```

The masking expectation fails in the agent-active example. Both ordinary
profiles still pass. The wheel URL includes the published SHA-256 digest for
pip to verify. GitHub Releases is the default distribution channel. Production
PyPI publication is deferred. The release includes the wheel, source archive
and [checksums](docs/release.md#publish-the-same-files).

Continue with the [user quickstart](docs/quickstart.md) for offline suite and
connection-template validation and a first authorized synthetic-table test.

## Inspect the results

![Offline Baremon Access Regression viewer showing one masking regression and two unchanged passing tests](docs/media/masking-regression-v0.1.0.png)

*The v0.1.0 Streamlit viewer comparing the same bundled synthetic reports.*

Use the [released offline viewer guide](https://github.com/baremonconsulting/baremon-access-regression/blob/v0.1.0/examples/streamlit/README.md)
and select **Masking regression (V2)** to inspect the diagnostic and verified
session flags. The viewer also supports row loss, query errors, incomplete
runs and incomparable runs. It runs locally after dependencies are installed.

## Scope and limitations

- A test `PASS` means the selected query returned the exact expected rows and
  values, or the expected denial was confirmed under the runner's documented
  criteria, in its verified session. A measured mismatch is `FAIL`, and an
  operational error is `ERROR`. A suite `PASS` requires every planned test to
  pass and no run-level error. Missing terminal results or a run-level error
  make the suite `INCOMPLETE`.
- The runner checks the account, user, primary role, warehouse, database, schema
  and `IS_AGENT_ACTIVATED` in the same session used by the query, with secondary
  roles disabled. Profile `user_type` declares the expected agent flag
  (`SERVICE` means false, `SERVICE_AGENT` means true). Catalog user type, actual
  Cortex Agent tool calls and the agent's response are outside this verification.
- Comparisons require matching required profiles, planned tests, verified agent
  flags and declared data, expectation and profile context revisions. Maintain revision labels
  against the actual inputs. Use only synthetic control rows with stable keys
  and dummy values in versioned expectations.
- Use reviewed SQL from a trusted revision and dedicated least-privilege test
  identities in an authorized, isolated environment. The runner's input checks
  provide limited query validation and no security sandbox.
- Coverage is limited to the tested queries, identities, contexts and
  expectations. Account-wide access discovery, exhaustive privilege or policy
  coverage, end-to-end Cortex Agent evaluation and regulatory compliance
  assessment are outside the product scope.

See the [detailed boundaries and synthetic-row pattern](docs/snowflake-testing.md#scope-and-limitations)
and [Snowflake agent identity](https://docs.snowflake.com/en/user-guide/agent-identity).

## Supported environments

The reference lab for row access and masking policies requires Snowflake
Enterprise Edition or higher. Supported authentication paths for live checks
are named local key-pair connections and GitHub Actions workload identity
federation. Live checks use the `snowflake` package extra from the corresponding
release or development checkout. See the [CLI guide for the released version](https://github.com/baremonconsulting/baremon-access-regression/blob/v0.1.0/docs/snowflake-testing.md)
and the [trusted Snowflake CI guide](https://github.com/baremonconsulting/baremon-access-regression/blob/v0.1.0/docs/trusted-snowflake-ci.md).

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
to the matrix above. The source-only offline viewer can also run on Python 3.11.
Native Windows is currently unsupported. Intel macOS, Linux arm64 and newer
Python versions are outside the qualified local matrix.

The development package supports PyYAML `>=6.0.2,<=6.0.5` and the optional
Snowflake Connector for Python `>=4.8.1,<=5.4.0`. Public CI qualifies hash-locked
lower and upper endpoints. The protected live workflow uses PyYAML 6.0.4 and
connector 5.3.0. The v0.1.0 release pins its own dependencies. See the
[tested dependency matrix](docs/ci-supply-chain.md#dependency-range-policy).

New JSON reports and the development JUnit XML export require an existing
writable output directory on a filesystem that supports hard links. JSON report
checkpoints also require atomic replacement. See the
[report filesystem requirements](docs/run-report-v1.md#report-output-filesystem).

## Run and inspect the released version

- [Release quickstart (v0.1.0)](https://github.com/baremonconsulting/baremon-access-regression/blob/v0.1.0/docs/quickstart.md) for a clean-checkout walkthrough and synthetic Snowflake lab.
- [CLI and Python guide (v0.1.0)](https://github.com/baremonconsulting/baremon-access-regression/blob/v0.1.0/docs/snowflake-testing.md) for suites, execution and report comparison.
- [Reference fixture](https://github.com/baremonconsulting/baremon-access-regression/blob/v0.1.0/examples/reference/README.md) and [automated synthetic lab](https://github.com/baremonconsulting/baremon-access-regression/blob/v0.1.0/examples/lab/README.md) for row-access and masking test scenarios.
- [Report V1](https://github.com/baremonconsulting/baremon-access-regression/blob/v0.1.0/docs/run-report-v1.md), [report V2](https://github.com/baremonconsulting/baremon-access-regression/blob/v0.1.0/docs/run-report-v2.md) and [result store](https://github.com/baremonconsulting/baremon-access-regression/blob/v0.1.0/examples/results/README.md) for the versioned report formats and stored results.

## Development checkout (unreleased)

The `main` branch builds `0.2.0.dev0`. Use a separate checkout and virtual
environment to try its unreleased features. These include the standalone
`merge` and `store` commands for [trusted CI report pipelines](docs/snowflake-testing.md#assemble-and-store-reports-from-separate-ci-jobs),
the sanitized [`junit` XML export](docs/snowflake-testing.md#export-junit-xml-for-ci)
and [private local mismatch details](docs/snowflake-testing.md#inspect-a-mismatch-locally),
as well as the [GitHub setup Action](docs/github-action.md). The Action currently
installs the verified v0.1.0 wheel and uses the released command set.

```bash
git clone --branch main https://github.com/baremonconsulting/baremon-access-regression.git baremon-access-regression-dev
cd baremon-access-regression-dev
python3.12 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/baremon-access-regression --version
```

After installing a development build, `baremon-access-regression init starter`
creates a new directory with the bundled synthetic suite, configuration
templates and report examples. The [user quickstart](docs/quickstart.md)
describes the package-only offline walkthrough.

## Project status

Follow the [roadmap](docs/roadmap.md), [changelog](CHANGELOG.md) and
[release procedure](docs/release.md) and [maintainer qualification](docs/release-qualification.md). See the [public CLI checks](.github/workflows/public-checks.yml),
[offline viewer checks](.github/workflows/offline-streamlit.yml) and
[warehouse viewer guide](examples/streamlit/README.md#stored-runs-in-snowflake).

Baremon Access Regression is independently maintained by Baremon s.r.o.
([baremonconsulting](https://github.com/baremonconsulting)) under the
[Apache License 2.0](LICENSE). Snowflake and related product names are
trademarks of their respective owners. This project has no affiliation with,
endorsement by or sponsorship from Snowflake Inc. See [NOTICE](NOTICE).

[Support](SUPPORT.md) · [Contributing](CONTRIBUTING.md) · [Security policy](SECURITY.md) · [Migration guide](docs/migration.md)
