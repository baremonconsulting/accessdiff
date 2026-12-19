"""Check build artifacts and synthetic reports for the public CI job."""

import argparse
import json
import os
import subprocess
import sys
import tarfile
import tomllib
import venv
import zipfile
from email.parser import BytesParser
from email.utils import getaddresses
from pathlib import Path
from tempfile import TemporaryDirectory

from jsonschema import Draft202012Validator
from packaging.requirements import Requirement
from referencing import Registry

from baremon_access_regression.starter import EXAMPLE_FILES

ROOT = Path(__file__).resolve().parents[1]
REPORT_EXAMPLES = ROOT / "examples/reports"

INSTALLED_IMPORT_CHECK = """
import importlib.resources
import importlib.util
import sys

from baremon_access_regression import evaluation, profiles, report_assembly, report_storage, runner, session, suite

assert "baremon_access_regression.cli" not in sys.modules
assert "examples.pilot" not in sys.modules
assert importlib.util.find_spec("baremon_access_regression.pilot") is None
assert importlib.util.find_spec("snowflake") is None
# The historical package name must remain absent from new installations.
assert importlib.util.find_spec("accessdiff") is None
assert importlib.resources.files("baremon_access_regression").joinpath("py.typed").is_file()
"""


def check_metadata(
    body: bytes, license_bodies: dict[str, bytes], project: dict
) -> None:
    metadata = BytesParser().parsebytes(body)
    expected = {
        "Name": project["name"],
        "Version": project["version"],
        "Summary": project["description"],
        "Description-Content-Type": "text/markdown",
        "Requires-Python": project["requires-python"],
        "License-Expression": project["license"],
    }
    for field, value in expected.items():
        if metadata[field] != value:
            raise ValueError(
                f"Distribution metadata differs from pyproject.toml: {field}"
            )
    if metadata.get_payload(decode=True) != (ROOT / project["readme"]).read_bytes():
        raise ValueError("Distribution description differs from README.md")
    maintainers = [
        (maintainer["name"], maintainer["email"])
        for maintainer in project["maintainers"]
    ]
    if getaddresses(metadata.get_all("Maintainer-email", [])) != maintainers:
        raise ValueError("Distribution maintainers differ from pyproject.toml")
    keywords = {keyword.strip() for keyword in metadata.get("Keywords", "").split(",")}
    if keywords != set(project["keywords"]):
        raise ValueError("Distribution keywords differ from pyproject.toml")
    if set(metadata.get_all("Classifier", [])) != set(project["classifiers"]):
        raise ValueError("Distribution classifiers differ from pyproject.toml")
    urls = dict(
        (label.strip(), url.strip())
        for label, url in (
            value.split(",", 1) for value in metadata.get_all("Project-URL", [])
        )
    )
    if urls != project["urls"]:
        raise ValueError("Distribution project URLs differ from pyproject.toml")
    if set(metadata.get_all("License-File", [])) != set(project["license-files"]):
        raise ValueError("Distribution metadata does not declare the license files")
    for name in project["license-files"]:
        if license_bodies[name] != (ROOT / name).read_bytes():
            raise ValueError(f"Distribution {name} differs from the repository file")
    extras = project["optional-dependencies"]
    expected_requirements = {
        Requirement(requirement) for requirement in project["dependencies"]
    } | {
        Requirement(f'{requirement}; extra == "{extra}"')
        for extra, requirements in extras.items()
        for requirement in requirements
    }
    if expected_requirements != {
        Requirement(requirement)
        for requirement in metadata.get_all("Requires-Dist", [])
    } or extras.keys() != set(metadata.get_all("Provides-Extra", [])):
        raise ValueError("Distribution dependencies differ from pyproject.toml")


