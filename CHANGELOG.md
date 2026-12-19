# Changelog

## Unreleased

- Use functional maintainer workflow names, retire the archived one-time
  release check, document the migration, and limit the source distribution
  to the public CI and lab examples and reusable Action inputs.
- Derive the maintainer deployment CLI version check from the pinned
  direct requirement and verify its version guard offline.
- Declare bounded runtime dependency ranges, qualify their endpoints in
  hash-locked CI and document installation with current Snowflake tools.
- Complete distribution metadata and document GitHub Releases as the
  default channel, with checksum-verified wheel installation.
- Add repository community guidance, a private security reporting link,
  maintainer ownership and copyright notices in the distributions.
- Require hash-locked dependencies for all workflow installation paths,
  add weekly Dependabot update proposals, and record release provenance
  and quality-check decisions.
- Qualify the CLI and offline viewer on macOS arm64 as well as Linux x64,
  add Python 3.13 offline viewer checks, and document platform and report
  filesystem requirements.
- Clarify the scope of PASS, the profile's expected agent flag, synthetic
  expectations, declared comparison revisions and trusted-query boundaries.
- Identify development builds with a development version and direct released
  installations to the matching GitHub Release.
- Add a reusable GitHub setup Action that installs the verified v0.1.0 wheel
  with SHA-256 verification and hash-locked dependencies.
- Convert sanitized V1 or V2 JSON reports to JUnit XML with `junit`. Preserve
  access deviations, operational errors, skipped tests and incomplete runs
  as distinct CI outcomes.

- Assemble independently collected profile reports with `merge` and import
  verified sanitized V1 or V2 reports with `store`, preserving report outcomes
  and a SHA-256 receipt across trusted CI jobs.

## 0.1.0

- Provide a clean-checkout quickstart and verified release artifacts for
  Python 3.12 and 3.13.
- Bound row reads to the expected count plus one, and verify every case
  on a cursor from its own profile's connection.
- Retain a verified synthetic exercise for a Streamlit review before scoped cleanup.
- Use Snowflake's default Python for the warehouse Streamlit viewer and
  support updating the existing versioned app in place from a reviewed commit.
- Deploy the warehouse-runtime Streamlit viewer from a reviewed revision with
  a dedicated GitHub Actions OIDC identity and read back its live metadata.
- Compare stored attempts in Streamlit using the secure `RESULTS_V2` view.
  Refresh the attempt catalog and inspect the policy and test context of a
  selected regression.
- Compare V1 and V2 reports with `baremon-access-regression diff` in text or JSON. The offline
  Streamlit demo uses the same comparison and shows the V2 attempt time.
- Write V2 run reports with UTC attempt timestamps and verified runtime versions
  using `--report-version 2`. Import them through a versioned Snowflake
  procedure and read timed and historical attempts from `RESULTS_V2`.
- Add version 2 suites with exact named rows, typed keys, SQL NULL and access
  denial expectations. Verify ambiguous access errors with a separately
  configured reader.

- Validate suites and profiles offline with `baremon-access-regression validate`. Use
  `--version` with either `baremon-access-regression` or `python -m baremon_access_regression`.
- Use typed Python functions for profiles, verified sessions and result
  comparison. Install the `snowflake` extra for the Snowflake connector.
  The single-ticket Snowflake pilot is in [the examples](examples/pilot.py).
- Validate Snowflake service and service-agent sessions and compare visible rows
  and masked values with versioned expectations.
- Write and compare V1 run reports, inspect synthetic examples in the offline
  Streamlit demo, and verify sanitized results in the Snowflake result store.
- Exercise row visibility and masking regressions in the automated synthetic
  lab, with restoration and scoped cleanup.
