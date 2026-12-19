"""Check Markdown links in the public repository and its documented Git refs."""

import argparse
import posixpath
import re
import subprocess
import time
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from markdown_it import MarkdownIt

ROOT = Path(__file__).resolve().parents[2]
REPOSITORY = ("baremonconsulting", "baremon-access-regression")
MARKDOWN = MarkdownIt("gfm-like")
PUBLIC_DOC_HOSTS = frozenset(
    {
        "docs.astral.sh",
        "docs.github.com",
        "docs.pypi.org",
        "docs.snowflake.com",
        "pip.pypa.io",
        "securityscorecards.dev",
        "www.securityscorecards.dev",
    }
)
RELEASE_ASSET_HOSTS = frozenset(
    {"release-assets.githubusercontent.com", "objects.githubusercontent.com"}
)
PRIVATE_REPORTING = "https://github.com/baremonconsulting/baremon-access-regression/security/advisories/new"


def heading_slug(text):
    """Form the GitHub-style slug used by the documentation's headings."""
    return "".join(
        "-" if char.isspace() else char
        for char in text.strip().lower()
        if char.isspace() or char in "-_" or unicodedata.category(char)[0] in "LMN"
    )


class Document(HTMLParser):
    """Collect actual rendered links and heading or explicit HTML anchors."""

    def __init__(self, markdown):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.anchors = set()
        self.headings = set()
        self.heading = None
        self.feed(MARKDOWN.render(markdown))
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and attrs.get("href") is not None:
            self.links.append(attrs["href"])
        if tag == "img" and attrs.get("src") is not None:
            self.links.append(attrs["src"])
            if self.heading is not None:
                self.heading.append(attrs.get("alt", ""))
        if attrs.get("id"):
            self.anchors.add(attrs["id"])
        if tag == "a" and attrs.get("name"):
            self.anchors.add(attrs["name"])
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self.heading = []

    def handle_data(self, data):
        if self.heading is not None:
            self.heading.append(data)

    def handle_endtag(self, tag):
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"} and self.heading is not None:
            base = heading_slug("".join(self.heading))
            slug = base
            suffix = 1
            while slug in self.headings:
                slug = f"{base}-{suffix}"
                suffix += 1
            self.headings.add(slug)
            self.anchors.add(slug)
            self.heading = None


class Repository:
    """Resolve tracked paths against the working tree or an immutable Git ref."""

    def __init__(self, root):
        self.root = root.resolve()
        self._file_lists = {}
        self._documents = {}

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-C", str(self.root), *args], stderr=subprocess.DEVNULL
        )

    def files(self, revision=None):
        if revision not in self._file_lists:
            if revision is None:
                result = self.git("ls-files", "-z")
            else:
                result = self.git("ls-tree", "-r", "--name-only", "-z", revision)
            self._file_lists[revision] = frozenset(
                result.decode().rstrip("\0").split("\0")
            )
        return self._file_lists[revision]

    def revision(self, ref):
        if ref == "main":
            return None
        name = ref if re.fullmatch(r"[0-9a-f]{40}", ref) else f"refs/tags/{ref}"
        try:
            return (
                self.git(
                    "rev-parse", "--verify", "--end-of-options", name + "^{commit}"
                )
                .decode()
                .strip()
            )
        except subprocess.CalledProcessError as error:
            raise ValueError(f"unknown Git ref {ref}") from error

    def worktree_file(self, path):
        file = (self.root / path).resolve()
        if not file.is_relative_to(self.root) or not file.is_file():
            raise ValueError(f"missing repository file: {path}")
        return file

    def content(self, path, revision):
        if revision is not None:
            return self.git("show", f"{revision}:{path}").decode("utf-8")
        return self.worktree_file(path).read_text(encoding="utf-8")

    def document(self, path, revision=None):
        key = (revision, path)
        if key not in self._documents:
            self._documents[key] = Document(self.content(path, revision))
        return self._documents[key]

    def check_target(self, path, fragment, revision=None, kind=None):
        path = posixpath.normpath(path.lstrip("/"))
        if path == ".." or path.startswith("../"):
            raise ValueError(f"path escapes the repository: {path}")
        files = self.files(revision)
        if path in files:
            if kind == "tree":
                raise ValueError(f"expected a directory: {path}")
            if revision is None:
                self.worktree_file(path)
        elif path == "." or any(name.startswith(path + "/") for name in files):
            if kind == "blob":
                raise ValueError(f"expected a file: {path}")
            if fragment:
                self.check_target(
                    posixpath.join(path, "README.md"), fragment, revision, "blob"
                )
            return
        else:
            raise ValueError(f"missing tracked path: {path}")
        if fragment:
            self.check_fragment(path, fragment, revision)

    def check_fragment(self, path, fragment, revision):
        lines = re.fullmatch(r"L(\d+)(?:-L(\d+))?", fragment)
        if lines:
            start = int(lines[1])
            end = int(lines[2] or lines[1])
            if not 1 <= start <= end <= len(self.content(path, revision).splitlines()):
                raise ValueError(f"invalid line range: {path}#{fragment}")
        elif PurePosixPath(path).suffix.lower() == ".md":
            if fragment not in self.document(path, revision).anchors:
                raise ValueError(f"missing heading or HTML anchor: {path}#{fragment}")
        else:
            raise ValueError(f"unsupported file fragment: {path}#{fragment}")

    def check_link(self, source, target):
        """Validate repository links and return external URLs for reachability checks."""
        url = urlsplit(target)
        if not url.scheme and url.netloc:
            url = url._replace(scheme="https")
        path = unquote(url.path)
        fragment = unquote(url.fragment)
        if not url.scheme and not url.netloc:
            if path.startswith("/"):
                dest = path
            elif path:
                dest = posixpath.join(posixpath.dirname(source), path)
            else:
                dest = source
            self.check_target(dest, fragment)
            return None
        if url.scheme == "mailto" and url.path:
            return None
        if url.scheme not in {"https", "http"} or not url.hostname:
            raise ValueError("unsupported link scheme or missing host")
        if url.username or url.password:
            raise ValueError("links must not contain credentials")
        parts = path.strip("/").split("/")
        if (
            url.hostname == "github.com"
            and tuple(part.casefold() for part in parts[:2]) == REPOSITORY
            and self.check_github_reference(parts, fragment)
        ):
            return None
        return url._replace(fragment="").geturl()

    def check_github_reference(self, parts, fragment):
        """Resolve repository file, comparison and release refs from Git."""
        route = parts[2:3]
        if route in (["blob"], ["tree"]) and len(parts) >= 4:
            revision = self.revision(parts[3])
            self.check_target("/".join(parts[4:]), fragment, revision, parts[2])
            return True
        if route == ["compare"] and len(parts) == 4:
            refs = parts[3].split("...")
            if len(refs) != 2 or not all(refs):
                raise ValueError("invalid GitHub comparison")
            for ref in refs:
                self.revision(ref)
            return True
        if (
            route == ["releases"]
            and len(parts) >= 5
            and parts[3] in {"tag", "download"}
        ):
            self.revision(parts[4])
        return False


