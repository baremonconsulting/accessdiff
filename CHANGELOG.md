# Changelog

## [Unreleased]

Development builds on `main` use version `0.2.0.dev0`.

### Added

- Add a reusable [GitHub setup Action](https://github.com/baremonconsulting/baremon-access-regression/pull/33)
  that installs the verified v0.1.0 wheel with SHA-256 verification and
  hash-locked dependencies.
- Assemble independently collected profile reports with `merge` and import
  verified sanitized V1 or V2 reports with `store`, preserving report outcomes
  and a SHA-256 receipt across trusted CI jobs.
- Convert sanitized V1 or V2 JSON reports to JUnit XML with `junit`. Preserve
  access deviations, operational errors, skipped tests and incomplete runs
  as distinct CI outcomes.
- Check documentation links and anchors as part of the public CI gate.
- Export a synthetic starter suite, configuration templates and versioned
  report examples from an installed package with `init`.
- Offer explicit local mismatch diagnostics for an authorized reader, with
  keys and differing column names and a separate option for compared values.
  Preserve the sanitized V1 and V2 report contract.

### Changed

- Identify development builds with a development version, use GitHub Releases
  as the default distribution channel, and complete distribution metadata.
- Clarify PASS, agent-active direct SQL verification, synthetic expectations,
  declared comparison revisions and trusted-query boundaries.
- Qualify the CLI and offline viewer on macOS arm64 as well as Linux x64,
  add CPython 3.13 offline viewer checks, and document platform and report
  filesystem requirements.
- Declare bounded runtime dependency ranges, qualify their endpoints in
  hash-locked CI and document installation with current Snowflake tools.
- Require hash-locked dependencies for all workflow installation paths,
  use qualified Python versions for weekly Dependabot proposals, and document
  how to complete dependency updates and verify the deployment and reference locks.
- Tighten Ruff, strict mypy and complexity checks while retaining the
  branch-inclusive coverage gate.
- Complete repository community guidance, private security reporting,
  maintainer ownership and copyright notices in the distributions.
- Update the security policy with supported versions and an acknowledgment target.
- Add a five-command offline README walkthrough with the actual released CLI
  output and a screenshot of the released viewer. Ship the screenshot in the
  source distribution.
- Separate released, unreleased and planned scope in the roadmap and reconcile
  the contributor guide, quickstart and published release references.
- Separate the user quickstart from maintainer release qualification. Provide a
  placeholder named connection and verify the single-table example configuration
  locally. Clarify the historical and current deployment CLI qualification scopes.
- Document the proposed aggregate and range expectation contract, including
  precision, synthetic examples and boundary verification for future implementation.

### Verification and maintenance

- Record the independent synthetic-table expectation validation and document
  the lab configuration fingerprint command.
- Attach the checksummed sanitized validation evidence to v0.1.0 and document
  release provenance, historical runs and evidence retention.
- Use functional maintainer workflow names, retire the archived one-time
  release check, document migration and limit the source distribution to public
  CI and lab examples, reusable Action inputs and user-facing documentation.
- Derive the maintainer deployment CLI version check from the pinned direct
  requirement and verify its version guard offline. Verify that documented
  quickstart examples are included in the source archive.

## [0.1.0] - 2026-12-17

[Changes from the initial development commit](https://github.com/baremonconsulting/baremon-access-regression/compare/185686cadbad3eb0e7070bfc45bef0001bcb8156...v0.1.0)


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

[Unreleased]: https://github.com/baremonconsulting/baremon-access-regression/compare/v0.1.0...main
[0.1.0]: https://github.com/baremonconsulting/baremon-access-regression/releases/tag/v0.1.0
