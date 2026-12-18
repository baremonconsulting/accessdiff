# Contributing to Baremon Access Regression

Use [GitHub Issues](https://github.com/baremonconsulting/baremon-access-regression/issues) to report bugs or discuss an idea.
For security reports, use the [private reporting instructions](SECURITY.md).

## Develop locally

Public CI checks CPython 3.12 and 3.13 on Ubuntu 24.04 x64 and macOS 15 arm64
with bundled synthetic fixtures. Use one of those platforms with a POSIX shell.
From the repository root, create a virtual environment using either version.
See the [supported environments](README.md#supported-environments) for the
release and development boundaries.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --only-binary=:all: --require-hashes \
  -r tests/requirements-reference.txt -r tests/requirements-quality.txt
python -m pip install --no-index --no-build-isolation --check-build-dependencies --no-deps .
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
python tests/check_public_artifacts.py "$dist_dir"
```

The coverage gate includes branches and starts at 85.80%, based on 85.81%
measured on both Python versions. The distribution check installs the wheel
and source archive in separate fresh environments, exercises the CLI with
synthetic sessions, and verifies the bundled reports against the V1 schema.
Follow the [CI dependency maintenance guide](docs/ci-supply-chain.md) when
updating lock files or Actions.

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
