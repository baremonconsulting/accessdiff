# Snowflake reference fixture

The fixture uses four synthetic tickets, three separate Snowflake users and one
primary reader role. The row access policy maps the connected user to a team.
The contact masking policy uses the agent flag in that same SQL session.

| Profile | Provisioned user type | Tickets and count | Contacts |
| --- | --- | --- | --- |
| `a_service` | `SERVICE` | `A-001`, `A-002` (2) | `synthetic-a-one`, `synthetic-a-two` |
| `a_agent` | `SERVICE_AGENT` | `A-001`, `A-002` (2) | `***MASKED***` on both |
| `b_service` | `SERVICE` | `B-001`, `B-002` (2) | `synthetic-b-one`, `synthetic-b-two` |

The table describes how the fixture identities are provisioned. The runner
checks their actual session context and expected agent flag as described in the
[profile guide](../../docs/snowflake-testing.md#profiles-and-session-context).
The exact contacts and masks in the fixture expectations are synthetic.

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

For automated setup, policy changes, readback and cleanup, follow the
[Snowflake access regression lab](../lab/README.md). For this manually
prepared fixture, use the [CLI guide](../../docs/snowflake-testing.md) to
configure local connections, or follow [Snowflake reference checks](../../docs/trusted-snowflake-ci.md)
to run against the fixture from GitHub Actions.

Select the fixture owner context for subsequent SQL scripts.

```sql
USE ROLE BAREMON_ACCESS_REFERENCE_OWNER;
USE WAREHOUSE BAREMON_ACCESS_REFERENCE_WH;
USE DATABASE BAREMON_ACCESS_REFERENCE;
USE SCHEMA BAREMON_ACCESS_REFERENCE.REFERENCE;
```

With a second reviewer, independently confirm the baseline IDs, counts and
contact values before running the live comparison. Apply
[10-prepare.sql](sql/10-prepare.sql), [data-v1.sql](sql/data-v1.sql),
[team-visibility-v1.sql](sql/policies/team-visibility-v1.sql) and
[20-enable-readers.sql](sql/20-enable-readers.sql) in that order. Both policies
are attached before the three profiles gain access to the ticket table.

## Live verification

Start with the baseline row policy and run the [reference suite](expectations-v2.yaml)
with the three approved profiles. Check that all three pass. Apply
[omit-a-002-v1.sql](sql/policies/omit-a-002-v1.sql) as the fixture owner.
The next run must report a failure for the two A profiles and a pass for B.
Reapply [team-visibility-v1.sql](sql/policies/team-visibility-v1.sql) and
verify that all three profiles pass again. Use the same source revision, data
and expectations throughout. Record each run ID, attempt and revision.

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
using SQLite with explicit fixture contexts. Use the live reference checks for Snowflake-specific evidence.
