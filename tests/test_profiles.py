import tomllib
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from baremon_access_regression.cli import main
from baremon_access_regression.profiles import count_profiles

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/profiles.toml"


class ProfileChecks(unittest.TestCase):
    def test_example_profiles_use_distinct_identities_and_the_same_role(self):
        profiles = tomllib.loads(EXAMPLE.read_text(encoding="utf-8"))["profiles"]
        service, agent = profiles["service"], profiles["service_agent"]
        self.assertEqual(count_profiles(EXAMPLE), 2)
        self.assertEqual(
            (service["user_type"], agent["user_type"]), ("SERVICE", "SERVICE_AGENT")
        )
        self.assertNotEqual(service["user"], agent["user"])
        self.assertEqual(service["role"], agent["role"])

    def test_cli_reports_a_count_without_printing_values(self):
        stdout = StringIO()
        with redirect_stdout(stdout):
            self.assertEqual(main(["check-profiles", str(EXAMPLE)]), 0)
        self.assertEqual(stdout.getvalue(), "Profile definitions checked locally: 2\n")

    def test_cli_rejects_invalid_toml_and_incomplete_profiles(self):
        for text, expected in (
            ("[profiles", "not valid TOML"),
            (b"\xff", "not valid TOML"),
            ("[profiles]", "non-empty profiles table"),
            (
                '[profiles.service]\nuser = "EXAMPLE_USER"\n',
                "documented connection fields",
            ),
        ):
            with self.subTest(text=text), TemporaryDirectory() as directory:
                path = Path(directory) / "fictitious.toml"
                path.write_bytes(
                    text.encode("utf-8") if isinstance(text, str) else text
                )
                stderr = StringIO()
                with redirect_stderr(stderr):
                    self.assertEqual(main(["check-profiles", str(path)]), 2)
                self.assertIn(expected, stderr.getvalue())

    def test_cli_rejects_unused_fields_without_printing_values(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "fictitious.toml"
            path.write_text(
                EXAMPLE.read_text(encoding="utf-8") + 'token = "FICTITIOUS_VALUE"\n',
                encoding="utf-8",
            )
            stderr = StringIO()
            with redirect_stderr(stderr):
                self.assertEqual(main(["check-profiles", str(path)]), 2)
            self.assertIn("documented connection fields", stderr.getvalue())
            self.assertNotIn("FICTITIOUS_VALUE", stderr.getvalue())
