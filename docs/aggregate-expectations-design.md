# Aggregate and range expectations — proposed design

This is a design for future implementation. The current CLI supports suite
schema versions 1 and 2, including exact keyed rows and expected access denial.
The examples in this proposal describe a new suite contract for evaluation
against synthetic data.

## Result contract

An aggregate expectation evaluates the result of a reviewed read-only query.
The query specifies the grouping, population and aggregate expressions. The
runner continues to verify the intended account, user, primary role, warehouse,
database, schema and agent-active flag in the same authenticated session used
for that query.

The first increment supports scalar and grouped numeric aggregates with exact
values or explicit inclusive numeric intervals. For a scalar aggregate, the
result grain is exactly one row. For a grouped aggregate, the expected result
enumerates the complete set of group keys. Group order and column projection
order are immaterial. Unexpected or duplicate group keys, missing groups and
unexpected columns remain failures, even when every observed numeric value is
within its interval.

An aggregate PASS covers the declared metric and group invariants for the
selected query and session. Include exact synthetic row controls when row
identity or masking is part of the access contract. Equal counts and totals
can occur for different sets of visible rows.

## Proposed suite shape

Introduce suite schema version 3 and an expectation kind `aggregate`. Preserve
the existing exact-row and denial contracts in the new reader. An older reader
continues to reject the unsupported suite version. Suite and report schema
versions have separate lifecycles.

The aggregate shape contains exactly `kind`, `columns`, `key` and `rows`.
Declare every projected column and its type. Key columns use exact typed
literals, with one unique key tuple per expected row; an explicitly declared
NULL group is a valid group identity. Prefer stable non-floating keys and
exclude floating-point group keys from this increment. An empty `key` denotes
a scalar result with exactly one expected row. A non-empty `key` denotes a
grouped result, for which an explicitly empty expected row list is valid.

Require at least one non-key metric. Every non-key column is numeric
(`integer`, `decimal` or `float`) and has
exactly one predicate. `exact` accepts an exact integer or decimal value, or
explicit `null`. `between` requires finite typed `min` and `max` endpoints
with `min <= max`. The endpoints are inclusive. Floating-point metrics use
explicit intervals or exact `null`. Integer zero, decimal zero, NULL, an empty
grouped result and confirmed access denial have distinct meanings.

### Synthetic grouped example

Consider an approved synthetic fixture with five rows.

| GROUP_ID | AMOUNT (fixed-point) |
| --- | ---: |
| A | 10.00 |
| A | 9.95 |
| A | NULL |
| B | -1.00 |
| B | 1.25 |

The reviewed query returns one row per group.

```sql
SELECT GROUP_ID,
       COUNT(*) AS ITEM_COUNT,
       COUNT(AMOUNT) AS NON_NULL_COUNT,
       CAST(SUM(AMOUNT) AS NUMBER(12, 2)) AS TOTAL_AMOUNT
FROM SYNTHETIC_ITEMS
GROUP BY GROUP_ID;
```

The following illustrative suite uses an exact visible-row and non-NULL count,
an explicit business interval for group A's total and an exact total for B.
The interval is a declared synthetic measurement constraint. The row-level
access controls retain their own exact expectations.

```yaml
schema_version: 3
revisions:
  data: synthetic-aggregate-v1
  expectations: aggregate-design-v1
  baseline_policy: synthetic-reader-v1
tests:
  - id: grouped_metrics
    profile: service
    query: grouped_metrics.sql
    expect:
      kind: aggregate
      columns:
        GROUP_ID: string
        ITEM_COUNT: integer
        NON_NULL_COUNT: integer
        TOTAL_AMOUNT: decimal
      key: [GROUP_ID]
      rows:
        - GROUP_ID: A
          ITEM_COUNT: {exact: 3}
          NON_NULL_COUNT: {exact: 2}
          TOTAL_AMOUNT: {between: {min: "19.90", max: "20.00"}}
        - GROUP_ID: B
          ITEM_COUNT: {exact: 2}
          NON_NULL_COUNT: {exact: 2}
          TOTAL_AMOUNT: {exact: "0.25"}
```

A yields `(3, 2, 19.95)` and B yields `(2, 2, 0.25)`. Both satisfy the
proposed expectation. A total of `20.01`, a missing group, or an unexpected
third group fails even if the remaining values satisfy their predicates.

