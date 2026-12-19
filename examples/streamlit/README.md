# Offline Streamlit demo

Review a proposed Snowflake policy change against a reference attempt. The demo
reads bundled synthetic Baremon Access Regression V1 and V2 reports and runs on a local Streamlit
server. Installing dependencies requires package access. Running the demo after
installation requires no Snowflake account, credentials, or network service.

This guide follows the development checkout on `main`. For the released tag,
see the [v0.1.0 demo guide](https://github.com/baremonconsulting/baremon-access-regression/blob/v0.1.0/examples/streamlit/README.md).
The development offline demo is tested on CPython 3.11, 3.12 and 3.13 on Linux
x64 and macOS arm64. See the [supported environments](../../README.md#supported-environments).

From the repository root, using one of these Python versions and a POSIX shell:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --only-binary=:all: --require-hashes -r examples/streamlit/requirements.txt
PYTHONPATH=src python -m streamlit run examples/streamlit/app.py \
  --server.address=127.0.0.1
```

Open the local URL printed by Streamlit. The default V2 comparison shows two Team A
regressions and one passing Team B control. Use **Only regressions** to narrow
the table, then choose a test in **Test detail** to see its diagnostic and
verified session flags.

Choose **Masking regression (V2)** to see the agent-only regression. **Missing
profiles**, **Query error**, and **Different data revision** show other outcomes.
A policy revision can change when data, expectations, and verified profile
context remain comparable. V2 shows the recorded UTC attempt start. Choose a V1
report to see the historical **Unknown (V1)** time. The viewer uses sanitized
summaries of test results.

The standard-library API in `baremon_access_regression.compare` also powers `baremon-access-regression diff`.
The normal Baremon Access Regression package retains its
Python 3.12 requirement. The demo imports the comparison module from source
on all three tested Python versions.

See [the CLI comparison guide](../../docs/snowflake-testing.md#compare-two-reports)
and [the release roadmap](../../docs/roadmap.md).

## Stored runs in Snowflake

The v0.1.0 live viewer qualification used Snowflake CLI 3.34.0. For a new
development candidate, use the
[reviewed deployment lock](../../docs/ci-supply-chain.md#installation-paths)
and qualify the viewer in the approved live environment. The current CLI
3.36.0 lock has offline installation evidence. The
[project definition](../../snowflake.yml) explicitly selects `SYSTEM$WAREHOUSE_RUNTIME` and places the entry point and
the [native dependency manifest](environment.yml) at the bundle root. The
manifest pins Streamlit 1.52.2 from the Snowflake Anaconda channel and uses
Snowflake's default Python 3.11 for new apps. This is the separately qualified
warehouse deployment target. The viewer uses the active Snowpark session, while
public CI exercises its local offline harness. [Entry point layout](https://docs.snowflake.com/en/sql-reference/sql/create-streamlit) · [Warehouse dependencies](https://docs.snowflake.com/en/developer-guide/streamlit/app-development/dependency-management#managing-dependencies-for-warehouse-runtimes)

Prepare a connection named `app_owner` that selects the application database,
schema, and a dedicated owner role. Make the approved secure `RESULTS_V2` view
available in that schema. Grant the owner `SELECT` on that view, `USAGE` on
the application database, schema, and query warehouse, and `CREATE STREAMLIT`
in the schema. Snowflake CLI deploys to the app's managed live-version stage.
The viewer reads `RESULTS_V2` through the app owner's active Snowpark session.
[Privileges](https://docs.snowflake.com/en/developer-guide/streamlit/object-management/privileges) · [Owner's rights](https://docs.snowflake.com/en/developer-guide/streamlit/object-management/owners-rights)

Run from the repository root with the approved query warehouse name.

```bash
snow --version
snow streamlit deploy regression_viewer --connection app_owner --secondary-roles NONE \
  --env query_warehouse=BAREMON_ACCESS_VIEWER_WH
```

Record the app URL and CLI version. Run `DESCRIBE STREAMLIT BAREMON_ACCESS_VIEWER`
in the application schema and verify `runtime_name` is `SYSTEM$WAREHOUSE_RUNTIME`
and that the live version has a stage URI.
Grant a separate viewer role `USAGE` on the app, database, and schema. Verify
the app in Snowsight as an ordinary viewer, and confirm the owner role reads
the approved secure view. [Runtime readback](https://docs.snowflake.com/en/sql-reference/sql/desc-streamlit) · [Viewer privileges](https://docs.snowflake.com/en/developer-guide/streamlit/object-management/privileges#privileges-required-to-view-a-streamlit-app)

The catalog lists attempt identity, status, version, and start time. It sorts
newest known starts first and labels unknown start times. **Refresh runs** reads
the catalog again and preserves the selected attempts when they are still
available. A distinct read selects the detail rows for just those two attempts
using bound run IDs and attempt numbers. [Snowpark SQL parameters](https://docs.snowflake.com/en/developer-guide/snowpark/reference/python/latest/snowpark/api/snowflake.snowpark.Session.sql) · [Secure results view](../results/README.md#version-2)

Open the detail of a regression to see its test, profile, policy, diagnostic,
and verified test-session context. A planned test with `NOT_RUN` stays visible.
An empty catalog, a report execution error, and an unavailable view have
separate displays. Refresh the catalog to recover from a failed read.

From a checkout with Streamlit installed, run the viewer tests with the
local SQL harness. They exercise the stored-run entry point with the same
result-view definition and versioned importer used by the synthetic lab.

```bash
PYTHONPATH=src:tests STREAMLIT_BROWSER_GATHER_USAGE_STATS=false \
  python -m unittest discover -s tests/streamlit -v
```

The same tests can run with Streamlit 1.52.2 on Python 3.11 for warehouse API
compatibility. [Warehouse dependency versions](https://docs.snowflake.com/en/developer-guide/streamlit/app-development/dependency-management#supported-versions-of-the-streamlit-library-in-warehouse-runtimes)
