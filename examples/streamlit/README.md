# Offline Streamlit demo

Review a proposed Snowflake policy change against a reference attempt. The demo
reads bundled synthetic AccessDiff V1 reports and runs on a local Streamlit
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

Open the local URL printed by Streamlit. The default comparison shows two Team A
regressions and one passing Team B control. Use **Only regressions** to narrow
the table, then choose a test in **Test detail** to see its diagnostic and
verified session flags.

Change **Candidate run** to **Missing profiles**, **Query error**, or
**Different data revision** to exercise each explanation. A policy revision
change is allowed when data, expectations, and verified profile context remain
comparable. V1 contains no attempt timestamp, so both sides show **Unknown
(V1)**. The viewer shows report summaries without exposing the underlying
tickets or contact values.

The standard-library API in `accessdiff.compare` takes the same report
summaries that a CLI can use. The normal AccessDiff package retains its
Python 3.12 requirement. The demo imports the comparison module from source
on both tested Python versions.

See [the V1 report contract](../../docs/run-report-v1.md) and
[the release roadmap](../../docs/roadmap.md) for the next Snowflake integration.
