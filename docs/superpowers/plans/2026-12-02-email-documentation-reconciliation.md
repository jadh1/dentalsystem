# SUB-I — Documentation Reconciliation Checklist

This is a process document, not a code plan — no implementation tasks, no TDD structure. SUB-I's job is purely to say *when* and *how* each other subsystem's completion gets recorded in this project's existing documentation, so "no workflow may disappear from the register" stays true as work actually lands. It does not introduce a new tracking document — every entry below edits one of the three files the coordinator already touched on Dec 2 2026.

**Already done by the coordinator directly, before this checklist existed — not to be re-planned:**
- `docs/technical/BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md`: B21 row (~line 202) rewritten to record Resend's approval and move back into Revised Phase 5 (Brevo/SES still excluded); B17/B18 rows (~lines 225-226) annotated as pulled forward into Revised Phase 5; a dated "Addendum (Dec 2 2026)" appended at the file's end summarizing the decision set.
- `docs/technical/RECONCILIATION_PROGRESS_LEDGER.md`: new "### 6.48 Email Integration Program" entry appended, recording the decision and confirming the A1/A7 "uncommitted" claim was already correctly resolved elsewhere in this same ledger (`git merge-base --is-ancestor 1edf2eac HEAD` → true on `main`, re-confirmed directly — no edit needed for that specific claim).
- `docs/technical/BASE_SYSTEM_FAILURE_REGISTER.md`: a dated "Addendum (Dec 2 2026)" appended, listing the nine audit-sourced defects as a distinct evidentiary class (source-inspection, not a failing pytest run), each tagged "pending repair."

## Per-subsystem recording rules

For each subsystem below: **which file** gets the completion entry, **what evidence is mandatory before writing it**, and a **one-line template** matching that file's own existing style (`RECONCILIATION_PROGRESS_LEDGER.md`'s `### 6.N` numbered-entry convention — see `§6.46`/`§6.47` for the bar: real test counts, real migration/commit references, explicit scope boundaries, never a bare "done").

