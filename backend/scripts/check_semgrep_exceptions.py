#!/usr/bin/env python3
"""Blocking wrapper around the `semgrep` CI job's own SARIF output (QA
governance mandate, 2026-12-24).

Reads the `semgrep.sarif` the CI job already generates (one semgrep
invocation, not two — this script never shells out to semgrep itself),
then fails CI unless every finding exactly matches an explicitly named,
dated exception below. A brand-new finding — a new rule firing, a new
file, or an existing rule firing at a different line — fails the build;
so does any one of these exceptions still being reported after its own
review date has passed.

Keyed by `(rule_id, path, line)`, not just `(rule_id, path)`: if the
flagged line shifts (the surrounding code changed), the exact match
breaks and the shifted finding reports as unapproved — forcing a human
to look again and consciously move the baseline entry, rather than an
edit near a known-false-positive silently keeping its old pass forever.
This is a deliberate safety property, not fragility to work around.

Every entry's justification is the full investigation in
`docs/adr/0058-semgrep-baseline-false-positives.md` — this script's
ACCEPTED_EXCEPTIONS is a mechanical mirror of what that ADR already
investigated line-by-line, not a place to make a new judgment call.
Adding an entry here without a matching, independently-verified
investigation in that ADR is not permitted by policy (same convention
as check_pip_audit_exceptions.py's module docstring).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ADR_CARD = "docs/adr/0058-semgrep-baseline-false-positives.md"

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


# (rule_id, path, line) -> one-line reason. Every entry independently
# re-verified by reading the actual flagged code on 2026-12-24 (not
# carried forward from the original 2026-12-18 baseline unverified) —
# full trace for each in the ADR card above.
ACCEPTED_EXCEPTIONS: dict[tuple[str, str, int], str] = {
    (
        "python.flask.security.audit.directly-returned-format-string.directly-returned-format-string",
        "backend/app/core/auth/router.py",
        156,
    ): 'rate-limit cache-key helper (f"refresh:{sub}") — never rendered as an HTTP response; '
    "this is a Flask-specific rule firing on FastAPI code with no matching sink",
    (
        "python.lang.security.audit.logging.logger-credential-leak.python-logger-credential-disclosure",
        "backend/app/core/auth/router.py",
        858,
    ): "logs only a bool (eligible=%s), never the requested email/token",
    (
        "python.lang.security.audit.logging.logger-credential-leak.python-logger-credential-disclosure",
        "backend/app/core/auth/router.py",
        933,
    ): "logs only a user UUID, never a password/token",
    (
        "python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text",
        "backend/app/core/utils/currency.py",
        300,
    ): "query string built from a hardcoded module-level table list (_FINANCIAL_ACTIVITY_TABLES), "
    "never from caller input; :org_id is a real bound parameter",
    (
        "python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text",
        "backend/app/modules/agenda/models.py",
        186,
    ): "text(_ACTIVE_STATUS_WHERE) — a module-level hardcoded constant used in a migration-time "
    "ExcludeConstraint, not a runtime query built from request input",
    (
        "python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text",
        "backend/app/modules/agenda/models.py",
        202,
    ): "same constant as line 186, with a hardcoded literal suffix appended",
    (
        "python.lang.security.use-defused-xml.use-defused-xml",
        "backend/app/modules/nav_online/services/nav_client.py",
        15,
    ): "xml.sax.saxutils.escape only escapes text for safe XML *generation* — it never parses "
    "untrusted XML, so the XXE rule this targets does not apply",
    (
        "python.lang.security.use-defused-xml.use-defused-xml",
        "backend/app/modules/nav_online/services/xml_builder.py",
        25,
    ): "same escape-not-parse false positive as nav_client.py:15",
    (
        "python.lang.security.use-defused-xml.use-defused-xml",
        "backend/app/modules/sdi_it/services/xml_builder.py",
        27,
    ): "same escape-not-parse false positive as nav_client.py:15",
    (
        "python.lang.security.use-defused-xml.use-defused-xml",
        "backend/app/modules/sistema_ts/services/xml_builder.py",
        18,
    ): "same escape-not-parse false positive as nav_client.py:15",
    (
        "python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text",
        "backend/app/modules/treatment_plan/service.py",
        1781,
    ): "base_sql/order_by are selected from a closed if/elif chain of 5 hardcoded literals keyed "
    "on `tab`, itself allowlist-checked (400) by the router before this runs — see "
    "docs/technical/qa-semgrep-baseline-investigation.md",
    (
        "python.sqlalchemy.security.audit.avoid-sqlalchemy-text.avoid-sqlalchemy-text",
        "backend/app/modules/treatment_plan/service.py",
        1790,
    ): "same hardcoded-literal-selection false positive as line 1781",
}


def _findings_from_sarif(sarif_path: Path) -> list[tuple[str, str, int]]:
    """(rule_id, path, line) for every result in a semgrep SARIF file.

    Raises if the file is missing, unparseable, or structurally not a
    SARIF run — a scanner infrastructure failure (semgrep crashed before
    writing a real report) must never be silently treated as "zero
    findings, scan passed" (governance mandate §11's own "do not treat a
    scanner crash ... as a successful scan").
    """
    report = json.loads(sarif_path.read_text(encoding="utf-8"))
    runs = report["runs"]
    if not isinstance(runs, list) or not runs:
        raise ValueError(f"{sarif_path}: no 'runs' in SARIF report — scanner did not execute")
    findings = []
    for result in runs[0].get("results", []):
        rule_id = result.get("ruleId", "")
        loc = result["locations"][0]["physicalLocation"]
        path = loc["artifactLocation"]["uri"]
        line = loc["region"]["startLine"]
        findings.append((rule_id, path, line))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sarif",
        default="semgrep.sarif",
        help="path to the semgrep SARIF report the CI job already generated",
    )
    args = parser.parse_args(argv)

    try:
        findings = _findings_from_sarif(Path(args.sarif))
    except (OSError, json.JSONDecodeError, KeyError, ValueError) as exc:
        print(f"Could not read semgrep SARIF report at {args.sarif}: {exc}", file=sys.stderr)
        print(
            "Failing closed — this is a scanner/infrastructure failure, not a clean scan.",
            file=sys.stderr,
        )
        return 1

    today = dt.date.today()
    expires = _review_date_from_adr(ADR_CARD)
    blocking: list[str] = []
    accepted: list[str] = []

    for rule_id, path, line in findings:
        key = (rule_id, path, line)
        reason = ACCEPTED_EXCEPTIONS.get(key)
        if reason is not None:
            if today <= expires:
                accepted.append(f"{path}:{line} {rule_id} — {reason}")
                continue
            blocking.append(
                f"{path}:{line} {rule_id} — EXCEPTION EXPIRED {expires}, re-review {ADR_CARD}"
            )
        else:
            blocking.append(f"{path}:{line} {rule_id} — no exception on record")

    for line in accepted:
        print(f"ACCEPTED: {line}")
    for line in blocking:
        print(f"BLOCKING: {line}", file=sys.stderr)

    if blocking:
        print(
            f"\n{len(blocking)} finding(s) have no current exception — failing the build.\n"
            f"To approve a genuine false positive, add it to ACCEPTED_EXCEPTIONS above alongside "
            f"an independently-verified trace in {ADR_CARD}. To fix a real finding, fix the code.",
            file=sys.stderr,
        )
        return 1

    print(f"\n{len(accepted)} finding(s), all covered by a current, dated exception.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
