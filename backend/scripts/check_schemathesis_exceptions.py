#!/usr/bin/env python3
"""Blocking wrapper around the Schemathesis JUnit report (QA/CI governance mandate, 2026-12-24).

api-contract.yml used to run Schemathesis and upload its report as an
artifact no one was required to look at — exit code 1 ("checks found
violations") was explicitly tolerated (`case "$status" in 0|1) ;;`), so a
real contract violation never failed a PR. This script converts that into
a real gate, mirroring the established pattern in
`check_pip_audit_exceptions.py`/`check_semgrep_exceptions.py`: every
finding must either be fixed, or be an explicitly named, dated exception
below with a matching ADR card. A finding with no exception on record
fails the build; so does an exception whose own card's review date has
passed.

Keyed by the HTTP operation (Schemathesis's own JUnit `testcase` name,
e.g. ``"POST /api/v1/copilot/provider-usage/refresh"``) — Schemathesis
shrinks to a different concrete example on every run, so there is no
stable finer-grained key (no file/line the way Semgrep/pip-audit have);
the operation itself is the right granularity for "has this endpoint's
contract been reviewed," which is what this gate actually decides.
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

_REVIEW_DATE_RE = re.compile(r"Review date:\s*(\d{4}-\d{2}-\d{2})")


def _review_date_from_adr(card: str) -> dt.date:
    """Parse the "Review date: YYYY-MM-DD" line out of the named ADR.

    Raises if the file is missing or the line can't be found — failing
    loudly here is correct: a card this script depends on for its own
    enforcement date must never silently fall back to "no expiration."
    """
    path = REPO_ROOT / card
    text = path.read_text(encoding="utf-8")
    match = _REVIEW_DATE_RE.search(text)
    if not match:
        raise ValueError(f"{card}: no 'Review date: YYYY-MM-DD' line found")
    return dt.date.fromisoformat(match.group(1))


# HTTP operation (Schemathesis's own JUnit testcase name) -> exception record.
#
# Empty as of 2026-12-24: the 5 findings from the baseline run (GitHub
# #384) were all genuine defects, not false positives, and were fixed
# directly rather than excepted — see CHANGELOG entries in copilot,
# schedules, notifications, and imaging_viewer for the per-finding
# writeups. Add an entry here only alongside a matching ADR exception
# card (same policy as the dependency-vulnerability exceptions in
# CLAUDE.md), for a finding that is confirmed not a real defect (e.g. a
# documented, intentional response Schemathesis can't be taught about any
# other way) — never to silently wave through a reachable bug.
ACCEPTED_EXCEPTIONS: dict[str, dict] = {
    # ADR 0059: all three are a deliberate, hand-written 503 guard naming
    # the exact missing optional env var (DENTISFLOW_VAPID_PRIVATE_KEY /
    # DENTISFLOW_RVG_WATCH_DIR) - not a crash, not an undocumented failure
    # mode. Landed on main after this PR's own original 5-finding baseline
    # was taken (all 5 of which were fixed directly, not excepted).
    "POST /api/v1/imaging_viewer/rvg/scan": {
        "card": "docs/adr/0059-schemathesis-service-unavailable-exceptions.md",
    },
    "GET /api/v1/notifications/push/staff-vapid-public-key": {
        "card": "docs/adr/0059-schemathesis-service-unavailable-exceptions.md",
    },
    "GET /api/v1/notifications/push/vapid-public-key": {
        "card": "docs/adr/0059-schemathesis-service-unavailable-exceptions.md",
    },
}


def _failing_operations(junit_path: Path) -> list[str]:
    tree = ET.parse(junit_path)
    root = tree.getroot()
    cases = root.findall(".//testcase")
    if not cases:
        raise ValueError(f"{junit_path}: no <testcase> elements — scanner did not execute")
    return [
        case.attrib["name"]
        for case in cases
        if case.find("failure") is not None or case.find("error") is not None
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--junit-xml",
        default="schemathesis-report.xml",
        help="Path to Schemathesis's JUnit XML report",
    )
    args = parser.parse_args(argv)

    try:
        operations = _failing_operations(Path(args.junit_xml))
    except (OSError, ET.ParseError, ValueError) as exc:
        print(f"Could not read Schemathesis report at {args.junit_xml}: {exc}", file=sys.stderr)
        return 1

    today = dt.date.today()
    blocking: list[str] = []
    accepted: list[str] = []

    for operation in operations:
        exception = ACCEPTED_EXCEPTIONS.get(operation)
        if exception:
            expires = _review_date_from_adr(exception["card"])
            if today <= expires:
                accepted.append(f"{operation} (accepted until {expires}, {exception['card']})")
                continue
            blocking.append(
                f"{operation} — EXCEPTION EXPIRED {expires}, re-review {exception['card']}"
            )
        else:
            blocking.append(f"{operation} — no exception on record")

    for line in accepted:
        print(f"ACCEPTED: {line}")
    for line in blocking:
        print(f"BLOCKING: {line}", file=sys.stderr)

    if blocking:
        print(
            f"\n{len(blocking)} contract violation(s) have no current exception — "
            "failing the build.",
            file=sys.stderr,
        )
        return 1

    print(f"\n{len(accepted)} finding(s), all covered by a current, dated exception.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
