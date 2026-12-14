"""Exercise the local Streamlit interface on the built-in V1 reports."""

import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parents[2] / "examples" / "streamlit" / "app.py"


class OfflineAppTests(unittest.TestCase):
    def setUp(self):
        self.app = AppTest.from_file(str(APP)).run()
        self.assertFalse(self.app.exception)

    def choose_candidate(self, name):
        self.app.selectbox(key="candidate").set_value(name).run()
        self.assertFalse(self.app.exception)

    def test_default_view_filters_regressions_and_opens_detail(self):
        self.assertEqual(self.app.selectbox(key="baseline").value, "pass")
        self.assertEqual(self.app.selectbox(key="candidate").value, "fail")
        counts = {metric.label: metric.value for metric in self.app.metric}
        self.assertEqual(counts, {"Regression": "2", "Unchanged": "1"})
        data = self.app.dataframe[0].value
        self.assertEqual(set(data["Profile"]), {"a_agent", "a_service", "b_service"})
        self.assertEqual(
            [caption.value for caption in self.app.caption].count(
                "Attempt time: Unknown (V1)"
            ),
            2,
        )
        self.app.toggle(key="regressions").set_value(True).run()
        self.assertFalse(self.app.exception)
        self.assertEqual(
            list(self.app.dataframe[0].value["Profile"]), ["a_agent", "a_service"]
        )
        self.app.selectbox(key="detail").set_value(
            "a_service · a_service_tickets"
        ).run()
        self.assertFalse(self.app.exception)
        self.assertEqual(self.app.code[0].value, "ROW_COUNT_MISMATCH")
        self.assertIn(
            "Candidate · FAIL",
            " ".join(markdown.value for markdown in self.app.markdown),
        )
        self.assertTrue(
            any(
                "secondary roles off · agent active: no" in caption.value
                for caption in self.app.caption
            )
        )

    def test_missing_profiles_are_explained(self):
        self.choose_candidate("incomplete")
        self.assertIn(
            "No result for required profiles: a_service, b_service",
            [item.value for item in self.app.warning],
        )
        self.assertEqual(
            list(self.app.dataframe[0].value["Change"]),
            ["Unchanged", "Incomplete", "Incomplete"],
        )

    def test_execution_error_and_incomparable_revisions_are_distinct(self):
        self.choose_candidate("error")
        self.assertEqual(
            list(self.app.dataframe[0].value["Change"]),
            ["Execution error", "Unchanged", "Unchanged"],
        )
        self.assertEqual(self.app.code[0].value, "QUERY_ERROR")
        self.choose_candidate("incomparable")
        self.assertIn(
            "Runs are not comparable. Data revision differs.",
            [item.value for item in self.app.warning],
        )
        self.assertEqual(set(self.app.dataframe[0].value["Change"]), {"Incomparable"})

    def test_no_regressions_has_a_useful_empty_state(self):
        self.app.selectbox(key="baseline").set_value("fail").run()
        self.choose_candidate("pass")
        self.assertIn("Fixed", [item.label for item in self.app.metric])
        self.app.toggle(key="regressions").set_value(True).run()
        self.assertFalse(self.app.exception)
        self.assertIn(
            "No regressions in this comparison.", [item.value for item in self.app.info]
        )


if __name__ == "__main__":
    unittest.main()
