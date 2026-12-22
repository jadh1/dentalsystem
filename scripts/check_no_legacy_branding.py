#!/usr/bin/env python3
"""Fail CI on any unauthorized legacy-branding reference (plan §12).

Detects every legacy spelling variant of the old product name —
DentalPin, dentalpin, DENTALPIN, dental-pin, dental_pin, DENTAL_PIN — in
three passes: file content, filenames, and (implicitly, since content
scanning doesn't care about surrounding syntax) configuration keys. Any
hit not covered by the allowlist below fails the check.

Two kinds of exception exist, and they are not the same:

  A. Closed historical-archive directories/files — exempted at the
     directory/file level because, by this project's own convention,
     nothing in them is ever retroactively edited.
  B. Everything else — exempted per specific path (and, for files that
     are still actively edited, per specific line pattern), each with
     its own reason. No other directory gets a blanket pass.

Usage: python scripts/check_no_legacy_branding.py [--root PATH]
Exit code 0 = clean, 1 = unauthorized hits found (printed to stdout).
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

LEGACY_PATTERN = re.compile(r"DentalPin|dentalpin|DENTALPIN|dental-pin|dental_pin|DENTAL_PIN")

# --- A. Closed historical-archive directories/files ------------------
# The directory/file itself is the unit of exemption: these are
# append-only historical records by this project's own convention, not
# "active source directories" whose blanket exemption would risk hiding
# a genuinely new, unrelated reference.
HISTORICAL_DIR_PREFIXES = (
    "docs/adr/",
    "docs/superpowers/plans/",
    "docs/superpowers/specs/",
)
HISTORICAL_FILENAME_SUFFIXES = ("CHANGELOG.md",)
HISTORICAL_EXACT_FILES = (
    "docs/technical/audit-2026-07-03.md",
    # This rebranding project's own planning/investigation artifacts —
    # they quote the old name deliberately as evidentiary record, not
    # as current branding. Never retroactively "corrected."
    "docs/technical/BASE_SYSTEM_FINDINGS.md",
    "docs/technical/BASE_SYSTEM_FAILURE_REGISTER.md",
    "docs/technical/BASE_SYSTEM_PHASE2_FOUNDATION.md",
    "docs/technical/BASE_SYSTEM_REPAIR_PLAN.md",
    "docs/technical/BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md",
    "docs/technical/BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md",
    "docs/technical/EXISTING_SYSTEM_READINESS_REPORT.md",
    "docs/technical/DENTISFLOW_REBRANDING_AND_IDENTITY_MIGRATION_PLAN.md",
    # Quotes real email headers a completed test run actually produced
    # ("confirmed landed in Mailpit, From: DentalPin (local) ...",
    # §2/§35) — rewriting the quote would misrepresent what that test
    # proved. The config-snippet lines feeding that result are kept
    # alongside it for the same reason the surrounding BASE_SYSTEM_*
    # docs above are whole-file exempt, not line-scoped.
    "docs/technical/EMAIL_MAILPIT_TESTING_PREPARATION.md",
    # Same category as the BASE_SYSTEM_*/EXISTING_SYSTEM_READINESS_REPORT.md
    # exemptions above: a reconciliation/investigation report from this
    # project's own ongoing audit effort, quoting old commit messages,
    # container/volume names, and migration file names as evidentiary
    # record of what was actually found. Never retroactively "corrected".
    "docs/technical/DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md",
    "docs/technical/RECONCILIATION_PROGRESS_LEDGER.md",
    # Same category as the two reconciliation/ledger docs above: a dated
    # investigation record quoting the old branding as evidentiary fact
    # (Compose project/volume naming drift it found and tracked), not
    # current product copy. Never retroactively "corrected".
    "docs/technical/EXECUTION_LEDGER_12_PARTIALS.md",
)

# Alembic migration files that already shipped are never retroactively
# edited (same rule as CHANGELOG.md) — only the new mig_0005 (and any
# future migration) is current, forward-looking content.
HISTORICAL_PATH_REGEXES = (
    re.compile(r"/migrations/versions/(?!mig_0005)[^/]+\.py$"),
    re.compile(r"^backend/alembic/versions/"),
)

# --- B. Specific path exceptions, each with its own reason -----------
# (path, reason) — path is relative to repo root. A path here is exempt
# in full; where only certain lines of an actively-edited file need an
# exception, that's handled by LINE_EXCEPTIONS below instead.
PATH_EXCEPTIONS: dict[str, str] = {
    "scripts/check_no_legacy_branding.py": "this file names the patterns it searches for",
    "backend/app/modules/migration_import/migrations/versions/mig_0005_rename_dentalpin_columns.py": (
        "the whole point of this migration is renaming FROM "
        "dentalpin_table/dentalpin_id — the old name is the correct, "
        "historically-accurate value on the 'from' side of every "
        "op.alter_column call and the docstring describing it"
    ),
    "frontend/app/plugins/locale.client.ts": (
        "one-time browser-storage migration source key, scoped by "
        "LINE_EXCEPTIONS below, not a full-file exemption"
    ),
}

# (path, substring-of-line) — only lines containing this substring are
# exempt in the named file; every other line in that file is still
# scanned normally.
LINE_EXCEPTIONS: dict[str, tuple[str, ...]] = {
    "frontend/app/plugins/locale.client.ts": ("dentalpin:locale",),
    "backend/app/modules/verifactu/services/sistema_informatico.py": (
        "nombre_sistema",
        "nombre_razon",
    ),
    "backend/app/modules/nav_online/models.py": (
        "software_id",
        # Explanatory comment naming the old product name to document a
        # real, already-fixed regression (the rebrand's text substitution
        # briefly widened this fixed-width NAV placeholder past spec) —
        # rewriting the name out would make the comment unable to explain
        # what actually happened.
        "regression finding, Phase 1",
    ),
    # Explanatory comment deliberately naming the old domain to justify why
    # there is no new hardcoded default — editing the name out would make
    # the comment nonsensical, and inventing a new unconfirmed domain here
    # would violate the "do not assume a production domain" constraint.
    "frontend/nuxt.config.ts": ("docs.dentalpin.com, so an unconfigured",),
    # Illustrative curl instructions pointing at the upstream GitHub
    # location. Left as-is rather than inventing an unconfirmed new repo
    # URL — same "do not assume infrastructure that isn't registered yet"
    # principle as the domain comment above. Revisit once/if this
    # project's own repo location is confirmed.
    "docker-compose.prod.yml": ("raw.githubusercontent.com/dentalpin/dentalpin",),
    # Illustrative example FQDN in a Coolify-UI-configuration comment —
    # the actual value comes from the operator-set KUMA_FQDN env var,
    # not this hardcoded example.
    ".github/workflows/health.yml": ("status.dentalpin.com",),
    "monitoring/uptime-kuma.coolify.yml": ("status.dentalpin.com",),
    # Regulatory-submission identifier, duplicated from nav_online/models.py's
    # default — same compliance decision, not a branding change. See the
    # module-level exception above for the full reasoning.
    "backend/app/modules/nav_online/router.py": ("DENTALPIN-00000001",),
    "backend/app/modules/nav_online/frontend/components/NavOnlineSettingsPage.vue": (
        "DENTALPIN-00000001",
    ),
    "backend/app/modules/nav_online/services/nav_client.py": (
        "SOFTWARE_NAME",
        "support@dentalpin.com",
    ),
    # Describes the real upstream SaaS's own domain and operator — a
    # factual statement about who is NOT this project, not a branding
    # reference to correct.
    "backend/app/modules/verifactu/README.md": (
        "Managed SaaS at `dentalpin.com`",
        "VERIFACTU_SOFTWARE_NAME=DentalPin",
    ),
    # Hardcoded display text pairs directly with the unchanged
    # `nombre_sistema` regulatory default (xml_builder.py) — must match
    # what's actually being attested to AEAT, not a branding string.
    "backend/app/modules/verifactu/frontend/pages/settings/verifactu/producer.vue": (
        "Sistema: DentalPin",
    ),
    # Test assertion against the preserved `nombre_sistema` regulatory
    # default — must keep asserting "DentalPin" since that's what the
    # unchanged production code actually emits.
    "backend/tests/modules/verifactu/test_xml_builder.py": ('== ["DentalPin"]',),
    # Tests the preserved UID_DOMAIN constant (agenda/ics.py) — same
    # "real registered domain, not a branding string" reasoning.
    "backend/tests/test_appointment_ics.py": ("@dentalpin.com",),
    # Explanatory comments quoting the OLD value as before/after context
    # for why the new default/behavior exists — editing the quote out
    # would make the explanation nonsensical.
    "backend/app/config.py": ('"noreply@dentalpin.com" belonged',),
    "backend/app/core/email/service.py": ("default('DentalPin')``-style",),
    # Real registered domain used for RFC 5545 UID namespacing — a
    # separate domain-ownership decision, not a branding string (same
    # class as EMAIL_FROM_ADDRESS's own default).
    "backend/app/modules/agenda/ics.py": ('UID_DOMAIN = "dentalpin.com"',),
    # The regulatory `nombre_sistema` default itself and its two
    # hardcoded display echoes in the AEAT producer attestation
    # document — all three must match the actual unchanged value
    # submitted to AEAT, not a branding string.
    "backend/app/modules/verifactu/services/xml_builder.py": (
        'nombre_sistema: str = "DentalPin"',
    ),
    "backend/app/modules/verifactu/frontend/pages/settings/verifactu/producer.vue": (
        "Sistema: DentalPin",
        "denominado <strong>DentalPin</strong>",
    ),
    # The "Powered by DentalPin" footer credit + its dentalpin.com link —
    # explicitly E8-gated (commercial licensing), frozen pending the
    # actual licensor's sign-off on the new name too. See plan §8.4.
    "backend/templates/email/base.html": ("Powered by",),
    # Illustrative/functional links to the real upstream GitHub
    # repository — left pointing at the actual current location rather
    # than an unconfirmed new one, per the "do not assume infrastructure
    # that isn't registered yet" principle applied throughout this plan.
    "docs/features/recalls.md": ("github.com/dentalpin/dentalpin",),
    "docs/features/unified-patient-workflow.md": ("github.com/dentalpin/dentalpin",),
    "docs/technical/billing/permissions.md": ("github.com/dentalpin/dentalpin",),
    "docs/technical/creating-modules.md": ("github.com/dentalpin/dentalpin",),
    "docs/technical/ui-redesign-calm.md": ("github.com/dentalpin/dentalpin",),
    "docs/user-manual/en/operations.md": ("github.com/dentalpin/dentalpin",),
    "docs/user-manual/es/operations.md": ("github.com/dentalpin/dentalpin",),
    "docs/portal/.vitepress/config.ts": ("github.com/dentalpin/dentalpin",),
    "docs/portal/.vitepress/staleness.ts": ("github.com/dentalpin/dentalpin",),
    # Auto-generated catalog's rendering of the same authorship credit
    # AUTHORSHIP_LINE_MARKERS already exempts in its JSON source form
    # (module manifests' `"author"` field) — generate_catalogs.py
    # renders it as Markdown prose, which doesn't match that marker's
    # exact JSON-literal string.
    "docs/modules-catalog.md": ("**Author:** DentalPin Core Team",),
    # This workflow's own comment names the patterns the job below checks
    # for — same self-reference exemption as this script's own
    # PATH_EXCEPTIONS entry, just inside a YAML comment instead of Python.
    #
    # The docker image tags below name the actual current repo/compose
    # project ("dentalpin"), not the deprecated "DentalPin" product
    # brand — a literal-string collision, not a legacy-branding
    # reference.
    ".github/workflows/ci.yml": (
        "Fails on any unauthorized legacy-branding reference",
        "dentalpin-backend:ci",
        "dentalpin-frontend:ci",
    ),
    # Evidentiary quote of real docker inspect/logs output from a past
    # investigation — the container name is the actual repo/compose
    # project name, not the deprecated brand. Never retroactively edited.
    "CLAUDE.md": ("dentalpin-db_test-1",),
}

# Individual-contributor / team authorship credits — never rebranded,
# regardless of which file they appear in (module manifests today;
# any future file quoting the same credit).
AUTHORSHIP_LINE_MARKERS = (
    '"author": "DentalPin Core Team"',
    '"author": "DentalPin Contributors"',
)

# Historical licensor names recovered from git archaeology and quoted
# for evidentiary purposes in planning documents — not current branding.
EVIDENTIARY_QUOTE_FILES = (
    "docs/technical/DENTISFLOW_REBRANDING_AND_IDENTITY_MIGRATION_PLAN.md",
)

TEXT_EXTENSIONS = {
    ".py", ".ts", ".tsx", ".js", ".jsx", ".vue", ".md", ".yml", ".yaml",
    ".json", ".html", ".txt", ".toml", ".cfg", ".ini", ".sh", ".cron",
    ".svg",
}


def is_historical(rel_path: str) -> bool:
    if any(rel_path.startswith(p) for p in HISTORICAL_DIR_PREFIXES):
        return True
    if any(rel_path.endswith(s) for s in HISTORICAL_FILENAME_SUFFIXES):
        return True
    if rel_path in HISTORICAL_EXACT_FILES:
        return True
    if any(regex.search(rel_path) for regex in HISTORICAL_PATH_REGEXES):
        return True
    return False


def tracked_files(root: Path) -> list[str]:
    result = subprocess.run(
        ["git", "ls-files"], cwd=root, capture_output=True, text=True, check=True
    )
    return [line for line in result.stdout.splitlines() if line]


def check_filenames(files: list[str]) -> list[str]:
    findings = []
    for rel_path in files:
        if is_historical(rel_path) or rel_path in PATH_EXCEPTIONS:
            continue
        if LEGACY_PATTERN.search(Path(rel_path).name):
            findings.append(f"FILENAME: {rel_path}")
    return findings


def check_content(root: Path, files: list[str]) -> list[str]:
    findings = []
    for rel_path in files:
        if is_historical(rel_path):
            continue
        suffix = Path(rel_path).suffix
        if suffix not in TEXT_EXTENSIONS:
            continue
        full_path = root / rel_path
        try:
            text = full_path.read_text(encoding="utf-8", errors="strict")
        except (UnicodeDecodeError, OSError):
            continue

        if rel_path in PATH_EXCEPTIONS and not LINE_EXCEPTIONS.get(rel_path):
            continue  # whole-file exception with no finer-grained line list

        line_markers = LINE_EXCEPTIONS.get(rel_path, ())
        for lineno, line in enumerate(text.splitlines(), start=1):
            if not LEGACY_PATTERN.search(line):
                continue
            if any(marker in line for marker in line_markers):
                continue
            if any(marker in line for marker in AUTHORSHIP_LINE_MARKERS):
                continue
            if rel_path in EVIDENTIARY_QUOTE_FILES:
                continue
            findings.append(f"{rel_path}:{lineno}: {line.strip()[:120]}")
    return findings


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=".")
    args = parser.parse_args()
    root = Path(args.root).resolve()

    files = tracked_files(root)
    findings = check_filenames(files) + check_content(root, files)

    if findings:
        print(f"Found {len(findings)} unauthorized legacy-branding reference(s):\n")
        for f in findings:
            print(f"  {f}")
        print(
            "\nIf a hit above is legitimate (historical record, individual/team "
            "authorship credit, a regulatory-submission identifier, or an "
            "evidentiary quote), add it to the appropriate allowlist in "
            "scripts/check_no_legacy_branding.py with a one-line reason — "
            "never widen an existing directory-level exemption to cover it."
        )
        return 1

    print("No unauthorized legacy-branding references found.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
