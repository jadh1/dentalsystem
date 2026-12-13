# Dependency license evidence matrix (SD-6)

Engineering-prepared evidence for the 12 copyleft/weak-copyleft dependencies
flagged by `backend/scripts/audit_licenses.py` and
`frontend/scripts/audit-licenses.mjs`. This document is the evidence
package for legal sign-off — **it is not itself a legal certification**.
The "Engineering read" column states the ordinary, unmodified-library-use
case; final acceptance for Dentisflow's closed-source commercial SaaS
deployment is a separate decision for the product owner / legal counsel.

Re-run live 2026-12-13 against the backend container (`python
scripts/audit_licenses.py`) and via `docker compose run --rm --no-deps
--entrypoint "" frontend sh -c "npx license-checker --production --json |
node scripts/audit-licenses.mjs"` — identical to every prior run this
program (2026-12-05, 2026-12-11, 2026-12-12), confirming no drift.

## Backend (7 packages)

| Package | Version | Available license(s) | Selected election | Copyright/notice obligation | Distribution obligation | Closed-source SaaS compatibility |
|---|---|---|---|---|---|---|
| `certifi` | 2026.7.22 | MPL-2.0 | MPL-2.0 | Preserve the file-level license header already in the package; no separate NOTICE file required by MPL-2.0. | MPL-2.0 is file-level copyleft: triggers only if **this package's own source files** are modified and redistributed. Dentisflow imports it unmodified as a CA-bundle dependency (via `requests`/`httpx`). | Compatible as used (unmodified library import). Becomes an obligation only if Dentisflow ever forks/patches `certifi` itself — not current practice. |
| `psycopg` | 3.3.9 | LGPL-3.0-only | LGPL-3.0-only | Preserve LGPL notice; if the *source* of `psycopg` itself is modified, those modifications must be released under LGPL-3.0. | LGPL permits linking (including static) from proprietary code without that code itself becoming LGPL, provided the LGPL component itself is replaceable/relinkable by the end user. Dentisflow links it as an unmodified PyPI wheel. | Compatible — LGPL's dynamic-linking exception is the standard path for a closed-source app using it as a DB driver, which is exactly this usage. |
| `psycopg-binary` | 3.3.9 | LGPL-3.0-only | LGPL-3.0-only | Same as `psycopg` (compiled C-extension variant of the same project). | Same as `psycopg`. | Same as `psycopg`. |
| `psycopg-pool` | 3.3.3 | LGPL-3.0-only | LGPL-3.0-only | Same as `psycopg`. | Same as `psycopg`. | Same as `psycopg`. |
| `py-vapid` | 1.9.4 | MPL-2.0 | MPL-2.0 | File-level header preservation, as `certifi`. | Same file-level-copyleft-on-modification profile as `certifi`. Used unmodified for Web Push VAPID key signing (`notifications` module). | Compatible as used. |
| `pyphen` | 0.18.1 | GPLv2+ OR LGPLv2+ OR MPL-1.1 (dual/triple-licensed; the project explicitly grants the licensee's choice) | **MPL-1.1** (the permissive election among the three offered) | File-level header preservation under MPL-1.1; GPL/LGPL texts need not be honored once MPL-1.1 is the chosen license for this deployment. | Electing MPL-1.1 keeps the same file-level-copyleft-on-modification profile as the other MPL packages above — avoids GPL's stronger copyleft entirely. Used unmodified (hyphenation dictionaries for `weasyprint`-based PDF generation). | Compatible as used, specifically *because* the permissive election (MPL-1.1) was made explicit here rather than left ambiguous — flag to legal: confirm the election itself (not just "a license exists") satisfies internal policy. |
| `pywebpush` | 2.5.0 | MPL-2.0 | MPL-2.0 | Same as `certifi`/`py-vapid`. | Same file-level-copyleft-on-modification profile. Used unmodified (Web Push delivery, `notifications` module). | Compatible as used. |

## Frontend (5 packages)

| Package | Version | Available license(s) | Selected election | Copyright/notice obligation | Distribution obligation | Closed-source SaaS compatibility |
|---|---|---|---|---|---|---|
| `dompurify` | 3.4.8 | (MPL-2.0 OR Apache-2.0) — dual-licensed, licensee's choice | **Apache-2.0** (the permissive election) | Apache-2.0 requires preserving the package's own LICENSE/NOTICE file in distribution (satisfied by the normal `node_modules`→bundle toolchain, which does not strip license files from source maps/package metadata). No attribution file currently maintained for shipped frontend bundles — **flag for legal**: confirm whether a bundled third-party-notices file is required for this deployment model (self-hosted, not public SaaS redistribution to end users who download the bundle). | Apache-2.0 has no copyleft trigger — safe for a closed-source bundle regardless of modification status. | Compatible — Apache-2.0 election avoids MPL-2.0's file-level copyleft entirely. Used unmodified (HTML sanitization in rich-text rendering). |
| `lightningcss` | 1.32.0 | MPL-2.0 | MPL-2.0 (no alternative offered) | File-level header preservation; build-time only. | Build-time CSS transform dependency (Vite/Nuxt tooling) — not itself present in the shipped browser bundle, only its *output* (plain CSS) is. File-level copyleft would only trigger if Dentisflow modified `lightningcss`'s own source, which it does not. | Compatible as used — build-tooling-only dependency, zero runtime presence in the delivered product. |
| `lightningcss-linux-x64-gnu` | 1.32.0 | MPL-2.0 | MPL-2.0 | Same as `lightningcss` (native-binary platform package of the same project). | Same build-time-only profile. | Same as `lightningcss`. |
| `lightningcss-linux-x64-musl` | 1.32.0 | MPL-2.0 | MPL-2.0 | Same as `lightningcss`. | Same build-time-only profile. | Same as `lightningcss`. |
| `node-forge` | 1.4.0 | (BSD-3-Clause OR GPL-2.0) — dual-licensed, licensee's choice | **BSD-3-Clause** (the permissive election) | Preserve the package's copyright notice and license text in distribution (same toolchain behavior as `dompurify` above). | BSD-3-Clause has no copyleft trigger. | Compatible — BSD-3-Clause election avoids GPL-2.0 entirely. Used unmodified (crypto primitives, transitive dependency). |

## What legal sign-off needs to actually decide

1. **Confirm the dual/triple-license elections above** (`pyphen`→MPL-1.1,
   `dompurify`→Apache-2.0, `node-forge`→BSD-3-Clause) are the deployment's
   official election, recorded somewhere durable (this document, or a
   `THIRD_PARTY_LICENSES` manifest if policy requires one) — not merely
   implied by "we picked the permissive one."
2. **Decide whether a bundled third-party-notices file is required** for
   this deployment model (self-hosted clinic installs, not a public
   downloadable SaaS bundle) — flagged above under `dompurify`/`node-forge`,
   applies to all 12 packages' notice obligations collectively.
3. **Confirm "library use, unmodified" is accurate for every row** —
   engineering's read, re-verified by this audit, is that Dentisflow never
   forks or patches any of these 12 packages' own source. If that ever
   changes (e.g. patching `psycopg` for a bug fix), the copyleft-on-
   modification packages above (all MPL/LGPL-family) would need to be
   revisited, not re-approved automatically under this sign-off.
4. Record the decision as its own dated entry (this document's own
   revision history, or a short ADR) — not folded silently into SD-6's
   ledger row without a durable paper trail.

## References

- `backend/scripts/audit_licenses.py`, `frontend/scripts/audit-licenses.mjs`
  — the re-runnable source of every figure above.
- Master ledger, item SD-6.
- `CLAUDE.md` § Dependency vulnerability management (sibling security-
  exception process, same "engineering prepares evidence, product owner
  signs off" pattern).
