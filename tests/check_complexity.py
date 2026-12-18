"""Enforce the package's complexity threshold and existing component ceilings."""

import ast
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src/baremon_access_regression"

# Existing cohesive validation and orchestration paths have explicit ceilings.
# Remove a ceiling when its function meets the configured threshold.
LEGACY_CEILINGS = {
    ("compare.py", "_read_outcome"): 11,
    ("compare.py", "_read_summary"): 22,
    ("compare.py", "_describe"): 11,
    ("evaluation.py", "typed_cell"): 11,
    ("report_assembly.py", "read_report"): 15,
    ("report_assembly.py", "assemble_profiles"): 13,
    ("runner.py", "run_case"): 11,
    ("runner.py", "run"): 14,
    ("suite.py", "load_suite"): 14,
}
COMPLEXITY_MESSAGE = re.compile(r"`([^`]+)` is too complex \((\d+) > (\d+)\)")


def main() -> int:
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    threshold = config["tool"]["ruff"]["lint"]["mccabe"]["max-complexity"]
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            str(PACKAGE),
            "--select",
            "C90",
            "--ignore-noqa",
            "--output-format",
            "json",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode not in (0, 1):
        print(result.stderr, file=sys.stderr, end="")
        return result.returncode

    failures = 0
    for finding in json.loads(result.stdout):
        match = COMPLEXITY_MESSAGE.fullmatch(finding["message"])
        if finding["code"] != "C901" or match is None:
            raise ValueError("Unexpected Ruff complexity diagnostic")
        name, score_text, limit_text = match.groups()
        if int(limit_text) != threshold:
            raise ValueError("Ruff complexity threshold differs from project policy")
        score = int(score_text)
        file = Path(finding["filename"]).resolve().relative_to(PACKAGE).as_posix()
        ceiling = threshold
        if (file, name) in LEGACY_CEILINGS:
            tree = ast.parse((PACKAGE / file).read_text(encoding="utf-8"))
            if any(
                isinstance(node, ast.FunctionDef)
                and node.name == name
                and node.lineno == finding["location"]["row"]
                for node in tree.body
            ):
                ceiling = LEGACY_CEILINGS[(file, name)]
        if score > ceiling:
            print(
                f"{file}:{name}: complexity {score} exceeds {ceiling}", file=sys.stderr
            )
            failures += 1
        else:
            print(f"{file}:{name}: complexity {score}, accepted ceiling {ceiling}")
    return int(failures > 0)


if __name__ == "__main__":
    raise SystemExit(main())
