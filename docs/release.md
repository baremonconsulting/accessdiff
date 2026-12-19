# Qualify and publish a release

GitHub Releases is the default public distribution channel. Production
PyPI publication is deferred until a separate release decision.

Use the [release qualification guide](release-qualification.md) for independent verification before
tagging a release. Record the full source SHA, the exact PASS, planned FAIL
and restored PASS results for both scenarios, the Streamlit viewer and
cleanup check, and the custom expectation added during reproduction. Each
receipt should identify the verified source and its test environment.

## Verify the candidate

1. Prepare the approved release version on `main`. Set `pyproject.toml`
   to the final version (a plain `X.Y.Z` without a development suffix),
   complete the corresponding version section in [the changelog](../CHANGELOG.md),
   and update the version-specific installation and documentation links for
   that release. Confirm `LICENSE`, the installed CLI version and required
   public checks on the exact approved commit. Create the matching
   reviewed `vX.Y.Z` tag at that commit. The release workflow checks the
   final version, tag and approved SHA before building. Check the peeled
   tag commit before dispatching.
2. Configure `testpypi` and `pypi` as distinct GitHub deployment environments
   with the approved release tag policy and reviewers. In the corresponding
   index, register a Trusted Publisher for
   `baremonconsulting/baremon-access-regression`, `release.yml` and that
   environment. Use the pending publisher flow for a new project.
   [PyPI setup](https://docs.pypi.org/trusted-publishers/adding-a-publisher/) ·
   [GitHub environments](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)
3. Dispatch [Release Python distributions](https://github.com/baremonconsulting/baremon-access-regression/blob/main/.github/workflows/release.yml)
   on the tag with `destination=testpypi` and `expected_revision` equal
   to its full commit SHA. Leave `candidate_run_id` empty.
4. Save the successful run ID and the `release-candidate` artifact. It
   contains the wheel, sdist, `SHA256SUMS` and `SOURCE`. The build job checks
   licenses, package metadata, synthetic reports and clean installs of both
   archives. The TestPyPI verification job downloads both published files,
   checks their digests and installs the verified wheel in a fresh environment.

The release publication workflow runs from the reviewed repository
checkout. The [CI dependency maintenance guide](ci-supply-chain.md#installation-paths)
describes the source distribution's public CI and maintainer boundaries.

The build job has read-only repository access. Publishing jobs receive
OIDC permission in their own deployment environments and take the prepared
files from a completed build. TestPyPI dependency installation uses the
pinned project dependencies from the normal package index.

The [release provenance decision](ci-supply-chain.md#release-provenance-decision)
sets the attestation and verification requirements for the next release
qualification.

## Retain qualification evidence

GitHub Actions applies a repository retention period to checks, workflow runs,
commit statuses, artifacts and logs. This public repository uses the 90-day
limit. Individual workflow artifacts use shorter retention periods (7, 14 or
30 days). See [GitHub's retention policy](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-github-actions-settings-for-a-repository#configuring-the-retention-period-for-checks-workflow-runs-commit-statuses-artifacts-and-logs-in-your-repository).

As part of release qualification, capture the accepted reports, receipts,
original artifact digests, run and attempt identifiers, and source revision
before the earliest artifact expiry. Review the public boundary before
publishing the sanitized evidence archive. Include a manifest, per-file
SHA-256 digests and an external checksum of the archive. Keep the original
artifacts, workflow logs and private qualification records in the restricted
project evidence archive.

Attach the approved public archive and its checksum to the corresponding
GitHub Release. Link to both in the release notes and record the restricted
archive in the internal release record. Download the published archives again
and verify their digests and the receipt links before accepting the release.
Keep both durable copies as permanent release evidence. Removal or
replacement requires a separately approved maintainer decision.

The [v0.1.0 validation archive](https://github.com/baremonconsulting/baremon-access-regression/releases/download/v0.1.0/baremon-access-regression-v0.1.0-evidence.zip)
and its [SHA-256 checksum](https://github.com/baremonconsulting/baremon-access-regression/releases/download/v0.1.0/baremon-access-regression-v0.1.0-evidence.sha256)
provide the released example of this evidence record.

## Publish the same files

When production PyPI publication is separately approved and the candidate
is verified, dispatch the workflow on the same tag with `destination=pypi`,
`expected_revision` and `candidate_run_id`. Promotion checks the source
and successful TestPyPI verification, then uploads the same archives.
Confirm that the PyPI files match both SHA-256 digests.

Create the GitHub release for the existing verified tag. Use the version
section of the changelog for the release notes and include the approved
reproduction reference, supported scope, wheel, sdist, `SHA256SUMS`,
`SOURCE`, the verified validation evidence archive and its checksum.
Download the packages under `dist/` beside `SHA256SUMS` and run
`sha256sum --check SHA256SUMS` when verifying the release assets. `SOURCE`
identifies the repository, tag, full commit SHA and build workflow run.

If an index upload stops partway through, compare the files already present
with the candidate digests before authorizing a retry. Preserve the original
candidate and retain the verification run before its artifacts expire.

## Resume development after publication

After the release and its assets have been read back and verified, prepare a
reviewed change on `main` that sets the next planned development version in
`pyproject.toml`. For example, after publishing `v0.2.0`, set
`0.3.0.dev0` for the next development line.

Update the README's default release installation and versioned documentation
links to the newly published release. Keep the development installation and
unreleased functionality explicitly marked, and start the next Unreleased
changelog section. Rebuild and install the development package in a clean
environment, verify both CLI version entry points and run the public checks.
The published tag and distribution files continue to identify that exact
release.
