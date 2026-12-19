"""Exercise the bundled starter command and its no-overwrite contract."""

import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from baremon_access_regression.cli import main
from baremon_access_regression.starter import EXAMPLE_FILES

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class InitTests(unittest.TestCase):
    def command(self, *args):
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(list(map(str, args)))
        return code, stdout.getvalue(), stderr.getvalue()

    def test_creates_complete_local_example_and_compares_reports(self):
        with TemporaryDirectory() as directory:
            target = Path(directory) / "starter"
            code, stdout, stderr = self.command("init", target)
            self.assertEqual((code, stderr), (0, ""))
            self.assertIn("Created synthetic starter examples", stdout)
            self.assertEqual(
                {
                    path.relative_to(target).as_posix()
                    for path in target.rglob("*")
                    if path.is_file()
                },
                set(EXAMPLE_FILES),
            )
            for name in EXAMPLE_FILES:
                self.assertEqual(
                    (target / name).read_bytes(), (EXAMPLES / name).read_bytes()
                )
            with patch("baremon_access_regression.runner.connect_profile") as connect:
                code, stdout, stderr = self.command(
                    "validate",
                    target / "quickstart/items.yaml",
                    "--profiles",
                    target / "profiles.toml",
                    "--connections",
                    target / "connections.toml",
                )
                connect.assert_not_called()
            self.assertEqual((code, stderr), (0, ""))
            self.assertIn("tests=1, profiles=1", stdout)
            for report, expected in (
                ("pass.json", 0),
                ("mask-loss.json", 1),
                ("error.json", 2),
            ):
                with self.subTest(report=report):
                    code, _, _ = self.command(
                        "diff",
                        target / "reports/v2/pass.json",
                        target / "reports/v2" / report,
                    )
                    self.assertEqual(code, expected)

    def test_existing_paths_are_untouched(self):
        with TemporaryDirectory() as directory:
            parent = Path(directory)
            for target in (parent / "occupied", parent / "empty", parent / "file"):
                if target.name == "file":
                    target.write_text("existing")
                else:
                    target.mkdir()
                    if target.name == "occupied":
                        (target / "profiles.toml").write_text("existing")
                before = (
                    {p.name: p.read_bytes() for p in target.iterdir()}
                    if target.is_dir()
                    else target.read_bytes()
                )
                code, _, stderr = self.command("init", target)
                self.assertEqual(code, 2)
                self.assertIn("destination already exists", stderr)
                after = (
                    {p.name: p.read_bytes() for p in target.iterdir()}
                    if target.is_dir()
                    else target.read_bytes()
                )
                self.assertEqual(after, before)

    def test_failed_publication_does_not_leave_partial_examples(self):
        with TemporaryDirectory() as directory:
            target = Path(directory) / "starter"
            with patch.object(
                Path, "replace", side_effect=OSError("synthetic failure")
            ):
                code, _, stderr = self.command("init", target)
            self.assertEqual(code, 2)
            self.assertIn("could not create", stderr)
            self.assertFalse(target.exists())
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_interrupt_returns_an_error(self):
        with patch(
            "baremon_access_regression.cli.create_examples",
            side_effect=KeyboardInterrupt,
        ):
            code, _, stderr = self.command("init", "unused")
        self.assertEqual(code, 2)
        self.assertIn("interrupted", stderr)
