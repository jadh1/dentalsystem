#!/usr/bin/env python3
"""Generate the user-manual translation baseline (en/fr/ar migration).

Dentisflow's maintained user-manual locales are English, French and
Arabic (root CLAUDE.md "Code style" — the same set the UI's own i18n
uses). Spanish (``docs/user-manual/es/``) predates that policy, is
preserved for backward compatibility, and is no longer a mandatory
requirement for new or modified screens.

As of the cutover, essentially the entire pre-existing English corpus
has no French/Arabic counterpart yet — translating it all at once
would either take an unrealistic amount of one-shot effort or produce
shallow, unreliable translations. This script records that gap as an
explicit **baseline**: every (locale, relative path) pair that is a
*known, accepted* gap as of the migration date, read by
``check_docs_coverage.py`` so it can tell a pre-existing gap apart
from a *new* one (a page added or touched after the cutover with no
fr/ar counterpart) — the same "baseline so we don't regress further,
without pretending the backlog is already solved" shape the frontend
uses for ``PARTIAL_TRANSLATION_EXCEPTIONS`` (``frontend/tests/i18n/
locale-parity.test.ts``).

Usage::

    python backend/scripts/generate_i18n_baseline.py           # write the baseline
    python backend/scripts/generate_i18n_baseline.py --check   # exit 1 if stale

Re-run (without ``--check``) whenever a translation is added — the
file this script writes shrinks as fr/ar pages are backfilled. Never
hand-edit ``docs/user-manual/.i18n-baseline.json``; regenerate it.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
USER_MANUAL_ROOT = REPO_ROOT / "docs" / "user-manual"
BASELINE_PATH = USER_MANUAL_ROOT / ".i18n-baseline.json"

MANDATORY_LOCALES = ("fr", "ar")
SOURCE_LOCALE = "en"


def _relative_md_paths(locale_root: Path) -> set[str]:
    if not locale_root.is_dir():
        return set()
    return {p.relative_to(locale_root).as_posix() for p in locale_root.rglob("*.md")}


def compute_baseline() -> dict[str, list[str]]:
    en_files = _relative_md_paths(USER_MANUAL_ROOT / SOURCE_LOCALE)
    baseline: dict[str, list[str]] = {}
    for locale in MANDATORY_LOCALES:
        locale_files = _relative_md_paths(USER_MANUAL_ROOT / locale)
        missing = sorted(en_files - locale_files)
        baseline[locale] = missing
    return baseline


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit 1 if the written baseline would differ from what's on disk "
        "(i.e. a translation was added/removed but the baseline wasn't regenerated).",
    )
    args = parser.parse_args()

    computed = compute_baseline()
    payload = json.dumps(computed, indent=2, sort_keys=True) + "\n"

    if args.check:
        current = BASELINE_PATH.read_text(encoding="utf-8") if BASELINE_PATH.is_file() else ""
        if current != payload:
            print(
                "docs/user-manual/.i18n-baseline.json is stale — a fr/ar file was "
                "added or removed without regenerating it. Run:\n"
                "  python backend/scripts/generate_i18n_baseline.py",
                file=sys.stderr,
            )
            return 1
        print("i18n baseline is up to date.")
        return 0

    BASELINE_PATH.write_text(payload, encoding="utf-8")
    total = sum(len(v) for v in computed.values())
    print(
        f"Wrote {BASELINE_PATH.relative_to(REPO_ROOT)} — {total} known gap(s) across {len(MANDATORY_LOCALES)} locale(s)."
    )
    for locale, missing in computed.items():
        print(f"  {locale}: {len(missing)} missing")
    return 0


if __name__ == "__main__":
    sys.exit(main())