def check_documents(repository):
    errors = []
    external = set()
    count = 0
    docs = sorted(path for path in repository.files() if path.lower().endswith(".md"))
    for path in docs:
        for target in repository.document(path).links:
            count += 1
            try:
                url = repository.check_link(path, target)
                if url is not None:
                    external.add(url)
            except (ValueError, UnicodeError, subprocess.CalledProcessError) as error:
                errors.append(f"{path}: {target} — {error}")
    print(
        f"Checked {count} Markdown links in {len(docs)} tracked documents; {len(external)} distinct external targets."
    )
    return errors, external


def public_doc_url(url):
    """Only probe HTTPS origins used by public project and vendor documentation."""
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.username
            or parsed.password
            or parsed.port not in (None, 443)
        ):
            return False
    except ValueError:
        return False
    if parsed.hostname == "github.com":
        return parsed.path.strip("/").split("/")[0].casefold() == REPOSITORY[0]
    return parsed.hostname in PUBLIC_DOC_HOSTS


class NoRedirect(HTTPRedirectHandler):
    """Keep every request a credential-free HEAD to an approved public origin."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def head_status(url):
    opener = build_opener(ProxyHandler({}), NoRedirect())
    request = Request(
        url, method="HEAD", headers={"User-Agent": "Baremon documentation link check"}
    )
    for attempt in range(2):
        try:
            with opener.open(request, timeout=10) as response:
                return response.status, response.headers.get("Location")
        except HTTPError as error:
            status, location = error.code, error.headers.get("Location")
            error.close()
            if (status < 500 and status != 429) or attempt:
                return status, location
        except (URLError, TimeoutError):
            if attempt:
                return None, None
        time.sleep(1)
    return None, None


def probe_public_link(url):
    """Check availability without forwarding tokens or fetching response bodies."""
    if url == PRIVATE_REPORTING:
        return "restricted", "GitHub private reporting requires sign-in"
    if not public_doc_url(url):
        return "unverified", "outside public documentation origins"
    for _ in range(5):
        status, location = head_status(url)
        if status is not None and 200 <= status < 300:
            return "reachable", str(status)
        if status in (301, 302, 303, 307, 308) and location:
            dest = urljoin(url, location)
            parsed = urlsplit(dest)
            # A release download may redirect to a short-lived signed asset URL.
            # Confirm the public download route without fetching the archive.
            if (
                parsed.scheme == "https"
                and parsed.hostname in RELEASE_ASSET_HOSTS
                and "/releases/download/" in urlsplit(url).path
            ):
                return "reachable", "release asset redirect"
            if not public_doc_url(dest):
                return "unverified", "redirect outside public documentation origins"
            url = dest
            continue
        if (
            status is not None
            and 400 <= status < 500
            and status not in (401, 403, 405, 429)
        ):
            return "broken", str(status)
        return "unverified", str(
            status
        ) if status is not None else "network unavailable"
    return "unverified", "redirect limit"


def check_external_links(urls):
    errors = []
    counts = Counter()
    with ThreadPoolExecutor(max_workers=4) as pool:
        for url, (state, detail) in zip(
            sorted(urls), pool.map(probe_public_link, sorted(urls)), strict=True
        ):
            counts[state] += 1
            print(f"External {state}: {url} ({detail})")
            if state == "broken":
                errors.append(f"Broken external link: {url} ({detail})")
    print(
        "External targets:",
        ", ".join(f"{key}={value}" for key, value in sorted(counts.items())),
    )
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--external", action="store_true", help="Check public external URL reachability"
    )
    parser.add_argument(
        "--list-external", action="store_true", help="Print distinct external URLs"
    )
    args = parser.parse_args()
    errors, external = check_documents(Repository(ROOT))
    if args.list_external:
        for url in sorted(external):
            print(url)
    if args.external:
        errors.extend(check_external_links(external))
    if errors:
        for error in errors:
            print(error)
        raise SystemExit(1)
    print("Repository documentation link checks passed.")


if __name__ == "__main__":
    main()
