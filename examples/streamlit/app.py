"""Review the repository's synthetic Baremon Access Regression reports in Streamlit."""

from collections import Counter
from pathlib import Path

import streamlit as st

from baremon_access_regression.compare import (
    CaseOutcome,
    Change,
    ComparisonReport,
    TestComparison,
    compare_runs,
    read_report,
)
from examples.streamlit.stored_runs import ATTEMPT_DIAGNOSTICS

SCENARIOS = {
    "pass": "Reference",
    "fail": "Row access regression",
    "incomplete": "Missing profiles",
    "error": "Query error",
    "incomparable": "Different data revision",
}
EXAMPLES = {
    **{f"v2/{key}": f"{label} (V2)" for key, label in SCENARIOS.items()},
    "v2/mask-loss": "Masking regression (V2)",
    **{key: f"{label} (V1)" for key, label in SCENARIOS.items()},
}
STATUS_COLORS = {
    "PASS": "green",
    "FAIL": "red",
    "ERROR": "orange",
    "INCOMPLETE": "gray",
}
DIAGNOSTICS = {
    "ROW_COUNT_MISMATCH": "Visible row count differs from the expectation.",
    "TICKET_IDS_MISMATCH": "The visible row identifiers differ from the expectation.",
    "CONTACT_VALUE_MISMATCH": "Returned contact values differ from the expectation.",
    "COLUMN_NAMES_MISMATCH": "The result has a different set of column names.",
    "ROW_KEYS_MISMATCH": "The visible row keys differ from the expectation.",
    "ROW_VALUES_MISMATCH": "Returned values or types differ from the expectation.",
    "ACCESS_DENIED": "The expected query access was denied.",
    "UNEXPECTED_ACCESS": "The query succeeded despite an expectation of denial.",
    "CONNECTION_ERROR": "Snowflake authentication or connection failed.",
    "CONTEXT_ERROR": "The session did not match the expected profile.",
    "QUERY_ERROR": "The test query failed to complete.",
    "INTERRUPTED": "The test execution was interrupted.",
    "RESULT_CONFLICT": "The stored submissions report different outcomes for this test.",
}
REPORT_DIR = Path(__file__).resolve().parents[1] / "reports"
STYLE = Path(__file__).with_name("style.css")


def show_attempt(report: ComparisonReport) -> None:
    st.badge(report.status, color=STATUS_COLORS[report.status])
    st.text(f"{report.run_id} · attempt {report.attempt}")
    unknown_time = (
        "Unknown"
        if report.schema_version is None
        else f"Unknown (V{report.schema_version})"
    )
    started_at = report.started_at or unknown_time
    st.caption(f"Attempt time: {started_at}")
    st.caption(f"Policy: {report.policy_revision or 'Unknown'}")
    if report.missing_profiles:
        st.warning(
            "No result for required profiles: " + ", ".join(report.missing_profiles)
        )
    elif report.status == "INCOMPLETE":
        st.warning("The attempt did not finish all planned tests.")
    if report.run_error:
        st.error(ATTEMPT_DIAGNOSTICS[report.run_error])


def outcome_status(result: CaseOutcome | None) -> str:
    return result.status if result is not None else "MISSING"


def row_label(row: TestComparison) -> str:
    return f"{row.profile} · {row.test_id}"


def show_detail(
    row: TestComparison, baseline: ComparisonReport, candidate: ComparisonReport
) -> None:
    st.markdown(f"**{row.change}**")
    st.write(row.reason)
    for label, report, outcome, column in zip(
        ("Baseline", "Candidate"),
        (baseline, candidate),
        (row.baseline, row.candidate),
        st.columns(2),
    ):
        with column:
            st.markdown(f"**{label} · {outcome_status(outcome)}**")
            st.caption(f"Policy: {report.policy_revision or 'Unknown'}")
            if outcome is None:
                st.caption("No test in this attempt.")
                continue
            if outcome.diagnostic:
                st.code(outcome.diagnostic, language=None)
                st.write(DIAGNOSTICS[outcome.diagnostic])
            agent = outcome.agent_activated
            if agent is None:
                st.caption("Test session context unavailable.")
            else:
                st.caption(
                    f"Verified test session · secondary roles off · agent active: {'yes' if agent else 'no'}"
                )


def show_page(source: str) -> None:
    st.set_page_config(
        page_title="Baremon Access Regression | Run comparison", layout="wide"
    )
    st.html(STYLE)
    st.title("Baremon Access Regression")
    st.markdown("Compare Snowflake access test runs before changing a policy.")
    st.caption(source)


def show_comparison(baseline: ComparisonReport, candidate: ComparisonReport) -> None:
    comparison = compare_runs(baseline, candidate)
    st.header("Test results")
    if comparison.differences:
        st.warning("Runs are not comparable. " + " ".join(comparison.differences))
    if not comparison.rows:
        st.info("Neither attempt has a planned test to compare.")
        return

    counts = Counter(row.change for row in comparison.rows)
    summary = st.container(horizontal=True, gap="small")
    for change, count in sorted(counts.items()):
        summary.metric(str(change), count, border=True, width=190)
    only_regressions = st.toggle("Only regressions", key="regressions")
    visible = tuple(
        row
        for row in comparison.rows
        if not only_regressions or row.change is Change.REGRESSION
    )
    if not visible:
        st.info("No regressions in this comparison.")
        return

    st.dataframe(
        {
            "Profile": [row.profile for row in visible],
            "Test": [row.test_id for row in visible],
            "Baseline": [outcome_status(row.baseline) for row in visible],
            "Candidate": [outcome_status(row.candidate) for row in visible],
            "Change": [str(row.change) for row in visible],
        },
        hide_index=True,
        width="stretch",
    )

    with st.container(border=True, key="detail-panel"):
        st.subheader("Test detail")
        by_label = {row_label(row): row for row in visible}
        selection = st.selectbox("Choose a test", by_label, key="detail")
        show_detail(by_label[selection], baseline, candidate)


def main() -> None:
    show_page("Offline demo · Synthetic reports")
    try:
        reports = {key: read_report(REPORT_DIR / f"{key}.json") for key in EXAMPLES}
    except (OSError, ValueError):
        st.error(
            "Could not load the bundled reports. Check the example files and try again."
        )
        st.stop()

    baseline_column, candidate_column = st.columns(2)
    with baseline_column:
        with st.container(border=True, key="baseline-panel"):
            left = st.selectbox(
                "Baseline run",
                EXAMPLES,
                format_func=EXAMPLES.__getitem__,
                key="baseline",
            )
            baseline = reports[left]
            show_attempt(baseline)
    with candidate_column:
        with st.container(border=True, key="candidate-panel"):
            right = st.selectbox(
                "Candidate run",
                EXAMPLES,
                index=1,
                format_func=EXAMPLES.__getitem__,
                key="candidate",
            )
            candidate = reports[right]
            show_attempt(candidate)
    show_comparison(baseline, candidate)


if __name__ == "__main__":
    main()
