#!/usr/bin/env python3
"""Blocking wrapper around `pip-audit` (SB-4).

Runs `pip-audit`, then fails CI unless every reported finding is an
explicitly named, dated exception below. A brand-new vulnerability in any
other package fails the build; so does one of these two exceptions still
showing up after its own review date has passed — this is not a blanket
suppression of the whole job, only these two specific identifiers get a
pass, and only until the date on their own exception card runs out.

The expiration date is NOT hardcoded here — it's parsed from the ADR card
itself (`_review_date_from_adr`) at run time. Writing the date as a second
literal in this file would let it drift silently from the ADR's own
"Review date: ..." line the moment someone updates one but not the other;
reading it from the ADR makes the ADR the single source of truth, and
editing the ADR's date is enough to change the enforced date.

Adding an exception here without a matching ADR exception card is not
permitted by policy (CLAUDE.md § Dependency vulnerability management) —
this script's allowlist is a mechanical mirror of what the ADRs already
decided, not a place to make that decision.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
import sys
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


# package name (pip-audit's own "name" field, lowercase) -> accepted finding IDs
#
# Intentionally empty, 2026-12-13: the only two entries this ever held
# (ecdsa, python-jose, both under ADR 0053) were retired by migrating off
# `python-jose` to `PyJWT` — the durable fix ADR 0053 itself scoped as a
# follow-up rather than bundling into the exception. `ecdsa` was never a
# direct dependency; it was pulled in solely by `python-jose[cryptography]`
# and is gone from `uv.lock` now that package is. See ADR 0053's
# "Resolved" update for the full closure record. Add a new entry here only
# alongside a matching ADR exception card (policy, see module docstring).
ACCEPTED_EXCEPTIONS: dict[str, dict] = {}


def main() -> int:
    proc = subprocess.run(
        ["pip-audit", "--format", "json"],
        capture_output=True,
        text=True,
    )
    if proc.returncode == 0:
        print("pip-audit: no findings.")
        return 0

    try:
        report = json.loads(proc.stdout)
    except json.JSONDecodeError:
        print("pip-audit produced non-JSON output; failing closed.", file=sys.stderr)
        print(proc.stdout, file=sys.stderr)
        print(proc.stderr, file=sys.stderr)
        return 1

    today = dt.date.today()
    blocking: list[str] = []
    accepted: list[str] = []

    for dep in report.get("dependencies", []):
        name = dep.get("name", "").lower()
        for vuln in dep.get("vulns", []):
            vid = vuln.get("id", "")
            exception = ACCEPTED_EXCEPTIONS.get(name)
            if exception and vid in exception["ids"]:
                expires = _review_date_from_adr(exception["card"])
                if today <= expires:
                    accepted.append(f"{name} {vid} (accepted until {expires}, {exception['card']})")
                    continue
                blocking.append(
                    f"{name} {vid} — EXCEPTION EXPIRED {expires}, re-review {exception['card']}"
                )
            else:
                blocking.append(f"{name} {vid} — no exception on record")

    for line in accepted:
        print(f"ACCEPTED: {line}")
    for line in blocking:
        print(f"BLOCKING: {line}", file=sys.stderr)

    if blocking:
        print(
            f"\n{len(blocking)} finding(s) have no current exception — failing the build.",
            file=sys.stderr,
        )
        return 1

    print(f"\n{len(accepted)} finding(s), all covered by a current, dated exception.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
