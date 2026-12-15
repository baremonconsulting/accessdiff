"""Compare stored Baremon Access Regression attempts in a Snowflake warehouse runtime."""

import streamlit as st

from examples.streamlit.app import show_attempt, show_comparison, show_page
from examples.streamlit.stored_runs import (
    RESULTS_VIEW,
    Attempt,
    AttemptKey,
    SnowflakeRuns,
    StoredResultsError,
)


def _session():
    try:
        from snowflake.snowpark.context import get_active_session

        return get_active_session()
    except Exception as error:
        raise StoredResultsError("The app has no active Snowflake session") from error


def _choose(
    label: str, key: str, options: dict[AttemptKey, Attempt], default: AttemptKey
):
    # Older Streamlit versions recreate the widget when its options change.
    selection_key = f"{key}-selection"
    selected = st.session_state.get(selection_key)
    if selected not in options:
        selected = default
        st.session_state[selection_key] = selected

    def remember_selection():
        st.session_state[selection_key] = st.session_state[key]

    choices = list(options)
    return st.selectbox(
        label,
        choices,
        index=choices.index(selected),
        key=key,
        format_func=lambda value: options[value].label,
        on_change=remember_selection,
    )


def main() -> None:
    show_page(f"Stored results · {RESULTS_VIEW}")
    st.button("Refresh runs", key="refresh-runs")
    try:
        source = SnowflakeRuns(_session())
        options = source.catalog()
    except StoredResultsError:
        st.error("Could not read the results view. Select Refresh runs to try again.")
        return

    if not options:
        st.info("The results view has no stored attempts.")
        return
    if len(options) == 1:
        st.info("One stored attempt is available. Import a second attempt to compare.")
        return

    newest, previous, *_ = options
    left, right = st.columns(2)
    with left:
        baseline_key = _choose("Baseline run", "stored-baseline", options, previous)
    with right:
        candidate_key = _choose("Candidate run", "stored-candidate", options, newest)
    if baseline_key is None or candidate_key is None or baseline_key == candidate_key:
        st.info("Choose two different attempts to compare.")
        return
    try:
        baseline, candidate = source.read_pair(baseline_key, candidate_key)
    except StoredResultsError:
        st.error(
            "Could not read the selected attempts. Select Refresh runs to try again."
        )
        return

    for key, column, report in (
        ("baseline-panel", left, baseline),
        ("candidate-panel", right, candidate),
    ):
        with column, st.container(border=True, key=key):
            show_attempt(report)
    if not baseline.outcomes or not candidate.outcomes:
        st.info("At least one stored attempt has no available test manifest.")
        return
    show_comparison(baseline, candidate)


if __name__ == "__main__":
    main()
