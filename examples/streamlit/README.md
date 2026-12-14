# Offline Streamlit demo

Review a proposed Snowflake policy change against a reference attempt. The demo
reads bundled synthetic AccessDiff V1 and V2 reports and runs on a local Streamlit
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

The standard-library API in `accessdiff.compare` also powers `accessdiff diff`.
The normal AccessDiff package retains its
Python 3.12 requirement. The demo imports the comparison module from source
on both tested Python versions.

See [the CLI comparison guide](../../docs/snowflake-testing.md#compare-two-reports)
and [the release roadmap](../../docs/roadmap.md).
