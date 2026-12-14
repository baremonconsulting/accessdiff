# ACD-4 Snowflake reference fixture

The fixture uses four synthetic tickets, three separate Snowflake users and one
primary reader role. The row access policy maps the connected user to a team.
The contact masking policy uses the agent flag in that same SQL session.

| Profile | Identity | Tickets and count | Contacts |
| --- | --- | --- | --- |
| `a_service` | `SERVICE` | `A-001`, `A-002` (2) | `synthetic-a-one`, `synthetic-a-two` |
| `a_agent` | `SERVICE_AGENT` | `A-001`, `A-002` (2) | `***MASKED***` on both |
| `b_service` | `SERVICE` | `B-001`, `B-002` (2) | `synthetic-b-one`, `synthetic-b-two` |

[expectations-v1.yaml](expectations-v1.yaml) is the independent baseline input.
Each test names its profile and a versioned query and specifies the exact count,
IDs and contact values. [data-v1.sql](sql/data-v1.sql) seeds the source data.
The [v2 suite](expectations-v2.yaml) expresses the same baseline with named
columns and typed keys. The [controlled-regression metadata](controlled-regression-v1.yaml)
describes the separate fixture change. The [baseline](sql/policies/team-visibility-v1.sql)
and [regression](sql/policies/omit-a-002-v1.sql) SQL apply the corresponding policies.

## Lab preparation

Use a disposable Snowflake Enterprise lab. An administrator selects
`ACCOUNTADMIN` and runs [00-provision.sql](sql/00-provision.sql) and
[05-identities.sql](sql/05-identities.sql), selecting `ACCOUNTADMIN` again
for the identity step. The reserved names are dedicated to this fixture.
The one-time provisioning statements fail on name collisions. Use a single
operator session for fixture mutations.

For the upstream GitHub Actions workflow, bind each identity to its own
workload identity and configure its matching GitHub environment. Restrict each
environment to trusted `main` deployments. For a local run with separately
configured key-pair connections, use the
[AccessDiff CLI guide](../../docs/snowflake-testing.md).
Store exactly one matching TOML connection profile per environment in
`ACCESSDIFF_PROFILE_TOML`. The shape follows
[the example profiles](../profiles.toml). Use the lab's canonical account
identifier and the warehouse, database, schema and role declared in the scripts.

| Profile | GitHub environment | Snowflake user |
| --- | --- | --- |
| `a_service` | `acd4-a-service` | `ACCESSDIFF_ACD4_A_SERVICE` |
| `a_agent` | `acd4-a-agent` | `ACCESSDIFF_ACD4_A_AGENT` |
| `b_service` | `acd4-b-service` | `ACCESSDIFF_ACD4_B_SERVICE` |

Select the fixture owner context for subsequent SQL scripts.

```sql
USE ROLE ACCESSDIFF_ACD4_OWNER;
USE WAREHOUSE ACCESSDIFF_ACD4_WH;
USE DATABASE ACCESSDIFF_ACD4;
USE SCHEMA ACCESSDIFF_ACD4.REFERENCE;
```

With a second reviewer, independently confirm the baseline IDs, counts and
contact values before running the live comparison. Apply
[10-prepare.sql](sql/10-prepare.sql), [data-v1.sql](sql/data-v1.sql),
[team-visibility-v1.sql](sql/policies/team-visibility-v1.sql) and
[20-enable-readers.sql](sql/20-enable-readers.sql) in that order. Both policies
are attached before the three profiles gain access to the ticket table.

## Live verification

In the upstream repository, dispatch **ACD-4 Snowflake reference fixture**
from `main` using the full approved commit SHA and the prepared phase. The workflow checks the account,
identity, primary role, disabled secondary roles and agent flag before querying
the tickets on the same connection. Use the same commit, data and expectations
for all three phases.

1. With `team-visibility-v1` installed, dispatch `baseline`. All three profiles
   must report `PASS`. For manual review, independently form the ordered
   list of `[ticket_id, contact_value]` pairs from the reference table. Encode
   it as compact JSON with no trailing newline and compare its SHA-256 to
   the digest of the actual rows in the corresponding reader job. For example,
   the ordinary A input is
   `[["A-001","synthetic-a-one"],["A-002","synthetic-a-two"]]`.
   Record the separate reviewer and verified run in internal evidence.
2. Apply [omit-a-002-v1.sql](sql/policies/omit-a-002-v1.sql) as the fixture owner.
   Dispatch `regression`. Both A profiles must report the expected `FAIL` with
   only `A-002` missing, and B must report `PASS`. The CI job succeeds when
   it proves this exact controlled deviation.
3. Reapply [team-visibility-v1.sql](sql/policies/team-visibility-v1.sql).
   Dispatch `restored`. All three profiles must report `PASS` again.

Collect the three workflow attempts, versions, revision and hash output and
the corresponding policy readbacks and Snowflake query IDs in internal
evidence. The tag is `ACD4:<github-run-id>:<attempt>:<phase>:<profile>`.
The workflow prints the validation status, versions and hashes. Each
matched phase also records the row count and SHA-256 of the observed result.
The reader
profile holds table access only for the policy-protected fixture.

Set `verify_cli` when dispatching a phase to also exercise the installed
`accessdiff test` command with the same reference suite and profiles. Its
expected exit status is `0` for every baseline and restored profile and
`1` for the two A profiles during the controlled regression. The B profile
still exits `0`. The CLI sessions use the tag
`ACD5:<github-run-id>:<attempt>:<phase>:<profile>`.

Run [90-cleanup.sql](sql/90-cleanup.sql) as the fixture owner after collecting
evidence. It checks the reserved schema and table markers and drops the four
named fixture objects. The marked schema, roles, warehouse and identities are
available for a fresh fixture cycle. Repeating the setup from
[10-prepare.sql](sql/10-prepare.sql) uses the same synthetic inputs.

## Local verification

From the repository root, install the package and the pinned fixture-test
dependency as described in [the contribution guide](../../CONTRIBUTING.md#develop-locally), then run

```sh
python -m unittest discover -s tests -p test_reference_fixture.py -v
```

These checks evaluate the versioned data, row filter and masking expressions
using SQLite with explicit fixture contexts. The live workflow supplies the
Snowflake-specific evidence.
