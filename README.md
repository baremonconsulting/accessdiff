# Baremon Access Regression

[![Public checks](https://github.com/baremonconsulting/baremon-access-regression/actions/workflows/public-checks.yml/badge.svg?branch=main)](https://github.com/baremonconsulting/baremon-access-regression/actions/workflows/public-checks.yml)

Baremon Access Regression tests who can see which rows and values in Snowflake. It verifies
each SQL session before querying and compares its result with versioned
expectations. Separate `SERVICE` and `SERVICE_AGENT` sessions let a team check
whether a policy change affects an ordinary service and an agent differently.

## Install the released version

Public CI tests the CLI on Python 3.12 and 3.13. Install the latest release,
[v0.1.0](https://github.com/baremonconsulting/baremon-access-regression/releases/tag/v0.1.0),
from its published wheel.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install \
  'https://github.com/baremonconsulting/baremon-access-regression/releases/download/v0.1.0/baremon_access_regression-0.1.0-py3-none-any.whl'
baremon-access-regression --version
```

The expected version is `0.1.0`. The release includes the wheel, source
distribution and `SHA256SUMS` for
[checksum verification](docs/release.md#publish-the-same-files).

Use the matching tagged checkout for the bundled examples:

```bash
git clone --branch v0.1.0 --depth 1 https://github.com/baremonconsulting/baremon-access-regression.git
cd baremon-access-regression
baremon-access-regression check-profiles examples/profiles.toml
```

Try the [v0.1.0 offline Streamlit demo](https://github.com/baremonconsulting/baremon-access-regression/blob/v0.1.0/examples/streamlit/README.md)
to compare bundled synthetic reports. The demo runs from source on Python 3.11
or 3.12 and requires no Snowflake account.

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
[Apache License 2.0](LICENSE).

The [migration guide](docs/migration.md) maps the former names and explains
how to find earlier reports with their original IDs.
