#!/usr/bin/env python3
"""Blocking wrapper around `pip-audit` (SB-4).

Runs `pip-audit`, then fails CI unless every reported finding is an
explicitly named, dated exception below. A brand-new vulnerability in any
other package fails the build; so does one of these two exceptions still
showing up after its own review date has passed — this is not a blanket
suppression of the whole job, only these two specific identifiers get a
pass, and only until the date on their own exception card runs out.

Adding an exception here without a matching ADR exception card is not
permitted by policy (CLAUDE.md § Dependency vulnerability management) —
this script's allowlist is a mechanical mirror of what the ADRs already
decided, not a place to make that decision.
"""

from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys

# package name (pip-audit's own "name" field, lowercase) -> accepted finding IDs
ACCEPTED_EXCEPTIONS: dict[str, dict] = {
    "ecdsa": {
        "ids": {"PYSEC-2026-1325"},
        "expires": "2027-03-13",
        "card": "docs/adr/0053-ecdsa-python-jose-vulnerability-exception.md",
    },
    "python-jose": {
        "ids": {"PYSEC-2026-4298", "CVE-2026-85394"},
        "expires": "2027-03-13",
        "card": "docs/adr/0053-ecdsa-python-jose-vulnerability-exception.md",
    },
}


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
                expires = dt.date.fromisoformat(exception["expires"])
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
