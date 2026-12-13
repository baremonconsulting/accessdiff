# Contributing to AccessDiff

Use [GitHub Issues](https://github.com/baremonconsulting/accessdiff/issues) to report bugs or discuss an idea.
For security reports, use the [private reporting instructions](SECURITY.md).

## Develop locally

Use Python 3.12 with `venv` and `pip` from the repository root.
Tests use the bundled fixtures.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install .
python -m pip install --only-binary=:all: --require-hashes -r tests/requirements-reference.txt
accessdiff check-profiles examples/profiles.toml
python -m unittest discover -s tests -v
```

For changes to the report comparison or demo, follow the
[offline Streamlit instructions](examples/streamlit/README.md). Live
Snowflake validation is run on approved revisions by maintainers. Use
synthetic inputs in public tests and examples.

## Send a pull request

Create a branch or use a fork and open a pull request against `main`.
Describe the behavior change and verification. Include a focused regression
test when a change affects testable behavior. Update the documentation
and [Unreleased changelog](CHANGELOG.md) for user-facing changes.

Check that your patch includes synthetic examples or sanitized diagnostics
only. Keep credentials, account identifiers, query IDs and live data in
your restricted workspace. Contributions are licensed under the
[Apache License 2.0](LICENSE).
