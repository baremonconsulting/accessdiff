"""Write versioned run summaries from allowlisted evidence."""

import json
import os
import re
import sys
from collections.abc import Set
from contextlib import suppress
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from tempfile import NamedTemporaryFile

LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
TOOL_REVISION = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
QUERY_ID = re.compile(
    r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE | re.ASCII
)

DEVIATION_MESSAGES = {
    "ROW_COUNT_MISMATCH": "row count differs",
    "TICKET_IDS_MISMATCH": "ticket IDs differ",
    "CONTACT_VALUE_MISMATCH": "contact values differ",
}


def complete_status(statuses: Set[str]) -> str:
    """Choose the top-level status of a nonempty set of terminal results."""
    return next(outcome for outcome in ("ERROR", "FAIL", "PASS") if outcome in statuses)


def query_id(value) -> str | None:
    if isinstance(value, str) and QUERY_ID.fullmatch(value):
        return value.lower()
    return None


@dataclass(frozen=True)
class CaseResult:
    status: str
    diagnostic: str | None = None
    agent_activated: bool | None = None
    query_id: str | None = None

    def summary(self, test_id, profile, *, include_query_ids: bool) -> dict:
        context = None
        if self.agent_activated is not None:
            context = {
                "verified": True,
                "secondary_roles_disabled": True,
                "agent_activated": self.agent_activated,
            }
        return {
            "test_id": test_id,
            "profile": profile,
            "status": self.status,
            "diagnostic": self.diagnostic,
            "context": context,
            "query_id": self.query_id if include_query_ids else None,
        }


class RunReport:
    def __init__(
        self,
        path,
        *,
        run_id,
        attempt,
        tool_revision,
        policy_revision,
        context_revision,
        include_query_ids,
    ):
        self.path = path
        self.run_id = run_id
        self.attempt = attempt
        self.tool_version: str | None
        try:
            self.tool_version = version("accessdiff")
        except PackageNotFoundError:
            self.tool_version = None
        self.tool_revision = tool_revision
        self.include_query_ids = include_query_ids
        self.revisions = {
            "data": None,
            "expectations": None,
            "baseline_policy": None,
            "policy": policy_revision,
            "context": context_revision,
        }
        self.selected_profile = None
        self.results: dict[tuple[str, str], CaseResult] = {}
        self.run_error = None
        self._written = False

    def plan(self, suite, selected):
        self.revisions.update(suite.revisions)
        self.results = {
            (case.id, case.profile): CaseResult("NOT_RUN") for case in suite.cases
        }
        if any(profile == selected for _, profile in self.results):
            self.selected_profile = selected

    def summary(self) -> dict:
        statuses = {result.status for result in self.results.values()}
        complete = (
            self.run_error is None and bool(statuses) and "NOT_RUN" not in statuses
        )
        status = "INCOMPLETE"
        if complete:
            status = complete_status(statuses)
        return {
            "schema_version": 1,
            "visibility": "internal" if self.include_query_ids else "sanitized",
            "run_id": self.run_id,
            "attempt": self.attempt,
            "tool": {"version": self.tool_version, "revision": self.tool_revision},
            "revisions": self.revisions,
            "required_profiles": sorted({profile for _, profile in self.results}),
            "selected_profile": self.selected_profile,
            "complete": complete,
            "status": status,
            "run_error": self.run_error,
            "results": [
                result.summary(*key, include_query_ids=self.include_query_ids)
                for key, result in self.results.items()
            ],
        }

    def write(self) -> bool:
        temporary = None
        try:
            with NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="\n",
                dir=self.path.parent,
                delete=False,
            ) as stream:
                temporary = Path(stream.name)
                json.dump(self.summary(), stream, ensure_ascii=True, indent=2)
                stream.write("\n")
            if self._written:
                temporary.replace(self.path)
            else:
                # Reserve the destination atomically without overwriting existing evidence.
                os.link(temporary, self.path)
                self._written = True
        except OSError:
            print("ERROR report — use a new writable report path", file=sys.stderr)
            return False
        finally:
            if temporary is not None:
                with suppress(OSError):
                    temporary.unlink(missing_ok=True)
        return True
