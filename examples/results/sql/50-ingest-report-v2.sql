CREATE PROCEDURE INGEST_RUN_REPORT_V2(REPORT_JSON VARCHAR)
RETURNS VARCHAR
LANGUAGE PYTHON
RUNTIME_VERSION = '3.12'
PACKAGES = ('snowflake-snowpark-python')
HANDLER = 'ingest_v2'
EXECUTE AS OWNER
AS
$$
# Include the v1 validator and receipt writer here when rendering this procedure.

from datetime import datetime

RELEASE = re.compile(r"[0-9]+(?:\.[0-9]+){1,3}", re.ASCII)
UTC_TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z")
INSERT_V2 = INSERT_REPORT.format(
    stored_report="""OBJECT_INSERT(incoming.report::OBJECT, 'imported_at',
                     TO_CHAR(SYSDATE(), 'YYYY-MM-DD"T"HH24:MI:SS.FF6"Z"'))""",
)


def checked_timestamp(value):
    if value is not None:
        require(matches(UTC_TIMESTAMP, value))
        datetime.fromisoformat(value)
    return value


def canonical_v2(payload):
    require(isinstance(payload, str))
    report = json.loads(payload, object_pairs_hook=unique_object)
    require(object_keys(report, HEADER_KEYS | {"started_at", "finished_at"}))
    require(type(report["schema_version"]) is int and report["schema_version"] == 2)
    started = checked_timestamp(report.pop("started_at"))
    finished = checked_timestamp(report.pop("finished_at"))
    require(finished is None or (started is not None and finished >= started))

    original_results = report["results"]
    require(isinstance(original_results, list))
    runtimes = []
    for case in original_results:
        require(object_keys(case, TEST_KEYS | {"runtime"}))
        runtime = case.pop("runtime")
        require((runtime is None) == (case["context"] is None))
        if runtime is not None:
            require(object_keys(runtime, {"python", "connector", "snowflake"}))
            require(matches(RELEASE, runtime["python"]) and matches(RELEASE, runtime["snowflake"]))
            require(nullable_label(RELEASE, runtime["connector"]))
        require(started is not None or case["status"] == "NOT_RUN")
        runtimes.append(runtime)

    report["schema_version"] = 1
    normalized, plan = canonical_v1(report)
    by_test = {
        (case["profile"], case["test_id"]): runtime
        for case, runtime in zip(original_results, runtimes)
    }
    for case in normalized["results"]:
        case["runtime"] = by_test[case["profile"], case["test_id"]]
    normalized.update(schema_version=2, started_at=started, finished_at=finished)
    return drop_null_members(normalized), plan


def ingest_v2(session, report_json):
    try:
        report, plan = canonical_v2(report_json)
    except (ValueError, RecursionError):
        return "INVALID_REPORT"
    return store(session, report, plan, INSERT_V2)
$$;
