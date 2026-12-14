"""Render the v2 result objects with the same base validator as v1."""

import sys
from pathlib import Path

SQL = Path(__file__).resolve().parent / "sql"


def ingest_ddl():
    v1 = (SQL / "20-ingest-report-v1.sql").read_text(encoding="utf-8")
    _, validator, _ = v1.split("$$")
    template = (SQL / "50-ingest-report-v2.sql").read_text(encoding="utf-8")
    marker = "# Include the v1 validator and receipt writer here when rendering this procedure."
    if template.count(marker) != 1:
        raise ValueError("The versioned import procedure template has changed")
    return template.replace(marker, validator.strip())


def view_ddl():
    return (SQL / "60-results-v2.sql").read_text(encoding="utf-8")


if __name__ == "__main__":
    sys.stdout.write(ingest_ddl() + "\n" + view_ddl())
