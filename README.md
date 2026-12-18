# Baremon Access Regression

[![Public checks](https://github.com/baremonconsulting/baremon-access-regression/actions/workflows/public-checks.yml/badge.svg?branch=main)](https://github.com/baremonconsulting/baremon-access-regression/actions/workflows/public-checks.yml)

Baremon Access Regression tests who can see which rows and values in Snowflake. It verifies
each SQL session before querying and compares its result with versioned
expectations. Separate `SERVICE` and `SERVICE_AGENT` sessions let a team check
whether a policy change affects an ordinary service and an agent differently.

## Get started

Try the [offline Streamlit demo](examples/streamlit/README.md) to compare
bundled synthetic reports. The demo runs from source on Python 3.11 or 3.12
and requires no Snowflake account.

Public CI tests the CLI on Python 3.12 and 3.13. Install it from source with
`venv` and `pip` to validate the bundled profile file locally.

```bash
git clone https://github.com/baremonconsulting/baremon-access-regression.git
cd baremon-access-regression
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install .
python -m baremon_access_regression --version
baremon-access-regression check-profiles examples/profiles.toml
```

Follow the [release quickstart](docs/quickstart.md) for a clean-checkout walkthrough,
a live Snowflake exercise and an expectation for another table.

## Run and inspect tests

- [Baremon Access Regression CLI and Python guide](docs/snowflake-testing.md) covers offline
  suite validation, execution in Snowflake and local comparison of V1 and V2
  reports with `baremon-access-regression diff`. The development checkout also
  provides standalone `merge` and `store` for trusted CI report pipelines,
  and [sanitized JUnit XML output](docs/snowflake-testing.md#export-junit-xml-for-ci).
- The [manual reference fixture](examples/reference/README.md) exercises
  row loss. The [automated synthetic lab](examples/lab/README.md) exercises
  both row loss and a masking regression.
- [Run report v1](docs/run-report-v1.md) and [run report v2](docs/run-report-v2.md)
  define the JSON formats. The
  [versioned result store](examples/results/README.md) documents import and
  readback in Snowflake.
- [Trusted Snowflake runs](docs/trusted-snowflake-ci.md) explains the upstream
  live CI setup. Public pull-request checks run offline.
- [GitHub Action setup](docs/github-action.md) shows how to reuse the released
  CLI in another repository's public and protected workflows.

## Project status

The package includes the CLI and typed Python modules. Install `.[snowflake]` from the checkout to run suites in Snowflake.
Keep the checkout for the example suites, reports and Streamlit demo. The
[roadmap](docs/roadmap.md) tracks the first release and
[the changelog](CHANGELOG.md) records releases. Maintainers can follow the
[release procedure](docs/release.md) to qualify and publish distributions.

Maintainer [`baremonconsulting`](https://github.com/baremonconsulting).
See [support](SUPPORT.md), [contributing](CONTRIBUTING.md) and the
[security policy](SECURITY.md). Baremon Access Regression is licensed under
[Apache License 2.0](LICENSE).

The [migration guide](docs/migration.md) maps the former names and explains
how to find earlier reports with their original IDs.
