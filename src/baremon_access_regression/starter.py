"""Export the bundled synthetic starter files into a new local directory."""

from contextlib import suppress
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory

EXAMPLE_FILES = (
    "profiles.toml",
    "connections.toml",
    "quickstart/items.yaml",
    "quickstart/items.sql",
    "quickstart/setup.sql",
    "reports/error.json",
    "reports/fail.json",
    "reports/incomparable.json",
    "reports/incomplete.json",
    "reports/pass.json",
    "reports/v2/error.json",
    "reports/v2/fail.json",
    "reports/v2/incomparable.json",
    "reports/v2/incomplete.json",
    "reports/v2/mask-loss.json",
    "reports/v2/pass.json",
)


def create_examples(destination: Path) -> None:
    """Publish the complete starter directory without overwriting an existing path."""
    resources = files("baremon_access_regression").joinpath("example_data")
    with TemporaryDirectory(
        prefix=".baremon-examples-", dir=destination.parent
    ) as temporary:
        staged = Path(temporary) / "examples"
        staged.mkdir(mode=0o700)
        for name in EXAMPLE_FILES:
            path = staged / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(resources.joinpath(*name.split("/")).read_bytes())

        # Reserve the destination before replacing the empty reservation with
        # the completed directory. Existing files or directories are untouched.
        destination.mkdir(mode=0o700)
        try:
            staged.replace(destination)
        except (OSError, KeyboardInterrupt):
            with suppress(OSError):
                destination.rmdir()
            raise
