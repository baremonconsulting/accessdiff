"""Exercise the documentation gate with synthetic repositories and mocked HTTP."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from check_links import (
    Document,
    Repository,
    check_documents,
    probe_public_link,
    public_doc_url,
)

OWNER_REPO = "https://github.com/baremonconsulting/baremon-access-regression"


class MarkdownTests(unittest.TestCase):
    def test_links_and_anchors_use_rendered_markdown(self):
        doc = Document("""# A heading (`CLI`)
## Repeat
## Repeat
<a id="explicit"></a>

| Link |
| --- |
| [guide][ref] |

![image](media/example.png)

[ref]: guide.md#intro

```text
[not a link](absent.md)
```

`[not a link](absent.md)`
""")
        self.assertEqual(
            doc.anchors, {"a-heading-cli", "repeat", "repeat-1", "explicit"}
        )
        self.assertEqual(doc.links, ["guide.md#intro", "media/example.png"])


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "docs").mkdir()
        (self.root / "docs/README.md").write_text("# Directory overview\n")
        (self.root / "docs/guide.md").write_text(
            "# Released heading\n\nSee [root](../README.md#overview).\n"
        )
        (self.root / "README.md").write_text(
            "# Overview\n\n[Guide](docs/guide.md#current-heading)\n"
        )
        (self.root / "docs/space name.md").write_text("# Spaced heading\n")
        (self.root / "docs/image.png").write_bytes(b"synthetic image")
        (self.root / "code.txt").write_text("one\ntwo\nthree\n")
        self.git("init", "-q", "-b", "main")
        self.git("add", ".")
        self.git(
            "-c",
            "user.name=Documentation test",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "Initial test revision",
        )
        self.git("tag", "v0.1.0")
        self.released = self.git("rev-parse", "HEAD").strip()
        (self.root / "docs/guide.md").write_text(
            "# Current heading\n\nSee [root](../README.md#overview).\n"
        )
        self.repo = Repository(self.root)

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.root), *args], text=True)

    def test_relative_file_directory_image_and_fragment(self):
        for source, link in (
            ("docs/guide.md", "../README.md#overview"),
            ("README.md", "docs/space%20name.md#spaced-heading"),
            ("README.md", "docs/"),
            ("README.md", "docs/#directory-overview"),
            ("docs/guide.md", "image.png"),
            ("README.md", "code.txt#L1-L3"),
            ("README.md", "README.md#L1"),
        ):
            with self.subTest(link=link):
                self.assertIsNone(self.repo.check_link(source, link))

    def test_released_ref_and_candidate_main_are_distinct(self):
        for target in (
            f"{OWNER_REPO}/blob/v0.1.0/docs/guide.md#released-heading",
            f"{OWNER_REPO}/blob/{self.released}/docs/guide.md#released-heading",
            f"{OWNER_REPO}/blob/main/docs/guide.md#current-heading",
            f"{OWNER_REPO}/tree/v0.1.0/docs",
            f"{OWNER_REPO}/compare/v0.1.0...main",
        ):
            with self.subTest(target=target):
                self.assertIsNone(self.repo.check_link("README.md", target))
        with self.assertRaisesRegex(ValueError, "missing heading"):
            self.repo.check_link(
                "README.md", f"{OWNER_REPO}/blob/v0.1.0/docs/guide.md#current-heading"
            )

    def test_missing_path_anchor_ref_and_line_range_fail(self):
        for target, reason in (
            ("absent.md", "missing tracked path"),
            ("docs/guide.md#released-heading", "missing heading"),
            ("../outside.md", "escapes the repository"),
            ("code.txt#L4", "invalid line range"),
            (f"{OWNER_REPO}/blob/v9.9.9/README.md", "unknown Git ref"),
        ):
            with (
                self.subTest(target=target),
                self.assertRaisesRegex(ValueError, reason),
            ):
                self.repo.check_link("README.md", target)

    def test_deleted_tracked_file_fails(self):
        (self.root / "docs/image.png").unlink()
        with self.assertRaisesRegex(ValueError, "missing repository file"):
            self.repo.check_link("README.md", "docs/image.png")

    def test_document_gate_reports_missing_links(self):
        (self.root / "README.md").write_text("# Overview\n\n[missing](absent.md)\n")
        errors, _ = check_documents(self.repo)
        self.assertEqual(len(errors), 1)
        self.assertIn("README.md: absent.md", errors[0])


class ExternalTests(unittest.TestCase):
    def test_probe_restricts_requests_to_public_documentation_origins(self):
        self.assertTrue(public_doc_url("https://docs.github.com/en/actions"))
        self.assertFalse(public_doc_url("https://example.invalid/guide"))
        self.assertFalse(public_doc_url("http://docs.github.com/en/actions"))
        with patch("check_links.head_status") as request:
            self.assertEqual(
                probe_public_link("https://example.invalid/guide")[0], "unverified"
            )
            self.assertEqual(
                probe_public_link(f"{OWNER_REPO}/security/advisories/new")[0],
                "restricted",
            )
            request.assert_not_called()

    def test_probe_distinguishes_definite_missing_and_unavailable(self):
        url = "https://docs.github.com/en/actions"
        for status, expected in (
            (200, "reachable"),
            (404, "broken"),
            (410, "broken"),
            (429, "unverified"),
            (None, "unverified"),
        ):
            with (
                self.subTest(status=status),
                patch("check_links.head_status", return_value=(status, None)),
            ):
                self.assertEqual(probe_public_link(url)[0], expected)

    def test_redirect_is_checked_without_following_other_origins(self):
        source = "https://docs.github.com/en/old"
        with patch(
            "check_links.head_status", side_effect=[(301, "/en/new"), (200, None)]
        ) as request:
            self.assertEqual(probe_public_link(source)[0], "reachable")
            self.assertEqual(
                [call.args[0] for call in request.call_args_list],
                [source, "https://docs.github.com/en/new"],
            )
        with patch(
            "check_links.head_status",
            return_value=(302, "https://example.invalid/other"),
        ) as request:
            self.assertEqual(probe_public_link(source)[0], "unverified")
            request.assert_called_once_with(source)

    def test_release_asset_redirect_does_not_download_archive(self):
        source = f"{OWNER_REPO}/releases/download/v0.1.0/example.whl"
        with patch(
            "check_links.head_status",
            return_value=(302, "https://release-assets.githubusercontent.com/example"),
        ) as request:
            self.assertEqual(
                probe_public_link(source), ("reachable", "release asset redirect")
            )
            request.assert_called_once_with(source)


if __name__ == "__main__":
    unittest.main()
