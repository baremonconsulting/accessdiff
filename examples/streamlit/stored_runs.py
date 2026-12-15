"""Read attempt summaries and selected test results from the secure view."""

from dataclasses import dataclass

from baremon_access_regression.compare import (
    IDENTIFIER,
    RUN_ERRORS,
    CaseOutcome,
    ComparisonReport,
)
from baremon_access_regression.report import (
    DEVIATION_MESSAGES,
    LABEL,
    MAX_ATTEMPT,
    valid_timestamp,
)

RESULTS_VIEW = "RESULTS_V2"
UTC_FORMAT = 'YYYY-MM-DD"T"HH24:MI:SS.FF6"Z"'
CATALOG_SQL = f"""
SELECT DISTINCT RUN_ID, ATTEMPT, SCHEMA_VERSION, RUN_STATUS,
                TO_CHAR(ATTEMPT_STARTED_AT, '{UTC_FORMAT}') AS STARTED_AT
FROM IDENTIFIER(?)
ORDER BY STARTED_AT DESC NULLS LAST, RUN_ID, ATTEMPT DESC
"""
DETAIL_SQL = f"""
SELECT RUN_ID, ATTEMPT, SCHEMA_VERSION, RUN_STATUS, RUN_DIAGNOSTIC,
       TO_CHAR(ATTEMPT_STARTED_AT, '{UTC_FORMAT}') AS STARTED_AT,
       TO_CHAR(ATTEMPT_FINISHED_AT, '{UTC_FORMAT}') AS FINISHED_AT,
       DATA_REVISION, EXPECTATIONS_REVISION, POLICY_REVISION, CONTEXT_REVISION,
       REQUIRED_PROFILE_COUNT, MISSING_PROFILE_COUNT, REQUIRED_TEST_COUNT,
       PROFILE, PROFILE_REPORTED, TEST_ID, TEST_STATUS, DIAGNOSTIC,
       CONTEXT_VERIFIED, SECONDARY_ROLES_DISABLED, AGENT_ACTIVATED
FROM IDENTIFIER(?)
WHERE (RUN_ID = ? AND ATTEMPT = ?) OR (RUN_ID = ? AND ATTEMPT = ?)
"""
ATTEMPT_DIAGNOSTICS = RUN_ERRORS | {
    "PLAN_CONFLICT": "The stored submissions disagree about the test plan.",
    "RESULT_CONFLICT": "The stored submissions disagree about a test result.",
}
TEST_DIAGNOSTICS = {
    "PASS": {None},
    "FAIL": frozenset(DEVIATION_MESSAGES),
    "ERROR": {"CONNECTION_ERROR", "CONTEXT_ERROR", "QUERY_ERROR", "INTERRUPTED"},
    "NOT_RUN": {None},
}
RUN_STATUSES = {"PASS", "FAIL", "ERROR", "INCOMPLETE"}
AttemptKey = tuple[str, int]


class StoredResultsError(RuntimeError):
    """The approved results view cannot supply this comparison."""


@dataclass(frozen=True)
class Attempt:
    key: AttemptKey
    status: str
    schema_version: int | None
    started_at: str | None

    @property
    def label(self) -> str:
        run_id, attempt = self.key
        time = self.started_at or "Unknown time"
        return f"{run_id} · attempt {attempt} · {time} · {self.status}"


def _key(row) -> AttemptKey:
    run_id, attempt = row["RUN_ID"], row["ATTEMPT"]
    if (
        not LABEL.fullmatch(run_id)
        or type(attempt) is not int
        or not 1 <= attempt <= MAX_ATTEMPT
    ):
        raise ValueError("Invalid stored run identity")
    return run_id, attempt


def _attempt(row) -> Attempt:
    status, version, started = (
        row["RUN_STATUS"],
        row["SCHEMA_VERSION"],
        row["STARTED_AT"],
    )
    if (
        status not in RUN_STATUSES
        or (version is not None and (type(version) is not int or version not in (1, 2)))
        or (started is not None and (version != 2 or not valid_timestamp(started)))
    ):
        raise ValueError("Invalid stored attempt summary")
    return Attempt(_key(row), status, version, started)