def check_distributions(directory: Path) -> tuple[Path, Path, str]:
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
        license_dir = metadata_path.removesuffix("METADATA") + "licenses/"
        license_bodies = {
            name: archive.read(license_dir + name) for name in project["license-files"]
        }
        check_metadata(archive.read(metadata_path), license_bodies, project)
        archive.getinfo("baremon_access_regression/py.typed")
        resource_prefix = "baremon_access_regression/example_data/"
        bundled = {
            name.removeprefix(resource_prefix)
            for name in archive.namelist()
            if name.startswith(resource_prefix) and not name.endswith("/")
        }
        if bundled != set(EXAMPLE_FILES):
            raise ValueError("Unexpected bundled starter files in the wheel")
        for name in EXAMPLE_FILES:
            if (
                archive.read(resource_prefix + name)
                != (ROOT / "examples" / name).read_bytes()
            ):
                raise ValueError(f"Wheel starter file differs from its example: {name}")

    with tarfile.open(sdist) as archive:
        directory_name = sdist.name.removesuffix(".tar.gz")
        for name in EXAMPLE_FILES:
            resource = archive.extractfile(
                f"{directory_name}/src/baremon_access_regression/example_data/{name}"
            )
            if (
                resource is None
                or resource.read() != (ROOT / "examples" / name).read_bytes()
            ):
                raise ValueError(
                    f"Source starter file differs from its example: {name}"
                )
        archive.getmember(f"{directory_name}/src/baremon_access_regression/py.typed")
        archive.getmember(f"{directory_name}/examples/pilot.py")
        expected_ci_files = {
            ".github/dependabot.yml",
            ".github/actions/lab-setup/action.yml",
            ".github/scripts/setup-release.sh",
            ".github/workflows/public-checks.yml",
            ".github/workflows/offline-streamlit.yml",
            ".github/workflows/snowflake-reference-checks.yml",
            ".github/workflows/lab-lifecycle.yml",
            ".github/workflows/lab-phase.yml",
        }
        bundled_ci_files = {
            member.name.removeprefix(f"{directory_name}/")
            for member in archive.getmembers()
            if member.isfile() and member.name.startswith(f"{directory_name}/.github/")
        }
        if bundled_ci_files != expected_ci_files:
            raise ValueError(
                "Unexpected repository-only files in the source distribution"
            )
        if f"{directory_name}/tests/test_streamlit_deployment.py" in archive.getnames():
            raise ValueError("Maintainer deployment tests in the source distribution")
        for name in (
            "docs/run-report-v1.schema.json",
            "docs/run-report-v2.schema.json",
            "docs/media/masking-regression-v0.1.0.png",
            "docs/trusted-snowflake-ci.md",
            "docs/ci-supply-chain.md",
            *sorted(expected_ci_files),
            "action.yml",
            "tests/check_complexity.py",
            "tests/test_init_command.py",
            "tests/check_dependency_bounds.py",
            "tests/requirements-reference-min.in",
            "tests/requirements-reference-min.txt",
            "tests/requirements-reference-max.in",
            "tests/requirements-reference-max.txt",
            "tests/requirements-connector-min.in",
            "tests/requirements-connector-min.txt",
            "tests/requirements-connector-max.in",
            "tests/requirements-connector-max.txt",
            "tests/requirements-build.in",
            "tests/requirements-build.txt",
            "tests/requirements-quality.in",
            "tests/requirements-quality.txt",
            "tests/requirements-docs.in",
            "tests/requirements-docs.txt",
            "tests/docs/check_links.py",
            "tests/docs/test_check_links.py",
            "tests/requirements-reference.txt",
            "tests/requirements-snowflake.txt",
            "tests/requirements-snowflake-cli.in",
            "tests/requirements-snowflake-cli.txt",
            "examples/streamlit/.python-version",
            "examples/streamlit/requirements.in",
            "examples/streamlit/requirements.txt",
            "docs/migration.md",
            "examples/lab/config.example.toml",
            "docs/quickstart.md",
            "docs/release-qualification.md",
            "docs/aggregate-expectations-design.md",
            "examples/connections.toml",
            "examples/quickstart/setup.sql",
            "examples/quickstart/items.yaml",
            "examples/quickstart/items.sql",
            "examples/results/report_v2.py",
            "examples/results/sql/50-ingest-report-v2.sql",
            "examples/results/sql/60-results-v2.sql",
            "examples/reports/contract.py",
            "examples/reports/README.md",
            "examples/streamlit/environment.yml",
            "examples/streamlit/snowflake_app.py",
            "examples/streamlit/stored_runs.py",
            "snowflake.yml",
            "snowflake_app.py",
            "tests/local_result_store.py",
            "tests/streamlit/test_stored_app.py",
            "tests/test_compare.py",
            "tests/test_diff_command.py",
            "tests/test_junit_command.py",
            "tests/test_report_pipeline.py",
            "tests/test_report_commands.py",
            *(
                path.relative_to(ROOT).as_posix()
                for path in sorted(REPORT_EXAMPLES.rglob("*.json"))
            ),
        ):
            with archive.extractfile(f"{directory_name}/{name}") as bundled:
                if bundled.read() != (ROOT / name).read_bytes():
                    raise ValueError(
                        f"{name} in the source distribution differs from the checkout"
                    )
        license_bodies = {}
        for name in project["license-files"]:
            with archive.extractfile(f"{directory_name}/{name}") as license_file:
                license_bodies[name] = license_file.read()
        with archive.extractfile(f"{directory_name}/PKG-INFO") as metadata:
            check_metadata(metadata.read(), license_bodies, project)

    print(
        f"Verified metadata, license files and types in {wheel.name} and {sdist.name}"
    )
    return wheel, sdist, project["version"]


