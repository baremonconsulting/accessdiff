# Synthetic run report examples

The V1 JSON files and their counterparts in [`v2`](v2/) exercise the same outcomes. They include a pass, a measured regression, a query error, an incomplete profile selection, and a regression with a different data revision. The offline Streamlit demo and `baremon-access-regression diff` compare both versions. The additional [masking example](v2/mask-loss.json) shows a regression limited to the agent profile.

[`contract.py`](contract.py) derives rejected inputs from the published examples. The cases cover repeated test identities, missing planned profiles, unsupported versions, undeclared source fields and query IDs in sanitized reports. They also cover invalid attempt numbers, incompatible profile selection, and V2 timing and runtime invariants.

JSON Schema checks the structure. A report can satisfy its schema and still fail a domain check, such as a repeated `(profile, test_id)` or a declared profile without a planned test. Use `NOT_RUN` to retain planned tests when a profile has no terminal results. The schema also describes internal reports, which the shared comparison reader and the result store reject.

Public CI checks both schemas and runs the shared cases through the report readers and the Python handlers embedded in the Snowflake import procedures. The local store harness checks that rejected inputs create neither receipts nor result rows. The [protected lab](../lab/README.md) runs the same cases against the deployed procedures and safe views in Snowflake.
