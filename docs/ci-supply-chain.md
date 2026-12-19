# CI dependency integrity and maintenance

CI installs Python dependencies from version-pinned requirements
with SHA-256 hashes and requires binary wheels. Build dependencies are
installed from those locks before building the checked-out project with
`--no-index --no-build-isolation --check-build-dependencies --no-deps`.
External GitHub Actions use full commit SHAs.

## Installation paths

| Installation | Dependency locks and integrity checks | Qualified environment |
| --- | --- | --- |
| Public CLI checks | `tests/requirements-reference-{min,max}.txt` and `tests/requirements-quality.txt` (includes the build backend) | CPython 3.12/3.13 on Ubuntu x64 and macOS arm64 |
| Public documentation link checks | `tests/requirements-docs.txt`, installed in a separate CI job | CPython 3.12 on Ubuntu x64 |
| Fresh wheel and source-distribution checks | Selected reference endpoint lock, build lock for the source distribution, verified local wheelhouse | Public CLI matrix |
| Offline connector compatibility | `tests/requirements-connector-{min,max}.txt` and quality lock | CPython 3.12 on Ubuntu x64 |
| Offline reference and deployment lock checks | Release reference, build and protected connector locks in one fresh environment, Snowflake CLI lock in a second fresh environment | CPython 3.12 on Ubuntu x64 |
| Release build | `tests/requirements-reference.txt` and quality lock | CPython 3.12 on Ubuntu x64 |
| Maintainer approved revision smoke, reference checks and lab | Reference and build locks, plus `tests/requirements-snowflake.txt` for connector jobs | CPython 3.12 on Ubuntu x64 |
| [Archived custom-expectation validation](migration.md#snowflake-and-github-names) | Reference and connector locks at the immutable v0.1.0 commit, plus the backend entry from that commit's quality lock | CPython 3.12 on Ubuntu x64 |
| Reusable setup Action and release readback | SHA-256 verification of the released wheel, reference lock, connector lock when requested by the setup Action | CPython 3.12 on Ubuntu x64 |
| Offline Streamlit viewer | `examples/streamlit/requirements.txt` | CPython 3.11/3.12/3.13 on Ubuntu x64 and macOS arm64 |
| Snowflake CLI for viewer deployment | `tests/requirements-snowflake-cli.txt` | CPython 3.12 on Ubuntu x64 |

The protected installation steps remove the OIDC request environment
variables before dependency installation. Snowflake profile secrets are
provided to the subsequent execution steps. The managed warehouse Streamlit
environment uses its own package manifest and runtime qualification.

The source distribution includes the public offline checks, reference and
lab workflow examples, and the reusable setup Action with its helper.
The repository's maintainer deployment, release publication and approved
revision smoke workflows stay in the repository checkout, along with
the deployment helper and its dedicated tests. The retired one-time
release validation is documented in the historical mapping.

The maintainer deployment helper reads the expected CLI version from
`tests/requirements-snowflake-cli.in`. Its version check follows the
same direct requirement used to regenerate the hash-locked CLI installation.

## Dependency range policy

The development package declares PyYAML `>=6.0.2,<=6.0.5` and the optional
Snowflake Connector for Python `>=4.8.1,<=5.4.0`. The lower bounds accommodate
the current Snowflake CLI requirements. The upper bounds are the latest
versions qualified in this change. The inclusive bounds describe the
resolver's allowed interval. CI qualifies the endpoint combinations with
hash-locked wheels. Expand the bounds and regenerate the endpoint locks in a
reviewed change before qualifying a new version.

| Qualification | Python and host | PyYAML | Snowflake Connector |
| --- | --- | --- | --- |
| Public CLI lower endpoint | CPython 3.12/3.13, Ubuntu x64 and macOS arm64 | 6.0.2 | Optional connector absent |
| Public CLI upper endpoint | CPython 3.12/3.13, Ubuntu x64 and macOS arm64 | 6.0.5 | Optional connector absent |
| Offline connector lower endpoint | CPython 3.12, Ubuntu x64 | 6.0.2 | 4.8.1 |
| Offline connector upper endpoint | CPython 3.12, Ubuntu x64 | 6.0.5 | 5.4.0 |
| Protected live and release reference | CPython 3.12, Ubuntu x64 | 6.0.4 | 5.3.0 in connector jobs |

The connector endpoint jobs compare installed dependency versions with the
declared bounds, verify connector import and dependency consistency, and run
the bundled offline tests. The
protected live workflow retains its exact reference and connector locks.
Historical live qualification recorded Python 3.12.16, connector 5.3.0 and
Snowflake service version 10.44.101 in the
[v0.1.0 release evidence](https://github.com/baremonconsulting/baremon-access-regression/releases/tag/v0.1.0).
The offline endpoint qualification and the historical live evidence have
their documented scopes.

The `test` extra remains a compatibility alias for `snowflake` from v0.1.0.
Install the developer test tools from the quality lock.

### Installation with other Snowflake tools

Compatibility was evaluated on CPython 3.12.16, Linux x64, using the public
package index. The former exact runtime pins conflict with Snowflake CLI
3.36.0, which requires PyYAML 6.0.2 and connector 4.8.1.

| Installed together with the connector extra | PyYAML | Connector | protobuf | Result |
| --- | --- | --- | --- | --- | --- |
| dbt-snowflake 1.12.6 | 6.0.5 | 5.4.0 | 6.33.6 | Separate environment, dependency check passed |
| Snowflake CLI 3.36.0 | 6.0.2 | 4.8.1 | 5.29.6 | Separate environment, dependency check passed |
| Both tools at those versions | N/A | N/A | N/A | Resolver conflict: dbt-adapters requires protobuf >=6,<7 and Snowflake CLI requires protobuf >=5.29.6,<6 |

The co-installation checks verify dependency resolution, package installation,
the CLI version and connector import in fresh environments. Use separate
environments for those two tool versions.

## Documentation link checks

The public `Documentation links` job checks out the full Git history and
installs the separate hash-locked Markdown parser. It tests the link checker
and verifies clickable links and heading anchors in all tracked Markdown,
including relative images and files, reference-style links, and repository
links to `main`, version tags and immutable commits. Code examples are parsed
as code. The required `Python checks` status also requires this job to pass.

For external URL reachability, the checker uses credential-free HTTPS HEAD
requests to the project's public GitHub routes and known public documentation
origins. It follows redirects within that scope. Release-asset redirects are
checked without downloading archives. Definitive missing or invalid public
targets fail the job. Temporary network or provider failures, other origins
and the sign-in-required private reporting route are explicitly reported as
unverified or restricted. External reachability covers the page or download
URL. Heading and fragment validation applies to repository documents and
their versioned Git refs. The offline repository checks can also run without
probing external links.

Regenerate `tests/requirements-docs.txt` from `tests/requirements-docs.in`
using the command in the lock file. This toolchain is separate from the
installed CLI and connector dependency matrices.

## Update dependencies

Dependabot proposes weekly GitHub Actions updates for the workflows and
both composite Actions. The root pip update scope uses the project's Python
3.12 minimum and includes the test and deployment locks, allowing metadata
and lock updates to be proposed together. The offline viewer has a separate
pip scope with Python 3.11 specified in its local version file. The root
scope excludes the viewer directory to avoid duplicate proposals and to
keep its Python 3.11 requirements in scope. Review each proposal, including
its transitive changes, wheel hashes and full Action commit SHAs. Regenerate
the affected locks for their documented platforms and Python range before
accepting the change through the normal reviewed PR process.

The build, quality, documentation, base and connector endpoint, Snowflake CLI
and Streamlit requirements include direct input files and the regeneration
command in each generated lock's header.
Use uv 0.13.14 and the public package index, from the repository root.
Keep the build backend version in `pyproject.toml`, the build input and both
build and quality locks aligned. Update the metadata bounds in
`pyproject.toml`, the affected endpoint inputs and their generated locks
together. Resolve base endpoint locks universally for the CLI matrix and
offline connector endpoint locks for Linux CPython 3.12 using the quality
lock as constraints. Keep the release reference and protected connector
pins within the declared metadata bounds. Retain the SHA-256 hashes of the
compatible wheels for each supported target. Re-run the public matrix and
the corresponding protected installation checks in clean environments after
regenerating locks. Qualify deployment changes in the approved environment
before live use.

### Complete dependency proposals

The project maintainer (Baremon s.r.o., GitHub `baremonconsulting`) reviews
the Dependabot queue every week after the scheduled updates and prioritizes
security alerts by severity and affected installation path. Record the
disposition and supporting evidence on each proposal.

1. Review the proposal's original base and compare its dependency changes
   with current `main`. Check the package metadata and the requirements of
   related direct and transitive dependencies. Close a superseded proposal
   with a link to the qualified version or replacement change.
2. Complete inconsistent proposals on a branch from current `main`. Change
   the relevant direct inputs and dependency metadata together, and run the
   regeneration command in each affected lock header. For the Snowflake CLI,
   update `tests/requirements-snowflake-cli.in` and regenerate the whole
   platform-specific lock, including the dependencies and hashes required by
   the new CLI version.
3. Preserve the qualified release and protected reference pins until a new
   combination is deliberately qualified. Record an upstream dependency
   conflict and defer the proposal until compatible versions are available.
   A security alert affecting these pins requires its own qualification
   decision.
4. Require the complete public checks on the replacement or updated PR.
   The reference and deployment lock job verifies hash-locked installations,
   dependency consistency, offline resolution of the declared connector
   extra, the release package and connector import, and the deployment CLI's
   version and local command help. It uses separate fresh
   environments for these installations. The aggregate `Python checks`
   requires this job as well as both endpoint matrices.
5. Link a superseding PR when closing an outdated proposal. Record the
   actual offline qualification and complete the appropriate approved live
   qualification before deploying a new runtime.

The December 2026 proposals illustrated three maintenance cases. A YAML
lock-only update failed the fresh artifact installation because the wheel's
former exact YAML requirement differed from the installed version.
The qualified metadata range and endpoint checks now cover this version.
The proposed protobuf 7 update conflicts with the protected connector's
protobuf requirement (`>=6.32.1,<7`). The Snowflake CLI 3.36.0 update
requires a complete lock with setuptools 84.2.1 and the CLI's dependency
closure. The reference and deployment lock checks exercise these
installation paths in public CI.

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

The required public CLI matrix enforces the following quality policy:

| Check | Required scope |
| --- | --- |
| Ruff `E4`, `E7`, `E9`, `F`, `I`, `B`, `UP`, `SIM`, `RUF` | All tracked Python source, examples, scripts and tests |
| Ruff `D2`, `D3`, `D4` | Existing docstrings, with the PEP 257 convention |
| Ruff `ANN`, `S` | Installed package source |
| mypy strict | Installed package source |
| Ruff McCabe complexity (`C90`) | Installed package source, threshold 10 with explicit ceilings for existing functions |

The advisory lint step reports missing docstrings (`D1`) across the
repository and annotation and security findings (`ANN`, `S`) in examples,
scripts and tests. The step reports statistics with a successful exit for
lint findings. These files include synthetic fixture data and test harnesses
whose diagnostics need separate review. The package enforces annotation and
security rules, with local exemptions for three invariant assertions and the
custom YAML loader, which derives from `SafeLoader` and checks duplicate keys.
Review changes to the exemptions alongside the affected behavior.

Mypy runs with `strict = true` in the base quality matrix. The optional
Snowflake connector is absent from those jobs, so the existing import override
and typed protocol boundary account for its unavailable type information.
The connector compatibility jobs separately install and import each endpoint. JSON mappings stay explicitly
dynamic at the parsing boundary, before runtime validation constructs typed
summaries. The five previous strict-type findings have been resolved.

The complexity check in `tests/check_complexity.py` runs Ruff with `C90`
and rejects new functions above 10 and increases above the recorded legacy
ceilings. It applies the ceilings to the listed module-level functions and
ignores inline lint suppressions for this check. Those nine ceilings preserve the existing versioned report
validation, typed-value conversion, profile assembly, run orchestration and
suite-loading paths while their current behavior remains in use. Remove a
ceiling when a function meets the threshold. In the expectation parser,
Radon 6.0.1 measures `load_expectation` at 8, down from 23. Its two extracted
validation functions measure 8 and 9. Ruff uses its own McCabe metric.

The import and syntax updates retain the existing `zip` behavior through
explicit `strict=False` where the default truncation was previously implicit.
Formatting, lint, strict types, complexity and branch coverage are mandatory
in the existing `Python checks` status, on the full Python 3.12 and 3.13 matrix.
