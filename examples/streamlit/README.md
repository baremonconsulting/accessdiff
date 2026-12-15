# Offline Streamlit demo

Review a proposed Snowflake policy change against a reference attempt. The demo
reads bundled synthetic Baremon Access Regression V1 and V2 reports and runs on a local Streamlit
server. Installing dependencies requires package access. Running the demo after
installation requires no Snowflake account, credentials, or network service.

From the repository root, using Python 3.11 or 3.12:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r examples/streamlit/requirements.txt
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
on both tested Python versions.

See [the CLI comparison guide](../../docs/snowflake-testing.md#compare-two-reports)
and [the release roadmap](../../docs/roadmap.md).

## Stored runs in Snowflake

For a Snowflake warehouse runtime, put a copy of
`examples/streamlit/snowflake_app.py` in the application source root as
`snowflake_app.py`. Keep `app.py`, `stored_runs.py`, and `style.css` under
`examples/streamlit/` and copy `src/baremon_access_regression` into the root as the importable
`baremon_access_regression/` source package. The entry point gets the active Snowpark session.
The default resolves `RESULTS_V2` in the application's database and schema. The
app owner's read access is to the approved secure view. [Entry point layout](https://docs.snowflake.com/en/sql-reference/sql/create-streamlit) · [Warehouse runtime](https://docs.snowflake.com/en/developer-guide/streamlit/migrations-and-upgrades/runtime-migration#code-changes) · [Owner's rights](https://docs.snowflake.com/en/developer-guide/streamlit/object-management/owners-rights)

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