For a scalar `COUNT(*)` and `SUM` over an empty authorized input, declare one
expected row with `key: []`, count `exact: 0`, and sum `exact: null`. A grouped
query with no existing groups may instead declare `rows: []` with its non-empty
key. Refer to the documented [COUNT](https://docs.snowflake.com/en/sql-reference/functions/count)
and [aggregate NULL semantics](https://docs.snowflake.com/en/sql-reference/functions-aggregation)
when writing the query and its expected result grain.

## Precision and comparison rules

| Result type | Accepted predicates and precision |
| --- | --- |
| `integer` | Exact integer or closed integer interval. Reject Boolean and fractional values. |
| `decimal` | Exact finite decimal or closed decimal interval, using `Decimal` as in the existing typed-row contract. Write fractional expectation literals as quoted decimal strings. Integer literals can be promoted exactly. Compare numeric values without implicit rounding or conversion through binary float. |
| `float` | Explicit closed interval with finite binary64 endpoints. Use typed floating-point literals such as `0.99` and `1.01`. Compare the returned finite binary64 value directly to the decoded endpoints, with no automatic epsilon. |
| SQL NULL | Accepted only by an explicit `exact: null` predicate. NULL endpoints are invalid. |

Use the reviewed SQL projection to establish the desired fixed-point precision
and scale. Decimal equality compares numeric value; the first increment does
not assert the textual scale of a value. Include large fixed-point values,
negative values and narrow decimal intervals in the verification plan. Floats
have finite binary precision and aggregation can accumulate rounding error.
Choose a domain-justified explicit interval before testing the candidate.
See [Snowflake numeric types](https://docs.snowflake.com/en/sql-reference/data-types-numeric).

Malformed predicate syntax, endpoints that do not decode to the declared metric
type, non-finite endpoints, inverted intervals, duplicate expected keys after
typed decoding, and unsupported column types are
configuration errors detected locally before connecting. A successfully
returned value with the wrong type, an unexpected NULL, a non-finite value or
a value outside its declared interval is a measured value mismatch. Invalid
result metadata or row shape and provider execution failures retain their
operational error semantics. No extra query or privilege is needed to evaluate
the numeric predicates.

## Execution and report compatibility

Reuse the current projected-column and typed-key matching. Verify column names
first and fetch at most the expected row count plus one. For a scalar result,
that bound is two rows. A grouped result with zero expected rows uses a bound
of one. The overflow sentinel detects additional rows without applying a SQL
limit to the query. Evaluate predicates only on correctly identified rows.

Reuse the existing sanitized column, count, key and value mismatch categories
and run outcomes. Keep raw observed metric values outside V1 and V2 reports.
An unexpected successful query cannot satisfy a denial expectation; an
operational error cannot satisfy a numeric interval. Changing the data,
expected keys, predicate, precision or range requires a new declared data or
expectation revision as appropriate. Report assembly, storage and comparison
must continue to enforce their existing version and revision contracts.

## Boundary verification plan

Future implementation should be accepted first with offline typed results
from a fake cursor and deterministic synthetic expectations. Cover the parser,
evaluator, CLI and sanitized reports together.

| Synthetic case | Expected outcome |
| --- | --- |
| A total `19.90`, `19.95` or `20.00` with matching keys and counts | PASS |
| A total `19.89` or `20.01` | FAIL, value mismatch |
| Count 2 when 3 is expected, even with an accepted total | FAIL, value mismatch |
| Decimal `0.10 + 0.20` against exact `0.30` and a 38-digit fixed-point value | PASS when equal as finite Decimal values |
| Finite float equal to either endpoint, or its next representable neighbor inside the interval | PASS |
| Float one representable step outside either endpoint | FAIL, value mismatch |
| Boolean for integer, binary float for decimal, NaN, infinity, unexpected NULL | FAIL, value mismatch |
| Scalar empty-input row with count 0 and sum NULL explicitly expected | PASS |
| Explicit NULL group key with all metric inputs NULL, matching row count, non-NULL count 0 and total NULL | PASS |
| Missing scalar row, extra group, duplicate group key, missing group or wrong named column | FAIL under the existing structural mismatch category |
| Explicit empty grouped result, with a matching empty actual result | PASS |
| More groups than expected | FAIL after the expected-count-plus-one fetch; no additional fetch |
| Inverted endpoints, unknown predicate or invalid expectation type | Configuration ERROR before connecting |
| NULL interval endpoint | Configuration ERROR before connecting |
| Decimal group keys declared as `"1.0"` and `"1.00"`, equal after decoding | Configuration ERROR for duplicate expected keys |
| Denial, connection or context failure during an aggregate check | Existing access-denial or operational error outcome; no range acceptance |
| Default and opted-in local diagnostics with aggregate failures | Sanitized report contains only the approved category, never metric values |
| Different declared expectation revisions in compared reports | Incomparable according to existing comparison rules |

Before a future live acceptance, separately verify connector result types for
the approved synthetic scalar and grouped queries, including the empty/NULL
cases and fixed-point precision on the chosen Snowflake environment. Record
the verified session, package and connector versions, query and expectation
revisions, and sanitized baseline/regression/restored outcomes. This design's
acceptance uses only the local calculations and review of the proposed
contract.