def _outcome(row) -> CaseOutcome:
    status, diagnostic = row["TEST_STATUS"], row["DIAGNOSTIC"]
    if status == "CONFLICT":
        return CaseOutcome("ERROR", "RESULT_CONFLICT", None)
    if status not in TEST_DIAGNOSTICS or diagnostic not in TEST_DIAGNOSTICS[status]:
        raise ValueError("Invalid stored test outcome")
    agent = row["AGENT_ACTIVATED"]
    if not (
        row["CONTEXT_VERIFIED"] is True
        and row["SECONDARY_ROLES_DISABLED"] is True
        and type(agent) is bool
    ):
        agent = None
    return CaseOutcome(status, diagnostic, agent)


def _report(rows) -> ComparisonReport:
    first = rows[0]
    attempt = _attempt(first)
    run_id, number = attempt.key
    diagnosis, finished = first["RUN_DIAGNOSTIC"], first["FINISHED_AT"]
    if diagnosis is not None and diagnosis not in ATTEMPT_DIAGNOSTICS:
        raise ValueError("Invalid attempt diagnostic")
    if finished is not None and (
        not valid_timestamp(finished)
        or attempt.started_at is None
        or finished < attempt.started_at
    ):
        raise ValueError("Invalid attempt finish time")

    data, expectations, policy, context = (
        first[name]
        for name in (
            "DATA_REVISION",
            "EXPECTATIONS_REVISION",
            "POLICY_REVISION",
            "CONTEXT_REVISION",
        )
    )
    if any(
        value is not None and not LABEL.fullmatch(value)
        for value in (data, expectations, policy, context)
    ):
        raise ValueError("Invalid stored revisions")
    outcomes = {}
    reported = set()
    profiles = set()
    for row in rows:
        profile, test_id = row["PROFILE"], row["TEST_ID"]
        if profile is None and test_id is None and len(rows) == 1:
            continue  # The view retains an attempt even when it has no manifest.
        key = profile, test_id
        if (
            not IDENTIFIER.fullmatch(profile)
            or not IDENTIFIER.fullmatch(test_id)
            or key in outcomes
        ):
            raise ValueError("Invalid or repeated stored test identity")
        profiles.add(profile)
        if row["PROFILE_REPORTED"] is True:
            reported.add(profile)
        outcomes[key] = _outcome(row)
    if (
        len(profiles) != first["REQUIRED_PROFILE_COUNT"]
        or len(profiles - reported) != first["MISSING_PROFILE_COUNT"]
        or len(outcomes) != first["REQUIRED_TEST_COUNT"]
    ):
        raise ValueError("The stored test manifest does not match the attempt")

    return ComparisonReport(
        run_id=run_id,
        attempt=number,
        status=attempt.status,
        run_error=diagnosis,
        data_revision=data,
        expectations_revision=expectations,
        policy_revision=policy,
        context_revision=context,
        required_profiles=frozenset(profiles),
        outcomes=outcomes,
        schema_version=attempt.schema_version,
        started_at=attempt.started_at,
        finished_at=finished,
        reported_profiles=frozenset(reported),
    )


class SnowflakeRuns:
    """Read the approved view through the app's active Snowpark session."""

    def __init__(self, session, view: str = RESULTS_VIEW):
        self.session = session
        self.view = view

    def _collect(self, sql, *params):
        try:
            return self.session.sql(sql, params=[self.view, *params]).collect()
        except Exception as error:
            raise StoredResultsError("Results view query failed") from error

    def catalog(self) -> dict[AttemptKey, Attempt]:
        rows = self._collect(CATALOG_SQL)
        try:
            catalog = {}
            for row in rows:
                attempt = _attempt(row)
                if attempt.key in catalog:
                    raise ValueError("Repeated attempt in the catalog")
                catalog[attempt.key] = attempt
            return catalog
        except (KeyError, TypeError, ValueError) as error:
            raise StoredResultsError("Invalid results view catalog") from error

    def read_pair(
        self, baseline: AttemptKey, candidate: AttemptKey
    ) -> tuple[ComparisonReport, ComparisonReport]:
        rows = self._collect(DETAIL_SQL, *baseline, *candidate)
        by_attempt = {baseline: [], candidate: []}
        try:
            for row in rows:
                by_attempt[_key(row)].append(row)
            return _report(by_attempt[baseline]), _report(by_attempt[candidate])
        except (IndexError, KeyError, TypeError, ValueError) as error:
            raise StoredResultsError("Invalid or missing stored test detail") from error