def write_reference_profiles(path: Path) -> None:
    example = tomllib.loads(
        (ROOT / "examples/profiles.toml").read_text(encoding="utf-8")
    )
    service = example["profiles"]["service"]
    profiles = {
        "a_service": service,
        "a_agent": example["profiles"]["service_agent"],
        "b_service": {**service, "user": "EXAMPLE_OTHER_SERVICE"},
    }
    sections = [
        f"[profiles.{name}]\n"
        + "\n".join(f"{key} = {json.dumps(value)}" for key, value in profile.items())
        for name, profile in profiles.items()
    ]
    path.write_text("\n\n".join(sections), encoding="utf-8")


def check_installed_cli(
    artifact: Path,
    wheelhouse: Path,
    version: str,
    reference_lock: Path = ROOT / "tests/requirements-reference.txt",
) -> None:
    with TemporaryDirectory(prefix="baremon-access-regression-install-") as directory:
        env = Path(directory)
        process_env = os.environ.copy()
        process_env.pop("PYTHONPATH", None)
        process_env.pop("PYTHONHOME", None)
        venv.EnvBuilder(with_pip=True).create(env)
        scripts = env / ("Scripts" if os.name == "nt" else "bin")
        suffix = ".exe" if os.name == "nt" else ""
        python = scripts / f"python{suffix}"
        cli = scripts / f"baremon-access-regression{suffix}"
        profiles_path = env / "reference-profiles.toml"
        junit_report = REPORT_EXAMPLES / "v2/pass.json"
        console_xml = env / "console-junit.xml"
        module_xml = env / "module-junit.xml"
        generated = env / "starter"
        write_reference_profiles(profiles_path)
        validate = [
            "validate",
            ROOT / "examples/reference/expectations-v2.yaml",
            "--profiles",
            profiles_path,
        ]
        requirements = ["-r", reference_lock]
        if artifact.name.endswith(".tar.gz"):
            requirements.extend(["-r", ROOT / "tests/requirements-build.txt"])
        for command in (
            [
                python,
                "-m",
                "pip",
                "install",
                "--no-index",
                "--find-links",
                wheelhouse,
                "--only-binary=:all:",
                "--require-hashes",
                *requirements,
            ],
            [
                python,
                "-m",
                "pip",
                "install",
                "--no-index",
                "--no-build-isolation",
                "--check-build-dependencies",
                "--no-deps",
                artifact,
            ],
            [python, "-m", "pip", "check"],
            [cli, "check-profiles", ROOT / "examples/profiles.toml"],
            [cli, "init", generated],
            [
                cli,
                "validate",
                generated / "quickstart/items.yaml",
                "--profiles",
                generated / "profiles.toml",
                "--connections",
                generated / "connections.toml",
            ],
            [cli, *validate],
            [python, "-m", "baremon_access_regression", *validate],
            [cli, "test", "--help"],
            [cli, "merge", "--help"],
            [cli, "junit", "--help"],
            [cli, "store", "--help"],
            [python, "-m", "baremon_access_regression", "merge", "--help"],
            [python, "-m", "baremon_access_regression", "junit", "--help"],
            [cli, "junit", junit_report, "--output", console_xml],
            [
                python,
                "-m",
                "baremon_access_regression",
                "junit",
                junit_report,
                "--output",
                module_xml,
            ],
            [python, "-m", "baremon_access_regression", "store", "--help"],
            [python, "-c", INSTALLED_IMPORT_CHECK],
            *(
                [
                    python,
                    "-m",
                    "unittest",
                    "discover",
                    "-s",
                    ROOT / "tests",
                    "-p",
                    pattern,
                ]
                for pattern in (
                    "test_suite_command.py",
                    "test_report_pipeline.py",
                    "test_diff_command.py",
                    "test_junit_command.py",
                    "test_init_command.py",
                )
            ),
        ):
            subprocess.run(command, cwd=env, env=process_env, check=True)
        for name in EXAMPLE_FILES:
            if (generated / name).read_bytes() != (
                ROOT / "examples" / name
            ).read_bytes():
                raise ValueError(
                    f"Exported starter file differs from its example: {name}"
                )
        for report_name, expected in (
            ("pass.json", 0),
            ("mask-loss.json", 1),
            ("error.json", 2),
        ):
            result = subprocess.run(
                [
                    cli,
                    "diff",
                    generated / "reports/v2/pass.json",
                    generated / "reports/v2" / report_name,
                ],
                cwd=env,
                env=process_env,
                check=False,
            )
            if result.returncode != expected:
                raise ValueError(
                    f"Unexpected starter comparison exit status: {report_name}"
                )
        print("Verified installed starter files and offline comparisons")
        if console_xml.read_bytes() != module_xml.read_bytes():
            raise ValueError("Installed CLI entry points produced different JUnit XML")
        for command in (
            [cli, "--version"],
            [python, "-m", "baremon_access_regression", "--version"],
        ):
            output = subprocess.check_output(
                command, cwd=env, env=process_env, text=True
            )
            if output.strip() != f"baremon-access-regression {version}":
                raise ValueError(f"{artifact.name} CLI version differs from metadata")
    print(f"Verified fresh installation of {artifact.name}")


