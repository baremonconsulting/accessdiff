"""Run the Snowflake report handlers and view definitions against SQLite."""

import re
from pathlib import Path

from examples.results import report_v2

SQL = Path(__file__).resolve().parents[1] / "examples/results/sql"


class BoolOr:
    def __init__(self):
        self.result = None

    def step(self, value):
        if value is not None:
            self.result = bool(value) or bool(self.result)

    def finalize(self):
        return self.result


def sqlite_sql(sql):
    """Adapt only the Snowflake syntax used by the local view harness."""
    sql = sql.replace("CREATE SECURE VIEW", "CREATE VIEW")
    sql = sql.replace(
        "FROM RUN_REPORT_FIELDS_V1 r, LATERAL FLATTEN(INPUT => r.TEST_RESULTS) f",
        "FROM RUN_REPORT_FIELDS_V1 r, json_each(r.TEST_RESULTS) f",
    )
    sql = sql.replace(
        "FROM receipts r, LATERAL FLATTEN(INPUT => r.TEST_RESULTS) f",
        "FROM receipts r, json_each(r.TEST_RESULTS) f",
    )
    sql = re.sub(
        r"\b(REPORT|f\.VALUE):([a-z_.]+)::(?:VARCHAR|BOOLEAN|ARRAY|NUMBER)",
        r"json_extract(\1, '$.\2')",
        sql,
    )
    sql = sql.replace("IFF(", "IIF(")
    original = """  SELECT r.RUN_ID, r.ATTEMPT, r.TOOL_VERSION, r.TOOL_REVISION, r.DATA_REVISION,
         r.EXPECTATIONS_REVISION, r.BASELINE_POLICY_REVISION, r.POLICY_REVISION, r.CONTEXT_REVISION
"""
    # SQLite filters window functions through an outer select.
    sql = sql.replace(
        original,
        "  SELECT * FROM (\n"
        + original.rstrip()
        + ",\n      ROW_NUMBER() OVER (PARTITION BY r.RUN_ID, r.ATTEMPT ORDER BY r.REPORT_SHA256) AS pos\n",
    )
    sql = sql.replace(
        "  QUALIFY ROW_NUMBER() OVER (PARTITION BY r.RUN_ID, r.ATTEMPT ORDER BY r.REPORT_SHA256) = 1",
        "  ) WHERE pos = 1",
    )
    return sql


class LocalSession:
    def __init__(self, database):
        self.database = database
        self.last_insert = None
        self.calls = 0

    def sql(self, sql, params):
        self.calls += 1
        self.last_insert = (sql, params)
        return self

    def collect(self):
        statement, binds = self.last_insert
        statement = statement.replace("TO_NUMBER(?, 38, 0)", "CAST(? AS INTEGER)")
        statement = statement.replace("PARSE_JSON(?)", "json(?)")
        statement = statement.replace(
            "OBJECT_INSERT(incoming.report::OBJECT, 'imported_at',",
            "json_insert(incoming.report, '$.imported_at',",
        )
        return self.database.execute(statement, binds).fetchall()


def install_local_store(connection, *, clock=None):
    connection.create_aggregate("BOOLOR_AGG", 1, BoolOr)
    connection.executescript(
        (SQL / "10-report-artifacts-v1.sql").read_text().split("\nCOMMENT =")[0] + ";"
    )
    connection.executescript(sqlite_sql((SQL / "30-results-v1.sql").read_text()))
    if clock is not None:
        # The local harness keeps the validated UTC representation as text.
        connection.create_function("SYSDATE", 0, clock)
        connection.create_function("TO_CHAR", 2, lambda value, _: value)
        connection.create_function("TO_TIMESTAMP_NTZ", 2, lambda value, _: value)
        connection.executescript(sqlite_sql(report_v2.view_ddl()))


def load_handler(source, name):
    namespace = {}
    exec(compile(source.split("$$")[1], name, "exec"), namespace)
    return namespace[name]
