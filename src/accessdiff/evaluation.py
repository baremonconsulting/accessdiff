"""Compare a v1 test result with its exact expected ticket values."""

from collections.abc import Mapping, Sequence


def deviation(
    rows: Sequence[Sequence[object]], contacts: Mapping[str, str]
) -> str | None:
    if len(rows) != len(contacts):
        return "ROW_COUNT_MISMATCH"
    observed = {}
    for ticket, contact in rows:
        if not isinstance(ticket, str) or ticket not in contacts or ticket in observed:
            return "TICKET_IDS_MISMATCH"
        observed[ticket] = contact
    if observed != contacts:
        return "CONTACT_VALUE_MISMATCH"
    return None
