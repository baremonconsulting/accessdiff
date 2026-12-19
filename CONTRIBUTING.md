# Contributing to Baremon Access Regression

Use [GitHub Issues](https://github.com/baremonconsulting/baremon-access-regression/issues) to report bugs or discuss an idea.
For security reports, use the [private reporting instructions](SECURITY.md).

## Develop locally

Public CI checks CPython 3.12 and 3.13 on Ubuntu 24.04 x64 and macOS 15 arm64
with bundled synthetic fixtures. Use one of those platforms with a POSIX shell.
From the repository root, create a virtual environment using either version.
Run the checks for each dependency endpoint in a separate environment.
See the [supported environments](README.md#supported-environments) for the
release and development boundaries.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
dependency_bound=min
reference_lock="tests/requirements-reference-$dependency_bound.txt"
python -m pip install --only-binary=:all: --require-hashes \
  -r "$reference_lock" -r tests/requirements-quality.txt
python -m pip install --no-index --no-build-isolation --check-build-dependencies --no-deps .
python -m pip check
python tests/check_dependency_bounds.py "$dependency_bound"
python -m ruff format --check
python -m ruff check
python -m mypy
python tests/check_complexity.py
python -m ruff check --select D1,ANN,S --config 'lint.per-file-ignores={}' --statistics --exit-zero
python -m coverage run -m unittest discover -s tests -v
python -m coverage report
baremon-access-regression check-profiles examples/profiles.toml
dist_dir="$(mktemp -d)"
python -m build --no-isolation --outdir "$dist_dir"
python tests/check_public_artifacts.py "$dist_dir" --reference-lock "$reference_lock"
```

Repeat in a fresh environment with `dependency_bound=max`. The offline
connector compatibility jobs use Linux x64 with CPython 3.12, the matching
`tests/requirements-connector-{min,max}.txt` lock and the
`tests/check_dependency_bounds.py` check with `--connector`.

The minimum coverage gate is 85.80%, including branches. The accepted
[public CI matrix](https://github.com/baremonconsulting/baremon-access-regression/actions/runs/50464639254)
recorded 91.75% branch-inclusive coverage on its base-package jobs at revision
`5ebf73e279ed6ba25f4d0d5711e82c3040d1bb83`. The
distribution check verifies metadata and bundled documentation assets, installs
the wheel and source archive in separate fresh environments, exercises the CLI
with synthetic sessions, and validates V1 and V2 synthetic reports.
Follow the [CI dependency maintenance guide](docs/ci-supply-chain.md) when
updating lock files or Actions.

## Check documentation

From a full Git checkout with the release tags available, run the link checker
in a separate CPython 3.12 environment:

```bash
python3.12 -m venv .venv-docs
.venv-docs/bin/python -m pip install --only-binary=:all: --require-hashes -r tests/requirements-docs.txt
.venv-docs/bin/python -m unittest discover -s tests/docs -v
.venv-docs/bin/python tests/docs/check_links.py --external
```

The public CI gate checks tracked Markdown paths, anchors and documented Git
refs. The external check probes the project's public GitHub links and known
vendor documentation origins. Missing targets fail the check. Temporary
network failures and links requiring sign-in are reported separately. See the
[dependency maintenance guide](docs/ci-supply-chain.md#documentation-link-checks).

For changes to the report comparison or demo, follow the
[offline Streamlit instructions](examples/streamlit/README.md), which use a
source checkout on CPython 3.11, 3.12 or 3.13. Live
Snowflake validation is run on approved revisions by maintainers. Use
synthetic inputs in public tests and examples.

## Send a pull request

Create a branch or use a fork and open a pull request against `main`.
The protected `validation/snowflake-naming` branch preserves the historical
naming-migration validation revision for reproducibility.
Describe the behavior change and verification. Include a focused regression
test when a change affects testable behavior. Update the documentation
and [Unreleased changelog](CHANGELOG.md) for user-facing changes.

Check that your patch includes synthetic examples or sanitized diagnostics
only. Keep credentials, account identifiers, query IDs and live data in
your restricted workspace. Contributions are licensed under the
[Apache License 2.0](LICENSE).
