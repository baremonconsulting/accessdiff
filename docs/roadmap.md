# Baremon Access Regression roadmap

Baremon Access Regression exercises data access in Snowflake using independently verified
ordinary service and agentic SQL sessions. The reference suite uses synthetic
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

The development version on `main` adds standalone report assembly, storage,
sanitized JUnit output for CI and the GitHub setup Action. The Action
currently installs the released v0.1.0 wheel. Later work may include additional CI integrations,
aggregate expectations and scheduled live checks. A coverage study with an
external team will inform priorities.
Testing queries actually executed by a Cortex Agent has its own acceptance
criteria.

See the [current documentation](../README.md) for functionality available today
and its [scope and limitations](../README.md#scope-and-limitations).