def check_installations(
    wheel: Path,
    sdist: Path,
    version: str,
    reference_lock: Path = ROOT / "tests/requirements-reference.txt",
) -> None:
    with TemporaryDirectory(
        prefix="baremon-access-regression-dependencies-"
    ) as directory:
        wheelhouse = Path(directory)
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "download",
                "--only-binary=:all:",
                "--require-hashes",
                "--dest",
                wheelhouse,
                "-r",
                reference_lock,
                "-r",
                "tests/requirements-build.txt",
            ],
            cwd=ROOT,
            check=True,
        )
        for artifact in (wheel, sdist):
            check_installed_cli(artifact, wheelhouse, version, reference_lock)


def report_validator(version: int) -> Draft202012Validator:
    schema = json.loads(
        (ROOT / f"docs/run-report-v{version}.schema.json").read_text(encoding="utf-8")
    )
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(
        schema, registry=Registry(), format_checker=Draft202012Validator.FORMAT_CHECKER
    )


def check_report_examples() -> None:
    for version, directory in ((1, REPORT_EXAMPLES), (2, REPORT_EXAMPLES / "v2")):
        validator = report_validator(version)
        paths = sorted(directory.glob("*.json"))
        if not paths:
            raise ValueError(f"No synthetic V{version} run report examples found")
        for path in paths:
            report = json.loads(path.read_text(encoding="utf-8"))
            error = next(validator.iter_errors(report), None)
            if error is not None:
                raise ValueError(
                    f"{path.name} fails the V{version} schema at {error.json_path} ({error.validator})"
                )
        print(f"Verified {len(paths)} synthetic reports against the V{version} schema")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dist_dir", type=Path)
    parser.add_argument(
        "--reference-lock",
        type=Path,
        default=ROOT / "tests/requirements-reference.txt",
        help="Hash-locked base dependency file for fresh installation checks",
    )
    args = parser.parse_args()
    check_report_examples()
    wheel, sdist, version = check_distributions(args.dist_dir.resolve())
    check_installations(wheel, sdist, version, args.reference_lock.resolve())
