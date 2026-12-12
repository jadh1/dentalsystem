"""Read-only dependency-license audit (SD-6 / E8).

Why this exists: the backend half of this audit had previously only ever
been run as an ephemeral, uncommitted ``uvx pip-licenses`` invocation
(see the master reconciliation ledger) — real findings, but not a
repeatable artifact. This script makes the same scan durable and
re-runnable, and flags copyleft / weak-copyleft licenses the same way
the frontend counterpart (``frontend/scripts/audit-licenses.mjs``) does,
so both halves of the audit use one shared classification.

This is purely a read-only report. It never modifies ``pyproject.toml``
or ``uv.lock``, and license classification here is engineering input
only — final legal sign-off on any flagged package remains a product-
owner decision, not something this script or its output approves.

Deliberately invoked via an ephemeral ``uvx`` tool run against this
project's own interpreter, exactly as the original ad hoc scan was —
confirmed this touches neither ``pyproject.toml`` nor ``uv.lock``.
``pip-licenses`` is intentionally *not* added as a project dependency;
that would be a heavier, less reversible change than this audit needs.

Usage::

    cd backend && uv run python scripts/audit_licenses.py
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys

# Matches license identifiers carrying a copyleft or weak-copyleft
# obligation (file-level disclosure, source-sharing, or network-use
# clauses) — the same families the SPDX catalog groups under those
# terms. A package may legitimately dual-license with a permissive
# option (e.g. "BSD-3-Clause OR GPL-2.0"); this flags it for a human
# to confirm which election applies, it does not assume the worst one.
_COPYLEFT_RE = re.compile(
    r"(^|[^A-Za-z])(GPL|LGPL|AGPL|MPL|EPL|CDDL|CPL|OSL|EUPL|SSPL)", re.IGNORECASE
)


def main() -> int:
    uvx = shutil.which("uvx")
    if uvx is None:
        print(
            "uvx not found on PATH — install uv (https://docs.astral.sh/uv/) to run this audit.",
            file=sys.stderr,
        )
        return 1

    try:
        raw = subprocess.run(
            [uvx, "pip-licenses", "--python", sys.executable, "--format=json", "--with-urls"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except subprocess.CalledProcessError as exc:
        print(f"pip-licenses failed: {exc.stderr}", file=sys.stderr)
        return 1

    packages = json.loads(raw)
    flagged = [p for p in packages if _COPYLEFT_RE.search(p.get("License", ""))]

    print(f"Total packages scanned: {len(packages)}")
    print(f"Copyleft / weak-copyleft flagged: {len(flagged)}")
    for pkg in sorted(flagged, key=lambda p: p["Name"].lower()):
        print(f" - {pkg['Name']}@{pkg['Version']} | {pkg['License']}")

    if flagged:
        print(
            "\nEngineering read: library use (no modification, no static "
            "linking) is the normal case for these. Sign-off on whether "
            "that holds for this deployment is a legal/product-owner "
            "decision, not an engineering self-approval."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
