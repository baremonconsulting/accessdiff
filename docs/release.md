# Qualify and publish a release

Use the [quickstart](quickstart.md) for independent verification before
tagging a release. Record the full source SHA, the exact PASS, planned FAIL
and restored PASS results for both scenarios, the Streamlit viewer and
cleanup check, and the custom expectation added during reproduction. Each
receipt should identify the verified source and its test environment.

## Verify the candidate

1. Confirm required public checks on the approved commit on `main`.
   Check `pyproject.toml`, `LICENSE` and the version section in
   [the changelog](../CHANGELOG.md). Create the reviewed `v0.1.0` tag at
   that commit. Check the peeled tag commit before dispatching.
2. Configure `testpypi` and `pypi` as distinct GitHub deployment environments
   with the approved release tag policy and reviewers. In the corresponding
   index, register a Trusted Publisher for
   `baremonconsulting/baremon-access-regression`, `release.yml` and that
   environment. Use the pending publisher flow for a new project.
   [PyPI setup](https://docs.pypi.org/trusted-publishers/adding-a-publisher/) ·
   [GitHub environments](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)
3. Dispatch [Release Python distributions](../.github/workflows/release.yml)
   on the tag with `destination=testpypi` and `expected_revision` equal
   to its full commit SHA. Leave `candidate_run_id` empty.
4. Save the successful run ID and the `release-candidate` artifact. It
   contains the wheel, sdist, `SHA256SUMS` and `SOURCE`. The build job checks
   licenses, package metadata, synthetic reports and clean installs of both
   archives. The TestPyPI verification job downloads both published files,
   checks their digests and installs the verified wheel in a fresh environment.

The build job has read-only repository access. Publishing jobs receive
OIDC permission in their own deployment environments and take the prepared
files from a completed build. TestPyPI dependency installation uses the
pinned project dependencies from the normal package index.

## Publish the same files

After the candidate is verified and production publication is approved,
dispatch the workflow on the same tag with `destination=pypi`,
`expected_revision` and `candidate_run_id`. Promotion checks the source
and successful TestPyPI verification, then uploads the same archives.
Confirm that the PyPI files match both SHA-256 digests.

Create the GitHub release for the existing verified tag. Use the version
section of the changelog for the release notes and include the approved
reproduction reference, supported scope, wheel, sdist, `SHA256SUMS` and
`SOURCE`. Download the packages under `dist/` beside `SHA256SUMS` and run
`sha256sum --check SHA256SUMS` when verifying the release assets. `SOURCE`
identifies the repository, tag, full commit SHA and build workflow run.

If an index upload stops partway through, compare the files already present
with the candidate digests before authorizing a retry. Preserve the original
candidate and retain the verification run before its artifacts expire.
