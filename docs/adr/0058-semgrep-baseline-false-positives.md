# 0058 — Semgrep false-positive baseline, and converting the scan from report-only to blocking

- **Status:** accepted
- **Date:** 2026-12-24
- **Deciders:** Engineering (QA/CI governance mandate)
- **Tags:** security, ci, semgrep

## Context

`.github/workflows/ci.yml`'s `semgrep` job has run `p/python + p/typescript + p/security-audit +
p/secrets` on every PR/push since 2026-12-18, purely informational (no gate) — its own comment
cited a one-time baseline of 12 findings, all judged false positives on inspection, but never
re-verified since and never enforced.

Re-ran semgrep against `main` HEAD (`e65c98e9`) on 2026-12-24 as part of the broader QA/CI
governance mandate. Result: **still exactly 12 findings, same rules, same files, same lines** as
the original 2026-12-18 baseline — no drift. Each of the 12 was independently re-read at its exact
flagged line (not trusted from the old baseline's own prose) before being accepted below.

## Decision

Convert the `semgrep` CI job from report-only to blocking via a new wrapper,
`backend/scripts/check_semgrep_exceptions.py` (same shape as the existing, already-blocking
`check_pip_audit_exceptions.py`): run semgrep, then fail unless every reported finding exactly
matches an entry in `ACCEPTED_EXCEPTIONS`, keyed by `(rule_id, path, line)`. A finding whose line
has shifted (the surrounding code changed) no longer matches and must be re-reviewed, not silently
re-approved.

The 12 current findings, independently re-verified line-by-line:

| Rule | File:line | Why it's a false positive |
|---|---|---|
| `directly-returned-format-string` | `core/auth/router.py:156` | Rate-limit cache-key helper (`f"refresh:{sub}"`); never rendered as an HTTP response. The rule is Flask-specific and this is FastAPI — no matching sink exists. |
| `logger-credential-leak` | `core/auth/router.py:858` | `logger.info("Password reset requested (eligible=%s)", eligible)` — logs only a bool, never the requested email/token. |
| `logger-credential-leak` | `core/auth/router.py:933` | `logger.info("Password reset completed for user %s", user.id)` — logs a UUID, never a password/token. |
| `avoid-sqlalchemy-text` | `core/utils/currency.py:300` | Query string built from `_FINANCIAL_ACTIVITY_TABLES`, a hardcoded module-level tuple — never from caller input. `:org_id` is a real bound parameter. |
| `avoid-sqlalchemy-text` | `agenda/models.py:186` | `text(_ACTIVE_STATUS_WHERE)` — a hardcoded module-level constant used in a migration-time `ExcludeConstraint`, not a runtime query. |
| `avoid-sqlalchemy-text` | `agenda/models.py:202` | Same constant as above, with a hardcoded literal suffix appended. |
| `use-defused-xml` (×4) | `nav_online/services/nav_client.py:15`, `nav_online/services/xml_builder.py:25`, `sdi_it/services/xml_builder.py:27`, `sistema_ts/services/xml_builder.py:18` | All four import `xml.sax.saxutils.escape`, which only escapes text for safe XML *generation*. The rule targets XML *parsing* (XXE) — there is no parse call at any of these sites. |
| `avoid-sqlalchemy-text` (×2) | `treatment_plan/service.py:1781,1790` | `base_sql`/`order_by` are selected from a closed `if/elif` chain of 5 hardcoded literals keyed on `tab`, itself allowlist-checked (400 on mismatch) by the router before this code runs — full trace in `docs/technical/qa-semgrep-baseline-investigation.md`. |

**Review date: 2027-03-24** (quarterly). Re-run semgrep against `main` HEAD before this date;
re-verify each entry still matches its original reasoning (the code at that exact line hasn't
changed in a way that introduces a real path from untrusted input), and either renew with a new
review date or remove any entry that no longer applies.

## Consequences

### Good

- A **new** semgrep finding anywhere in `backend/app` or `frontend/app` now fails CI — the scanner
  stops being purely decorative.
- The existing 12 false positives don't need to be "fixed" (there's nothing to fix) or permanently
  silenced at the rule level (which would also hide a genuine future finding under the same rule
  elsewhere in the codebase) — only these exact lines are exempted.
- Mirrors the already-established, already-reviewed `check_pip_audit_exceptions.py` convention —
  no new mechanism invented.

### Bad / accepted trade-offs

- Line-number keying means any edit near one of these 12 lines (even an unrelated one that shifts
  line numbers) will make that exception stop matching and fail the build until a human
  re-approves it at its new line. This is treated as a feature (forces a fresh look), not a defect.

## Alternatives considered

- **Blanket rule-level ignore** (`.semgrepignore` or a `nosemgrep` comment per rule) — rejected:
  would also suppress a genuine new finding under the same rule anywhere else in the codebase,
  which is exactly the risk section 36 of the governance mandate warns against ("do not suppress
  entire rule categories").
- **Path-level ignore** for the 4 integration modules (`nav_online`/`sdi_it`/`sistema_ts`) —
  rejected: too coarse; a real future finding in those modules' `xml_builder.py` files (a
  different rule, not `use-defused-xml`) would also be hidden.

## How to verify the rule still holds

- `python backend/scripts/check_semgrep_exceptions.py` — run from repo root; exits 1 and prints
  every unapproved finding if semgrep reports anything outside this table.
- `backend/scripts/tests/test_check_semgrep_exceptions.py` — unit tests proving the script fails
  on a synthetic unapproved finding and passes on the real baseline.

## References

- `backend/scripts/check_semgrep_exceptions.py`
- `docs/technical/qa-semgrep-baseline-investigation.md` (original `treatment_plan` trace)
- `.github/workflows/ci.yml`'s `semgrep` job
- `docs/adr/0053-ecdsa-python-jose-vulnerability-exception.md`,
  `docs/adr/0057-pillow-imagemath-vulnerability-exception.md` (the established exception-card
  convention this ADR follows)