### SUB-A (Resend provider)
- **File:** `RECONCILIATION_PROGRESS_LEDGER.md`, new `### 6.49` (next number after this checklist's own `6.48`).
- **Required evidence before writing:** the new provider's unit test pass count; the webhook signature-verification and replay-protection test results; confirmation the production boot-guard was actually exercised (not just reviewed) against a missing-API-key case; the sandbox send's actual recipient (must be on the explicitly-authorized test list, cite it) and its result.
- **Template:** `### 6.49 SUB-A: Resend provider — <N tests passed>, webhook idempotency verified, boot guard confirmed. <one-line scope note.>`
- **Roadmap cross-reference:** once landed, update `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md`'s B21 row status from "authorized, not yet implemented" to "implemented — see ledger §6.49."

### SUB-B (email verification lifecycle)
- **File:** `RECONCILIATION_PROGRESS_LEDGER.md`, next `### 6.N`.
- **Required evidence:** the backfill-policy decision actually taken (the plan itself flags this as the open question for the coordinator — resolve it before this entry is written, not after); enumeration-safety test result; concurrent-redemption test result; confirmation no login/action path was gated on `email_verified` (per the plan's own "advisory-only" decision) — cite the specific test proving this.
- **Template:** `### 6.N SUB-B: email verification lifecycle — <N tests passed>, backfill policy: <stated policy>. No existing action gated on verified status (advisory-only, confirmed by test).`
- **Roadmap cross-reference:** this is new scope with no prior finding ID — add a new row to the roadmap's Revised Phase 5 table rather than reclassifying an existing one, since none exists.

### SUB-C (defect repairs)
- **File:** `BASE_SYSTEM_FAILURE_REGISTER.md` — resolve each of the nine addendum items in place (change "pending repair" to a real status line, same evidentiary bar as the register's own Group A/B/C entries: exact test names, pass counts, ruff/typecheck confirmation).
- **Required evidence:** per defect, the specific new/modified test name and result; for the header-injection fix specifically, confirmation the chokepoint (`EmailMessage.__post_init__`) is exercised by a test using an actual `\r\n`-bearing input, not just reviewed.
- **Template (per item):** `**Repaired, <date>.** <test file>::<test name> — <pass/fail>. <one-line what changed.>`
- **Cross-reference:** once all nine are resolved, assign them real IDs into this register's A/B/C/D/E scheme (see "Final reconciliation pass" below — do not assign IDs before then).

### SUB-D (Mailpit integration tests)
- **File:** `RECONCILIATION_PROGRESS_LEDGER.md`, next `### 6.N`.
- **Required evidence:** confirmation the new CI service block actually ran green in a real workflow run (link/cite the run, not just the YAML diff); the skip-path test result with Mailpit stopped; the pass-path result with Mailpit running.
- **Template:** `### 6.N SUB-D: automated Mailpit round-trip test — CI run <ref> green, skip-path and pass-path both verified.`

### SUB-E (workflow coverage, per category batch)
- **File:** `RECONCILIATION_PROGRESS_LEDGER.md`, one `### 6.N` entry **per batch landed** (not one giant entry for all of A–I at once — batches ship independently per the plan's own structure, so record them independently).
- **Required evidence per batch:** which specific rows flipped from the coordinator's matrix disposition to "Implemented," with the handler test + template-parity test results for each row in that batch.
- **Template:** `### 6.N SUB-E Batch <X>: <category name> — <rows> now Implemented. <test counts>.`
- **Coverage-matrix cross-reference:** the Email Integration Plan artifact's own 80-row matrix is the canonical list of dispositions; this checklist does not duplicate it. When a batch lands, the row's disposition in that artifact is what changes — note the artifact isn't a repo file, so if the coordinator wants this durable in-repo, the matrix itself should be copied into a `docs/technical/` location at that point, not before (don't create that file speculatively now).

### SUB-F (templates, branding, white-label)
- **File:** `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md` — update the B17/B18 rows from "pulled forward, not yet implemented" to implemented, citing the actual migration revision ID for `Clinic.show_platform_footer` and the `.txt`-alternative parity-test result (51 files per SUB-F's own finding).
- **Required evidence:** migration revision ID; parity test pass count; confirmation no existing `ar`/`en`/`fr` translation string was altered (only additions) — cite the diff review, not just a claim.

### SUB-G (frontend completion)
- **File:** `RECONCILIATION_PROGRESS_LEDGER.md`, next `### 6.N`.
- **Required evidence:** per the plan's own honest scoping — confirm which of the originally-requested capabilities actually shipped vs. which were correctly descoped (template preview blocked on a SUB-F endpoint; retry limited to `needs_manual_review` only) — the entry must restate these boundaries, not silently claim full coverage of the original request list.
- **Also required:** confirmation `docs/user-manual/en/notifications/screens/settings_notifications.md` and its `es` counterpart were updated and `last_verified_commit` bumped, per `CLAUDE.md`'s own "touched a screen" checklist — cite the commit.

### SUB-H (direct-send consolidation)
- **File:** `RECONCILIATION_PROGRESS_LEDGER.md`, next `### 6.N`.
- **Required evidence:** the batch-of-50-rejections-still-one-email regression test result (the plan's own stated risk); confirmation `hook.py`'s chained-hash invariant path was re-run and unaffected; the password-reset decision actually taken (the plan recommends against reusing the outbox — confirm whether that recommendation was followed or overridden, and why, if overridden).

## Final reconciliation pass (after all eight subsystems land)

Only once SUB-A through SUB-H are all recorded above:

1. **Assign real finding IDs** to the nine SUB-C-tracked defects from the Failure Register's existing A/B/C/D/E scheme. This checklist does not propose specific IDs — the full existing ID list must be read fresh at that time to avoid a collision (the same discipline the register's own header already enforces: *"two ADRs sharing a number... PR #291 shipped a second 0009 and every check stayed green"* — the equivalent mistake here would be two findings sharing an ID).
2. **Reconcile defect/workflow counts across all three documents** so none disagrees with another — re-run the same kind of cross-document check the coordinator did for A1/A7 (direct git/source re-verification, not trusting one document's restatement of another's).
3. **Re-confirm B24 and B35a are still correctly unchanged** — the coordinator's Dec 2 2026 addendum states they are, but re-check nothing landed in SUB-A through SUB-H that accidentally created a real dependency on either (e.g. if SUB-G's frontend work touched the notifications settings page in a way that overlaps B24's "unified integration health view," note it rather than assume isolation held).
4. **Add one final roadmap entry** stating the Email Integration Program's overall closure date and pointing at every `§6.N` ledger entry above as its evidence trail — mirroring how `BASE_SYSTEM_FAILURE_REGISTER.md`'s own header points back at "the final, uncontaminated full-suite run" as its evidentiary anchor.

Do not perform step 1-4 speculatively before all eight subsystems are actually done — assigning IDs or closure dates in advance would reintroduce exactly the kind of stale-claim problem the coordinator's A1/A7 investigation already had to untangle once.

## Amendment, 2026-12-10 (once-for-all email architecture completion program)

A runtime reconciliation audit (not a doc/code-presence check — see the companion program's audit) confirmed SUB-B through SUB-H are genuinely implemented, tested, and wired, exactly as the ledger entries above expected. **But this checklist's own job was not finished**: `docs/features/email-notifications.md` has zero mentions of Resend, email verification, branding, Mailpit testing, or direct-send consolidation, and `backend/app/modules/notifications/CHANGELOG.md`'s `## Unreleased` section carries no entry for any of that shipped work — a plain violation of root `CLAUDE.md`'s own "Touched any module → update its CHANGELOG.md" rule, independent of whatever this file's `RECONCILIATION_PROGRESS_LEDGER.md`-focused convention says. This checklist's per-subsystem rules above are not wrong, but they point at a ledger file, not at the two documents this project's own standing policy actually requires — both gaps get closed together below, once, rather than compounding into a third.

**Deliberate scope-narrowing for this program, stated plainly rather than left implicit:** this amendment does **not** take on reconciling `RECONCILIATION_PROGRESS_LEDGER.md`/`BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md`/`BASE_SYSTEM_FAILURE_REGISTER.md` per the original per-subsystem rules above — those three files are the subject of this repo's own separate, already-flagged meta-problem (`EXECUTION_LEDGER_12_PARTIALS.md`'s §0: a prior pass already found fabricated frameworks and a non-existent "15-agent program" layered onto this same ledger). Re-entangling this email program with that apparatus would repeat the mistake. This program's documentation obligation is scoped to exactly what `CLAUDE.md` actually requires for any touched module: the module's own `CHANGELOG.md`, and `docs/features/email-notifications.md` (the feature doc every "touched a screen"/"new endpoint" row in `CLAUDE.md`'s checklist ultimately traces back to for this subsystem). Nothing else.

**Closing task (final step of this program, sequenced after SUB-A/J/K all land — not before, same discipline the original §"Final reconciliation pass" already established):**

- [ ] Rewrite `docs/features/email-notifications.md` to describe the system as it actually is once SUB-A/J/K ship: provider abstraction (console/SMTP/Resend), organization→clinic configuration hierarchy, domain verification, webhooks, suppression, branding, EN/FR/AR, verification lifecycle, delivery log/template frontend. Remove any description of a state that no longer matches shipped code.
- [ ] Add one `## Unreleased` entry per shipped subsystem to `backend/app/modules/notifications/CHANGELOG.md` (SUB-B/C/D/F/G/H retroactively, SUB-A/J/K as each lands), matching this file's own existing entry style (see the file's current entries for the exact voice/format — terse, test-count-bearing, no bare "done").
- [ ] Confirm `docs/user-manual/{en,es}/notifications/screens/settings_notifications.md` (SUB-G's own required evidence, §SUB-G above) actually happened; if it didn't, do it now rather than re-deferring it again.
- [ ] Do not create any new ledger, tracking document, or "program status" file to record this — the two edits above are the complete, bounded deliverable.
