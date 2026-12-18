"""Verify the installed dependency endpoints against the package metadata."""

import argparse
import tomllib
from importlib import import_module
from importlib.metadata import version
from pathlib import Path

from packaging.requirements import Requirement
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[1]


def check_bound(requirement: str, operator: str) -> None:
    dependency = Requirement(requirement)
    bounds = [
        spec.version for spec in dependency.specifier if spec.operator == operator
    ]
    if len(bounds) != 1:
        raise ValueError(f"{dependency.name} must declare one {operator} endpoint")
    actual = Version(version(dependency.name))
    expected = Version(bounds[0])
    if actual != expected or actual not in dependency.specifier:
        raise ValueError(
            f"{dependency.name} {actual} differs from the declared endpoint {expected}"
        )
    print(f"Verified {dependency.name} {actual} at the {operator} endpoint")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bound", choices=("min", "max"))
    parser.add_argument("--connector", action="store_true")
    args = parser.parse_args()
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]
    dependencies = list(project["dependencies"])
    if args.connector:
        dependencies.extend(project["optional-dependencies"]["snowflake"])
    operator = ">=" if args.bound == "min" else "<="
    for dependency in dependencies:
        check_bound(dependency, operator)
    if args.connector:
        connector = import_module("snowflake.connector")
        if not callable(connector.connect):
            raise ValueError("Snowflake connector connect entry point is unavailable")
        print("Verified offline connector import")


if __name__ == "__main__":
    main()
