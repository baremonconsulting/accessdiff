CREATE PROCEDURE INGEST_RUN_REPORT_V1(REPORT_JSON VARCHAR)
RETURNS VARCHAR
LANGUAGE PYTHON
RUNTIME_VERSION = '3.12'
PACKAGES = ('snowflake-snowpark-python')
HANDLER = 'ingest'
EXECUTE AS OWNER
AS
$$
import hashlib
import json
import re

IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9_-]*")
LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
VERSION = re.compile(r"[0-9][A-Za-z0-9.!+_-]*")
REVISION = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
RUN_ERRORS = (None, "CONFIGURATION_ERROR", "INTERRUPTED")
MISMATCHES = (
    "ROW_COUNT_MISMATCH", "TICKET_IDS_MISMATCH", "CONTACT_VALUE_MISMATCH",
    "COLUMN_NAMES_MISMATCH", "ROW_KEYS_MISMATCH", "ROW_VALUES_MISMATCH",
    "ACCESS_DENIED", "UNEXPECTED_ACCESS",
)
SETUP_ERRORS = ("CONNECTION_ERROR", "CONTEXT_ERROR")
HEADER_KEYS = {
    "schema_version", "visibility", "run_id", "attempt", "tool", "revisions",
    "required_profiles", "selected_profile", "complete", "status", "run_error", "results",
}
REVISION_KEYS = {"data", "expectations", "baseline_policy", "policy", "context"}
TEST_KEYS = {"test_id", "profile", "status", "diagnostic", "context", "query_id"}
CONTEXT_KEYS = {"verified", "secondary_roles_disabled", "agent_activated"}
INSERT_REPORT = """
INSERT INTO RUN_REPORT_ARTIFACTS_V1 (RUN_ID, ATTEMPT, REPORT_SHA256, PLAN_SHA256, REPORT)
SELECT incoming.run_id, incoming.attempt, incoming.report_sha256,
       incoming.plan_sha256, {stored_report}
FROM (
  SELECT ? AS run_id, TO_NUMBER(?, 38, 0) AS attempt, ? AS report_sha256,
         ? AS plan_sha256, PARSE_JSON(?) AS report
) incoming
WHERE NOT EXISTS (
  SELECT 1 FROM RUN_REPORT_ARTIFACTS_V1 stored
  WHERE stored.run_id = incoming.run_id AND stored.attempt = incoming.attempt
    AND stored.report_sha256 = incoming.report_sha256
)
"""
INSERT = INSERT_REPORT.format(stored_report="incoming.report")


class InvalidReport(ValueError):
    pass


def require(condition):
    if not condition:
        raise InvalidReport


def unique_object(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs))
    return result


def matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def nullable_label(pattern, value):
    return value is None or matches(pattern, value)


def object_keys(value, expected):
    return isinstance(value, dict) and value.keys() == expected


def validate_result(result):
    require(object_keys(result, TEST_KEYS))
    require(matches(IDENTIFIER, result["profile"]) and matches(IDENTIFIER, result["test_id"]))
    require(result["query_id"] is None)
    status, diagnostic, context = result["status"], result["diagnostic"], result["context"]
    if context is not None:
        require(object_keys(context, CONTEXT_KEYS))
        require(context["verified"] is True and context["secondary_roles_disabled"] is True)
        require(type(context["agent_activated"]) is bool)

    if status in ("PASS", "NOT_RUN"):
        require(diagnostic is None and (context is not None) == (status == "PASS"))
    elif status == "FAIL":
        require(diagnostic in MISMATCHES and context is not None)
    elif status == "ERROR":
        if diagnostic != "INTERRUPTED":
            require(
                (diagnostic in SETUP_ERRORS and context is None)
                or (diagnostic == "QUERY_ERROR" and context is not None)
            )
    else:
        raise InvalidReport


def canonical_report(payload):
    require(isinstance(payload, str))
    return canonical_v1(json.loads(payload, object_pairs_hook=unique_object))


def canonical_v1(report):
    require(object_keys(report, HEADER_KEYS))
    require(type(report["schema_version"]) is int and report["schema_version"] == 1)
    require(report["visibility"] == "sanitized")
    require(matches(LABEL, report["run_id"]))
    require(type(report["attempt"]) is int and 0 < report["attempt"] < 10**38)
    require(type(report["complete"]) is bool and report["run_error"] in RUN_ERRORS)

    tool = report["tool"]
    require(object_keys(tool, {"version", "revision"}))
    require(nullable_label(VERSION, tool["version"]) and nullable_label(REVISION, tool["revision"]))
    revisions = report["revisions"]
    require(object_keys(revisions, REVISION_KEYS))
    require(all(nullable_label(LABEL, value) for value in revisions.values()))

    profiles = report["required_profiles"]
    selected = report["selected_profile"]
    require(isinstance(profiles, list) and all(matches(IDENTIFIER, p) for p in profiles))
    require(len(set(profiles)) == len(profiles))
    require(selected is None or selected in profiles)

    results = report["results"]
    require(isinstance(results, list))
    for result in results:
        validate_result(result)
    require(set(profiles) == {case["profile"] for case in results})
    identities = sorted((case["profile"], case["test_id"]) for case in results)
    require(len(set(identities)) == len(identities))
    require(selected is None or all(
        case["profile"] == selected or case["status"] == "NOT_RUN" for case in results
    ))
    require(not any(case["diagnostic"] == "INTERRUPTED" for case in results)
            or report["run_error"] == "INTERRUPTED")
    if results:
        require(all(revisions[name] is not None for name in ("data", "expectations", "baseline_policy")))

    statuses = {case["status"] for case in results}
    complete = bool(results) and "NOT_RUN" not in statuses and report["run_error"] is None
    outcome = "INCOMPLETE"
    if complete:
        outcome = next(s for s in ("ERROR", "FAIL", "PASS") if s in statuses)
    require(report["complete"] == complete and report["status"] == outcome)

    # Reordering the same report has no effect on receipt or plan identity.
    report["required_profiles"] = sorted(profiles)
    report["results"] = sorted(results, key=lambda case: (case["profile"], case["test_id"]))
    for case in report["results"]:
        del case["query_id"]
    plan = {"tool": tool, "revisions": revisions, "tests": identities} if identities else None
    # Missing paths project as SQL NULL without relying on JSON-null casts.
    return drop_null_members(report), plan


def drop_null_members(value):
    if isinstance(value, dict):
        return {key: drop_null_members(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [drop_null_members(item) for item in value]
    return value


def normalize(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def store(session, report, plan, insert):
    body = normalize(report)
    plan_sha = digest(normalize(plan)) if plan is not None else None
    session.sql(
        insert,
        params=[report["run_id"], str(report["attempt"]), digest(body), plan_sha, body],
    ).collect()
    return "ACCEPTED"


def ingest(session, report_json):
    try:
        report, plan = canonical_report(report_json)
    except (ValueError, RecursionError):
        return "INVALID_REPORT"
    return store(session, report, plan, INSERT)
$$;
