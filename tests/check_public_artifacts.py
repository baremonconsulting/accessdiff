"""Check build artifacts and synthetic reports for the public CI job."""

import argparse
import json
import os
import subprocess
import tarfile
import tomllib
import venv
import zipfile
from email.parser import BytesParser
from pathlib import Path
from tempfile import TemporaryDirectory

from jsonschema import Draft202012Validator
from referencing import Registry

ROOT = Path(__file__).resolve().parents[1]


def check_metadata(body: bytes, license_body: bytes, project: dict) -> None:
    metadata = BytesParser().parsebytes(body)
    expected = {
        "Name": project["name"],
        "Version": project["version"],
        "Requires-Python": project["requires-python"],
        "License-Expression": project["license"],
    }
    for field, value in expected.items():
        if metadata[field] != value:
            raise ValueError(
                f"Distribution metadata differs from pyproject.toml: {field}"
            )
    if "LICENSE" not in metadata.get_all("License-File", []):
        raise ValueError("Distribution metadata does not declare LICENSE")
    if license_body != (ROOT / "LICENSE").read_bytes():
        raise ValueError("Distribution license differs from the repository license")


def check_distributions(directory: Path) -> Path:
    wheels = list(directory.glob("*.whl"))
    sdists = list(directory.glob("*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        raise ValueError(
            f"Expected one wheel and one source distribution in {directory}"
        )
    wheel, sdist = wheels[0], sdists[0]
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]

    with zipfile.ZipFile(wheel) as archive:
        (metadata_path,) = [
            path for path in archive.namelist() if path.endswith(".dist-info/METADATA")
        ]
        license_path = metadata_path.removesuffix("METADATA") + "licenses/LICENSE"
        check_metadata(archive.read(metadata_path), archive.read(license_path), project)

    with tarfile.open(sdist) as archive:
        directory_name = sdist.name.removesuffix(".tar.gz")
        with (
            archive.extractfile(f"{directory_name}/PKG-INFO") as metadata,
            archive.extractfile(f"{directory_name}/LICENSE") as license_file,
        ):
            check_metadata(metadata.read(), license_file.read(), project)

    print(f"Verified metadata and license in {wheel.name} and {sdist.name}")
    return wheel


def check_installed_cli(wheel: Path) -> None:
    with TemporaryDirectory(prefix="accessdiff-wheel-") as directory:
        env = Path(directory)
        venv.EnvBuilder(with_pip=True).create(env)
        scripts = env / ("Scripts" if os.name == "nt" else "bin")
        suffix = ".exe" if os.name == "nt" else ""
        python = scripts / f"python{suffix}"
        cli = scripts / f"accessdiff{suffix}"
        subprocess.run(
            [python, "-m", "pip", "install", "--no-index", "--no-deps", wheel],
            cwd=env,
            check=True,
        )
        subprocess.run([python, "-m", "pip", "check"], cwd=env, check=True)
        subprocess.run(
            [cli, "check-profiles", ROOT / "examples/profiles.toml"],
            cwd=env,
            check=True,
        )


def check_report_examples() -> None:
    schema = json.loads(
        (ROOT / "docs/run-report-v1.schema.json").read_text(encoding="utf-8")
    )
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, registry=Registry())
    examples = sorted((ROOT / "examples/reports").glob("*.json"))
    if not examples:
        raise ValueError("No synthetic run report examples found")
    for path in examples:
        report = json.loads(path.read_text(encoding="utf-8"))
        error = next(validator.iter_errors(report), None)
        if error is not None:
            raise ValueError(
                f"{path.name} fails the V1 schema at {error.json_path} ({error.validator})"
            )
    print(f"Verified {len(examples)} synthetic reports against the V1 schema")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dist_dir", type=Path)
    args = parser.parse_args()
    check_report_examples()
    check_installed_cli(check_distributions(args.dist_dir.resolve()))
