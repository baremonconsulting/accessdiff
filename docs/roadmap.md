# AccessDiff roadmap

AccessDiff exercises data access in Snowflake using independently verified
ordinary service and agentic SQL sessions. The reference suite uses synthetic
data and checks visibility and masking against versioned expectations.

The development checkout includes V1 run reports, a local Streamlit demo,
and an automated lab that exercises row visibility and masking changes.
The first release also requires independent reproduction from a clean setup.
See [changes on the development branch](../CHANGELOG.md).

## Planned for v0.1.0

- **Reproducible installation and lab.** Document supported Python versions,
  package licensing, and setup and cleanup of an isolated synthetic lab.
- **Expectations for your own data.** Support named columns, typed and composite
  keys, SQL nulls, and explicitly expected access denial. Distinguish a measured
  access regression from an execution error.
- **Versioned run reports.** Preserve read access to existing v1 reports and
  add timing and environment versions in a new report contract. Archive
  sanitized outcomes and verify their storage after both successful and failing
  test runs.
- **Shared comparison.** Use the same comparison rules in the CLI and the
  Streamlit app deployed in Snowflake. Check that the data, expectations and verified context
  are comparable, and show incomplete runs separately.
- **Release verification.** Repeat the baseline, planned regression and restored
  baseline from a clean setup. Check that a viewer can see the differences in
  Streamlit with limited access and that the lab can be removed safely.

## After v0.1.0

Later work may include standalone report assembly and storage commands,
additional CI integrations, aggregate expectations, JUnit output, and scheduled
live checks. A coverage study with an external team will inform priorities.
Testing queries actually executed by a Cortex Agent has its own acceptance
criteria.

See the [current documentation](../README.md) for functionality available today.
