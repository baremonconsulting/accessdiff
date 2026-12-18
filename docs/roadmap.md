# Baremon Access Regression roadmap

Baremon Access Regression exercises data access in Snowflake using independently verified
ordinary service and agentic SQL sessions. The reference suite uses synthetic
data and checks visibility and masking against versioned expectations.

The development checkout includes V1 and V2 run reports, a local Streamlit demo,
and an automated lab that exercises row visibility and masking changes.
The first release also requires independent reproduction from a clean setup.
See [changes on the development branch](../CHANGELOG.md).

## Planned for v0.1.0

- **Reproducible installation and lab.** Document supported Python versions,
  package licensing, and setup and cleanup of an isolated synthetic lab.
- **Expectations for your own data.** Support named columns, typed and composite
  keys, SQL nulls, and explicitly expected access denial. Distinguish a measured
  access regression from an execution error.
- **Versioned run reports.** Verify live storage and readback of sanitized V2
  reports after successful and failing test runs. Check that the result viewer
  can read both timed attempts and historical V1 results.
- **Shared comparison.** Use the same comparison rules in the CLI and the
  Streamlit app deployed in Snowflake. Check that the data, expectations and verified context
  are comparable, and show incomplete runs separately.
- **Release verification.** Repeat the baseline, planned regression and restored
  baseline from a clean setup. Check that a viewer can see the differences in
  Streamlit with limited access and that the lab can be removed safely.

## After v0.1.0

The development checkout includes standalone report assembly and storage
commands for trusted CI. Later work may include additional CI integrations,
aggregate expectations, JUnit output, and scheduled live checks. A coverage study with an external team will inform priorities.
Testing queries actually executed by a Cortex Agent has its own acceptance
criteria.

See the [current documentation](../README.md) for functionality available today.
