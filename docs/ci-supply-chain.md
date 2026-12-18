# CI dependency integrity and maintenance

The repository installs Python dependencies from version-pinned requirements
with SHA-256 hashes and requires binary wheels. Build dependencies are
installed from those locks before building the checked-out project with
`--no-index --no-build-isolation --check-build-dependencies --no-deps`.
External GitHub Actions use full commit SHAs.

## Installation paths

| Installation | Dependency locks and integrity checks | Qualified environment |
| --- | --- | --- |
| Public CLI checks and release build | `tests/requirements-reference.txt` and `tests/requirements-quality.txt` (includes the build backend) | CLI: CPython 3.12/3.13 on Ubuntu x64 and macOS arm64; release build: CPython 3.12 on Ubuntu x64 |
| Fresh wheel and source-distribution checks | Reference lock, build lock for the source distribution, verified local wheelhouse | Public CLI matrix |
| Trusted smoke, reference checks and lab | Reference and build locks, plus `tests/requirements-snowflake.txt` for connector jobs | CPython 3.12 on Ubuntu x64 |
| Historical custom-expectation validation | Reference and connector locks at the immutable v0.1.0 commit, plus the backend entry from that commit's quality lock | CPython 3.12 on Ubuntu x64 |
| Reusable setup Action and release readback | SHA-256 verification of the released wheel, reference lock, connector lock when requested by the setup Action | CPython 3.12 on Ubuntu x64 |
| Offline Streamlit viewer | `examples/streamlit/requirements.txt` | CPython 3.11/3.12/3.13 on Ubuntu x64 and macOS arm64 |
| Snowflake CLI for viewer deployment | `tests/requirements-snowflake-cli.txt` | CPython 3.12 on Ubuntu x64 |

The protected installation steps remove the OIDC request environment
variables before dependency installation. Snowflake profile secrets are
provided to the subsequent execution steps. The managed warehouse Streamlit
environment uses its own package manifest and runtime qualification.

## Update dependencies

Dependabot proposes weekly GitHub Actions and pip updates in the root,
the local lab Action, the test requirements directory and the offline viewer
directory. Review each proposal, including its transitive changes, wheel
hashes and full Action commit SHAs. Merge through the normal reviewed PR
process after the applicable checks pass.

The build, quality, Snowflake CLI and Streamlit requirements include direct
input files and the regeneration command in each generated lock's header.
Use uv 0.13.14 and the public package index, from the repository root.
Keep the build backend version in `pyproject.toml`, the build input and both
build and quality locks aligned. Update the base and optional connector pins
in `pyproject.toml` together with their reference and connector locks. Resolve
the reference lock for the CLI matrix and the connector lock for the
protected Linux CPython 3.12 environment. Retain the SHA-256 hashes of the
compatible wheels for each supported target. Re-run the public matrix and
the corresponding protected installation checks in clean environments after
regenerating locks. Qualify deployment changes in the approved environment
before live use.

See [pip secure installs](https://pip.pypa.io/en/stable/topics/secure-installs/),
[uv lock generation](https://docs.astral.sh/uv/pip/compile/) and
[Dependabot configuration](https://docs.github.com/en/code-security/reference/supply-chain-security/dependabot-options-reference).

## Release provenance decision

Adopt GitHub artifact attestations during the next release qualification.
Attest the exact wheel and source distribution that pass the build and
installation checks, so the provenance can be verified against the source
commit and workflow. Give the attestation step or job the minimum required
permissions (`contents: read`, `id-token: write` and `attestations: write`),
pin the attestation Action to a full commit SHA and verify both artifacts with
`gh attestation verify` before promotion. Retain `SHA256SUMS` and `SOURCE`
alongside the attestations. The v0.1.0 release has its existing checksum and
source record. Introducing release attestations requires a separately
reviewed workflow change and qualification.

See [GitHub artifact attestations](https://docs.github.com/en/actions/how-tos/secure-your-work/use-artifact-attestations/use-artifact-attestations).

## Scorecard, lint and type-check decisions

Evaluate [OpenSSF Scorecard](https://securityscorecards.dev/) as an advisory
check in a separate reviewed change. Establish the appropriate permissions
and result publication settings before enabling a scheduled workflow or
using its score as a release criterion.

Keep the current Ruff and mypy policy for this dependency change.
The baseline from Ruff 0.17.7 reports 10 `B905` findings, 15 `I001` findings
and one `UP017` finding when checking `B`, `I` and `UP`. Mypy 2.4.1
reports five errors under `--strict`. Plan a focused follow-up to expand
these checks, reviewing any change to `zip` cardinality assumptions and
typing behavior with their existing tests. The configured format, lint,
type and branch-coverage gates continue to run on the public CLI matrix.
