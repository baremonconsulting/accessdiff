"""Project sanitized run summaries into JUnit XML."""

import os
from collections import Counter
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from xml.etree import ElementTree as ET

from baremon_access_regression.compare import ComparisonReport, RunStatus, read_report


def _render(report: ComparisonReport) -> ET.ElementTree:
    counts = Counter(outcome.status for outcome in report.outcomes.values())
    incomplete = report.status == "INCOMPLETE"
    totals = {
        "tests": str(len(report.outcomes) + int(incomplete)),
        "failures": str(counts["FAIL"]),
        "errors": str(counts["ERROR"] + int(incomplete)),
        "skipped": str(counts["NOT_RUN"]),
    }
    start, finish = report.started_at, report.finished_at
    if start is not None and finish is not None:
        elapsed = datetime.fromisoformat(finish) - datetime.fromisoformat(start)
        seconds = elapsed.days * 86400 + elapsed.seconds
        totals["time"] = f"{seconds}.{elapsed.microseconds:06d}"

    root = ET.Element("testsuites", totals)
    suite = ET.SubElement(root, "testsuite", totals, name="Baremon Access Regression")
    if start is not None:
        suite.set("timestamp", start)

    properties = ET.SubElement(suite, "properties")
    ET.SubElement(properties, "property", name="report_status", value=report.status)
    ET.SubElement(
        properties, "property", name="planned_tests", value=str(len(report.outcomes))
    )
    ET.SubElement(
        properties,
        "property",
        name="report_schema_version",
        value=str(report.schema_version),
    )

    for (profile, test_id), outcome in sorted(report.outcomes.items()):
        case = ET.SubElement(
            suite,
            "testcase",
            classname=f"baremon_access_regression.{profile}",
            name=test_id,
        )
        if outcome.status in ("FAIL", "ERROR"):
            # Validated FAIL and ERROR outcomes always carry a diagnostic.
            assert outcome.diagnostic is not None  # noqa: S101
            tag = "failure" if outcome.status == "FAIL" else "error"
            ET.SubElement(
                case, tag, type=outcome.diagnostic, message=outcome.diagnostic
            )
        elif outcome.status == "NOT_RUN":
            ET.SubElement(case, "skipped", message="NOT_RUN")

    if incomplete:
        # Skipped or absent tests alone may appear successful to a JUnit consumer.
        # The reserved testcase represents the overall incomplete run.
        case = ET.SubElement(
            suite, "testcase", classname="baremon_access_regression.run", name="__run__"
        )
        diagnostic = report.run_error or "INCOMPLETE"
        ET.SubElement(case, "error", type=diagnostic, message=diagnostic)

    ET.indent(root)
    return ET.ElementTree(root)


def write_junit(source: Path, destination: Path) -> RunStatus:
    """Validate a sanitized JSON report, then atomically write a new XML file."""
    report = read_report(source)
    tree = _render(report)
    temporary = None
    try:
        with NamedTemporaryFile(
            mode="wb", dir=destination.parent, delete=False
        ) as stream:
            temporary = Path(stream.name)
            tree.write(stream, encoding="utf-8", xml_declaration=True)
            stream.write(b"\n")
        os.link(temporary, destination)
    finally:
        if temporary is not None:
            with suppress(OSError):
                temporary.unlink(missing_ok=True)
    return report.status
