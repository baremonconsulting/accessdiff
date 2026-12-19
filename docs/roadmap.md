# Baremon Access Regression roadmap

Baremon Access Regression checks selected Snowflake data-access outcomes in
verified ordinary and agent-active direct SQL sessions. The reference suite uses synthetic
data and checks visibility and masking against versioned expectations.

The [v0.1.0 release](https://github.com/baremonconsulting/baremon-access-regression/releases/tag/v0.1.0)
includes V1 and V2 run reports, a local Streamlit demo and an automated lab
that exercises row visibility and masking changes. The release was
independently reproduced from a clean setup.
See [changes on the development branch](../CHANGELOG.md).

## Scope released in v0.1.0

- **Reproducible installation and lab.** Documented supported Python versions,
  package licensing, and setup and cleanup of an isolated synthetic lab.
- **Expectations for synthetic controls.** Supports named columns, typed and composite
  keys, SQL nulls, and explicitly expected access denial. Distinguishes a
  measured access regression from an execution error.
- **Versioned run reports.** Verified live storage and readback of sanitized V2
  reports after successful and failing test runs. The result viewer reads both
  timed attempts and historical V1 results.
- **Shared comparison.** The CLI and Streamlit app deployed in Snowflake use
  the same comparison rules, check declared data, expectation and profile context
  revisions and verified agent flags, and show incomplete runs separately.
- **Release verification.** The baseline, planned regression and restored
  baseline were repeated from a clean setup. The viewer and scoped cleanup
  were verified.

## Development checkout (unreleased)

The `main` branch builds the development version `0.2.0.dev0`. Changes in this
version include standalone report assembly and storage, sanitized JUnit output
for CI, the GitHub setup Action, qualified dependency ranges, expanded public
CI and updated distribution metadata and documentation.
The development package also provides bundled starter examples through `init`
and optional local mismatch diagnostics for the reader's verified test session.

The setup Action currently installs the released v0.1.0 wheel. Follow the
[Unreleased changelog](../CHANGELOG.md#unreleased) for changes under development.
Publication of the next stable release, including a decision on production
PyPI distribution, is planned separately.

## Planned work

- Additional CI integrations and scheduled live checks.
- Implement the [proposed aggregate and range expectation contract](aggregate-expectations-design.md)
  after design review and separate implementation qualification.
- A coverage study with an external team to inform priorities.
- End-to-end testing of queries actually executed by a Cortex Agent, subject to
  its own acceptance criteria.

Live qualification and new features have their own acceptance and release gates.

See the [current documentation](../README.md) for functionality available today
and its [scope and limitations](../README.md#scope-and-limitations).
