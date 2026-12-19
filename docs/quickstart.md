# Quickstart: test your first expectation

Start with a local comparison of synthetic reports. Then validate an example
suite and, when an authorized Snowflake test environment is available, check
one synthetic table using an existing restricted test identity. Installation
needs access to GitHub and the package index; the report comparisons and
configuration validation run locally and need no Snowflake account.

## Install and try the offline demo

Use a POSIX shell and CPython 3.12 with `venv` and pip. See the
[supported environments](../README.md#supported-environments) for other
qualified Python versions and platforms.

For the development version `0.2.0.dev0`, install a reviewed development wheel
in a virtual environment, or follow the
[development installation](../README.md#development-checkout-unreleased).
The installed package includes the starter files, so they can be created in a
local directory without a repository checkout. Run these commands from a
working directory with the `.venv` used for the installation:

```bash
example_dir=starter
.venv/bin/baremon-access-regression init "$example_dir"
```

Choose a new directory name. `init` exports the synthetic suite, relative SQL
files, placeholder profiles and connections, and V1 and V2 synthetic report
examples. An existing destination is left intact.

The current published release is
[v0.1.0](https://github.com/baremonconsulting/baremon-access-regression/releases/tag/v0.1.0).
For the published v0.1.0, follow the
[five-command released installation and demo](../README.md#install-the-released-version)
to install its checksummed wheel and compare two matching tagged report examples.
The deliberate masking regression exits 1. That immutable release predates
`init`; continue from its tagged checkout and set `example_dir=examples`.
Use the files matching the installed CLI throughout the rest of the guide.

```bash
.venv/bin/baremon-access-regression --version
.venv/bin/baremon-access-regression diff "$example_dir/reports/v2/pass.json" "$example_dir/reports/v2/pass.json"
.venv/bin/baremon-access-regression diff "$example_dir/reports/v2/pass.json" "$example_dir/reports/v2/mask-loss.json"
```

The first comparison exits 0: all three tests still meet their expectations.
The second exits 1: the synthetic masking example contains one regression in
the agent-active profile and two unchanged passes. A query error is a different
outcome and exits 2. Use the [released offline viewer](../README.md#inspect-the-results)
or the [development viewer guide](../examples/streamlit/README.md) for your
chosen checkout.

## Validate a suite and its connection template offline

The [items suite](../examples/quickstart/items.yaml) defines two synthetic
rows with stable keys, including one NULL value. Its
[query](../examples/quickstart/items.sql) refers to a small example table.
Validate the suite and placeholder profile locally:

```bash
.venv/bin/baremon-access-regression validate "$example_dir/quickstart/items.yaml" \
  --profiles "$example_dir/profiles.toml"
```

A successful validation reports one test and one selected profile. It checks
configuration and input files without opening a Snowflake connection.

The current repository also contains a placeholder
[connections.toml](../examples/connections.toml) for the `service` alias.
The development starter directory contains both matching templates. Validate
them together:

```bash
.venv/bin/baremon-access-regression validate "$example_dir/quickstart/items.yaml" \
  --profiles "$example_dir/profiles.toml" --connections "$example_dir/connections.toml"
```

The published v0.1.0 source predates the connection template. If using that
checkout, copy the template from the link above into a new private directory
outside the checkout. Use that file path for `--connections` in place of
`$example_dir/connections.toml`. The alias and example context values match the
released profile. Successful validation of the placeholders establishes local
configuration consistency; it does not establish authentication or access.

## Run your first authorized test

This optional step requires your own approved isolated test schema, a warehouse
within its approved compute budget, and a pre-provisioned named key-pair
connection for a dedicated ordinary reader. Ask the schema owner to prepare
and confirm the synthetic fixture before using it. The
[example setup](../examples/quickstart/setup.sql) is intended for a dedicated
synthetic schema; its two expected records are declared in the items suite.
The table must contain the intended synthetic controls before testing.

For the single-table read-only example, the selected primary reader role,
including its inherited privileges, needs the following permissions on the
specified resources. The runner disables secondary roles before checking the
session and executing the query.

- `USAGE` on the chosen warehouse, database and schema.
- `SELECT` on the one synthetic table.

Keep provisioning and cleanup with the authorized owner. Use a reader without
administrative or object-management rights. See the
[Snowflake read-only role guidance](https://docs.snowflake.com/en/user-guide/security-access-control-configure#creating-custom-read-only-roles).
The test verifies the declared context and uses the same checked SQL session
for the selected query.

### Configure the existing local connection

Use CPython 3.12 for this route. Install the optional connector for the same
package revision. For v0.1.0, use the release wheel with its `snowflake` extra:

```bash
.venv/bin/python -m pip install \
  'baremon-access-regression[snowflake] @ https://github.com/baremonconsulting/baremon-access-regression/releases/download/v0.1.0/baremon_access_regression-0.1.0-py3-none-any.whl#sha256=9c949016728d06d0f004883aeacfd023428c71fc430f4204081f009f44bd97eb'
```

For a development checkout, use `.venv/bin/python -m pip install '.[snowflake]'`
from its repository root. For a development wheel, install its `snowflake`
extra from the same reviewed wheel. See the
[dependency policy](ci-supply-chain.md#dependency-range-policy).

Copy the exported [profile template](../examples/profiles.toml) and
[connection template](../examples/connections.toml) into a new, restricted
local directory outside the example directory and any repository checkout.
For the released checkout, use the matching profile and the separately copied
connection template. Use the canonical uppercase
`ORGANIZATION-ACCOUNT` identifier and the exact expected user, role, warehouse,
database and schema for your already provisioned reader in both files. Use
an identity whose declared `user` value works for login and matches the
user identifier returned by `CURRENT_USER()` in the session. The
`[profiles.service]` and `[service]` sections correspond to the suite's
`service` alias. The profile's `user_type = "SERVICE"` declares an expected
`IS_AGENT_ACTIVATED` value of false for the ordinary direct SQL session. See
[profiles and session context](snowflake-testing.md#profiles-and-session-context).

The connection template contains a placeholder path for the existing private
key. Keep the real key, passphrase, connection settings and generated reports
in restricted local storage. Follow the
[Python connector connection documentation](https://docs.snowflake.com/en/developer-guide/python-connector/python-connector-connect)
for your installed connector's key-pair configuration. No credentials are
needed to validate the public templates.

### Check the synthetic expectation

Use the reviewed example suite and query on the authorized fixture. For your
own synthetic table, copy the YAML suite and its referenced SQL file together
and keep the relative query path valid. Review the table name and projected
columns in the SQL, and declare the stable keys, column types and exact
expected values in the suite for the new fixture. Update the declared revisions
when the fixture or expectations change. Keep protected and personal values out
of the suite. The [expectation guide](snowflake-testing.md#write-expectations) explains
the contract.

After preparing the two private files, set `private_dir` to the actual
restricted directory. The following example assumes the provided `service`
suite and synthetic items table. The first command checks the local inputs;
the second requires the approved Snowflake connection and query scope.

```bash
private_dir="$HOME/.config/baremon-access-regression"
.venv/bin/baremon-access-regression validate "$example_dir/quickstart/items.yaml" \
  --profiles "$private_dir/profiles.toml" --connections "$private_dir/connections.toml"
.venv/bin/baremon-access-regression test "$example_dir/quickstart/items.yaml" \
  --profiles "$private_dir/profiles.toml" --connections "$private_dir/connections.toml" \
  --report-version 2 --report "$private_dir/items-first.json"
```

Use the actual paths to your own synthetic suite and configuration. Choose a
new report filename for every invocation in an existing writable directory
that meets the [report filesystem requirements](run-report-v1.md#report-output-filesystem).
Interpret a `PASS` as the selected expectation met in the verified session,
`FAIL` as a measured mismatch and `ERROR` as an operational or context error.
Missing terminal outcomes or a run-level error make a suite `INCOMPLETE`.
The [scope and limitations](snowflake-testing.md#scope-and-limitations) explain
session verification, exact expectations, sanitized reports and the limits of
this evidence. Have the schema owner handle the synthetic fixture's cleanup.

For troubleshooting with the development CLI, see the
[private local mismatch details](snowflake-testing.md#inspect-a-mismatch-locally).

## Next steps

- [Write expectations and compare reports](snowflake-testing.md).
- [Inspect the synthetic reports locally](../examples/streamlit/README.md).
- Maintainers can follow the separate [release qualification](release-qualification.md)
  for independent offline and live evidence, lab review and cleanup.
