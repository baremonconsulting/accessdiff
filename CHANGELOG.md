# Changelog

## Unreleased

- Add version 2 suites with exact named rows, typed keys, SQL NULL and access
  denial expectations. Verify ambiguous access errors with a separately
  configured reader. Both suite versions produce V1 run reports.

- Validate suites and profiles offline with `accessdiff validate`. Use
  `--version` with either `accessdiff` or `python -m accessdiff`.
- Use typed Python functions for profiles, verified sessions and result
  comparison. Install the `snowflake` extra for the Snowflake connector.
  The single-ticket Snowflake pilot is in [the examples](examples/pilot.py).
- Validate Snowflake service and service-agent sessions and compare visible rows
  and masked values with versioned expectations.
- Write and compare V1 run reports, inspect synthetic examples in the offline
  Streamlit demo, and verify sanitized results in the Snowflake result store.
- Exercise row visibility and masking regressions in the automated synthetic
  lab, with restoration and scoped cleanup.
