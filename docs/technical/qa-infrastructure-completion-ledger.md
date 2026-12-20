# QA-infrastructure completion program — execution ledger

Persistent, cross-session progress record for the QA-infrastructure completion program
(`docs/superpowers/plans/2026-12-19-qa-infrastructure-completion.md`), required by the product
owner's 2026-12-20 instruction to maintain this across sessions so interrupted work resumes
without repeating or losing context. Update this file at the end of every work session on this
program, before context runs out — do not let it go stale.

**Branch**: `engineering/qa-infrastructure`, PR [#201](https://github.com/jadh1/dentalsystem/pull/201).
Never merged into `main`; every push so far is explicitly intermediate validation only, not final
acceptance.

---

## Status by phase (as of 2026-12-20, this session)

| Phase | Status |
|---|---|
| Phase 1 — Worktree/main reconciliation | **Done** |
| Phase 2 — Repair every existing CI failure | **Mostly done** — see "CI failures" table below |
| Phase 3 — P05-P10 (Tasks 8-17) | **P05-P09 done** (Tasks 8-16). **P10 (Task 17) in progress** — this is where this session stopped. |
| Phase 4 — 20 financial invariants + cross-domain framework | **Not started** |
| Phase 5 — CLAUDE.md rewrite | **Not started** |
| Phase 6 — Governance proposal (branch protection, required checks) | **Not started** |
| Phase 7-8 — Final full rerun + acceptance report | **Not started** |

---

## CI failures found and fixed this session (real cloud CI evidence, PR #201)

All of these were found by actually pushing and watching real GitHub Actions runs — not assumed.

1. **CrossHair step (static-analysis.yml) — FIXED, verified green.** Missing `DATABASE_URL`/
   `SECRET_KEY` env vars — CrossHair imports the app at runtime (unlike Pyright's pure static
   analysis), which needs `Settings()` to construct. Fixed with the same unreachable-stub
   convention `ci.yml`'s manifest/catalog jobs already use. Commit `f1e40b88`.
2. **ruff format — FIXED, verified green, twice.** Two separate files slipped past local
   verification and were only caught by the real `backend-lint` CI job: `test_treatment_status_
   machine.py` (commit `e1f369bf`) and `scripts/qa/seed_schemathesis_admin.py` (uncommitted as of
   this ledger entry — see "Immediate next step" below). **Lesson, apply going forward: run `ruff
   format --check .` (the whole tree, not just files you think you touched) before every push.**
3. **`test_refund_settlement_converts_base_amount_to_the_payments_own_currency` / `test_pending_
   settlement_execution_converts_base_amount_to_the_payments_own_currency`
   (backend-test-east-of-utc) — ROOT-CAUSED AND FIXED, GitHub #378.** Not generic flakiness (an
   earlier session's own conclusion was wrong, or at least incomplete) — reproduced
   deterministically twice locally by running the *exact* file list and order the CI job uses
   (`grep -rl -E 'date\.today\(\)|datetime\.now\(\)' tests/ | sort`, piped to pytest). Root cause:
   `tests/conftest.py`'s `client` fixture shares **one** session across a whole test's requests
   (its own comment documents the exact risk: "identity-mapped state... can go stale between
   requests... tests that hit the staleness instead call `db_session.expire_all()`"). These two
   tests never did that. Fixed by adding `db_session.expire_all()` before the final `GET
   .../refunds` read in both tests, matching the established pattern used elsewhere
   (`test_admin_lockout_concurrency.py`, `test_budget.py`, `test_currency.py`,
   `test_plan_budget_lifecycle.py`). Verified: 2/2 full reproductions pass (261/261) after the
   fix, versus 1 failure in 2/2 reproductions before it. Commit: uncommitted as of this ledger
   entry — see "Immediate next step."
4. **`TreatmentService.perform()` has no guard against an already-reversed treatment — FIXED,
   GitHub #377.** Found by the Hypothesis stateful-machine test added in this program (Task 12).
   Already flagged (not fixed) in `odontogram/CLAUDE.md` before this session; this session
   implemented the actual fix (`raise ValueError`, same pattern as `reverse()`/`delete()`),
   updated the router, un-xfailed the dedicated test, restored a stronger state-machine
   invariant, updated `CLAUDE.md`/`CHANGELOG.md`. 91/91 local regression tests pass. Commit
   `e1f369bf`.
5. **e2e — 11 of 63 specs failing, INVESTIGATED BUT NOT YET ROOT-CAUSED.** See its own section
   below — this is the biggest open item and where this session ran out of budget.
6. **Schemathesis (api-contract.yml) — correctly blocked, not a defect.** Fails cleanly at the
   "Seed the dedicated Schemathesis test admin" step with a clear error message, because
   `SCHEMATHESIS_TEST_ADMIN_EMAIL`/`SCHEMATHESIS_TEST_ADMIN_PASSWORD` repository secrets don't
   exist yet. Everything *before* that step (boot `db_test` only, never `db`; backend health;
   module install-all) passed in real CI, confirming the isolation design works. **Action needed
   from the repo owner**: create these two secrets (a dedicated test-only account, never
   production credentials) before this workflow can run to completion.

---

## e2e investigation — detailed findings (NOT yet concluded)

11 of 63 Playwright specs fail in the real `e2e` CI job, scattered across unrelated areas:
`budget-new-quote-modal.spec.ts` (1), `clinic-switching.spec.ts` (4), `concurrent-authorization-
change-organization.spec.ts` (1), `dropdown-width.spec.ts` (2), `invoice-new-modal.spec.ts` (1),
`responsive-rtl.spec.ts` (2). None of this session's commits touch any of the frontend code these
specs exercise — this predates this session and was already flagged in root `CLAUDE.md` as
"e2e remains unresolved/unverified."

**Investigated so far** (downloaded and inspected the real CI run's artifacts — screenshots,
DOM snapshots, Playwright trace network logs — not guessed):

- `clinic-switching.spec.ts:50` ("switcher appears for a multi-clinic user"): the page renders
  fully (confirmed via the DOM snapshot — a complete, real nav sidebar with real content, not a
  blank/broken shell), but `getByRole('button', { name: /switch clinic/i })` times out. The
  switcher element (`USelectMenu` in `app/layouts/default.vue:443`) is gated by `v-if="clinic.
  hasMultipleClinics.value"`, which derives from `useAuth`'s `clinics` ref (populated from
  `GET /api/v1/auth/me`). The i18n key (`nav.switchClinic` → "Switch clinic") is correct in
  `en.json`, ruling out a translation bug. The seed script (`seed_second_demo_clinic.py`) and its
  CI step both look correct on direct read (idempotent, creates a real second `ClinicMembership`
  for `multiclinic@demo.clinic`), and the backend's `/me` endpoint has no obvious bug (fetches
  every `ClinicMembership` row for the user, no limit).
  - **Dead end found and should not be repeated**: the Playwright trace's browser-side network
    log shows **zero** calls to `/api/v1/auth/me` — but this is very likely because that fetch
    happens **server-side during SSR** in this production build (Nuxt's universal `$fetch` can
    run on the server), which a browser-level trace can't see at all. Don't re-conclude "`/me`
    is never called" from this evidence again without actually confirming server-side request
    logs (the Nuxt server process's own stdout, not the browser trace).
  - **Not yet checked**: whether `clinic.hasMultipleClinics.value` is actually `true` or `false`
    at the moment the test's assertion runs — e.g. by adding a temporary debug step, or by
    checking the Nuxt server-side request log (`nuxt-dev-log` artifact) for the actual `/me`
    response body for this specific test run. This is the concrete next step, not a restart from
    scratch.
  - Also not yet checked: whether this is a genuine app bug (multi-clinic detection failing) vs.
    an SSR/hydration-timing race (the whole switcher block is wrapped in `<ClientOnly>`, which
    renders nothing until client-side hydration completes — `waitForLoadState('networkidle')`
    settles on network activity, which is not the same signal as "Vue hydration finished").
- The other 10 failing specs (budget modal, dropdown-width, RTL, concurrent-authorization,
  invoice modal) have **not yet been individually investigated** — only their top-level error
  messages were read (mostly `toBeVisible` timeouts on specific locators, one `toBeTruthy`/
  network-assertion failure in `concurrent-authorization-change-organization.spec.ts:46`).

**Recommended next step for whoever picks this up**: get a **live** browser running against a
live stack (this sandbox's Chromium + Playwright setup was confirmed working in an earlier
session, per root `CLAUDE.md`'s Tier-5 closure note) rather than continuing to do post-mortem
trace analysis only — interactively step through `clinic-switching.spec.ts` with the inspector,
check `clinic.hasMultipleClinics.value`'s real runtime value, and read the Nuxt server's own
request log for the `/me` call's actual response. Do this for at least one spec per failing file
(6 files) before concluding whether there's one shared root cause or six independent ones.
Re-run the full suite multiple times first to confirm which specs are *deterministically* failing
vs. genuinely flaky under CI load (this ledger's evidence is from a single CI run; determinism
across repeated full-suite runs has not yet been established for any of the 11).

---

## Outstanding items from the product owner's priority list (2026-12-20)

In the order given, with real current status:

1. **e2e root-cause** — in progress, not complete. See above.
2. **Verify both treatment-reversal consequences are resolved** — done. GitHub #377's fix
   (commit `e1f369bf`) covers both: the status-flip-back-to-performed gap itself, and the
   secondary consequence (a treatment stuck unable to be re-reversed). Both are exercised by the
   stateful machine test and the dedicated now-un-xfailed test.
3. **Review all 31 Knip findings individually** — not done. Task 15's own verification already
   spot-checked several categories (confirmed via direct `grep`, not guessed) before writing
   `knip.json`'s suppressions, but a full one-by-one review of the final 31 remaining findings
   (not the 335 suppressed ones) has not been done.
4. **Revalidate Knip suppressions against actual usage** — partially done (done for the
   `ignoreDependencies` entries at the time they were added; not re-verified since).
5. **Continue SA-4 permanent dependency-remediation investigation** — a forked agent was launched
   for this in an isolated worktree (`.claude/worktrees/agent-a5b42dc3aebf268ac`, branch
   `worktree-agent-a5b42dc3aebf268ac`). Status as of this ledger: the fork paused mid-investigation
   waiting on its own long-running `npm install`/vitest background processes; no final report
   received yet. **Check that worktree/branch directly for its findings before re-starting this
   investigation from scratch.**
6. **Investigate the 273 issues without test citations** — not done. `scripts/qa/
   reconcile_defects.py` (Task 16) produces the list; nobody has gone through it item-by-item yet
   to distinguish "genuinely missing coverage" from "legitimately not test-citation-worthy"
   (planning-only issues, SaaS-tier epics not yet built, etc.).
7. **Schemathesis full execution** — blocked on repository secrets (see CI failures #6 above).
8. **Financial invariants (Phase 4)** — not started.
9. **CLAUDE.md rewrite (Phase 5)** — not started.
10. **Governance proposal (Phase 6)** — not started.
11. **Final full rerun + acceptance report (Phase 7-8)** — not started.

---

## Non-negotiable constraints (restated from the product owner's own instructions — do not relax
these in a future session without a fresh, explicit approval)

- Permanent root-cause fixes only. No sleep-timer/timeout-increase workarounds for flakiness.
- No skipped tests, unjustified `xfail`, or weakened assertions.
- No new vulnerability exceptions without explicit approval (the SA-4 investigation above is
  explicitly NOT authorized to conclude in a new/expanded exception on its own).
- No suppressions whose only purpose is a green CI run.
- No reduction in functionality or test coverage.
- No production database access during testing (every fix in this program used `db_test` or a
  disposable scratch copy, never the real dev `db` — e.g. the Schemathesis workflow's own
  `docker-compose.schemathesis.yml` overlay exists specifically to guarantee this).
- No direct commits or merges to `main`.
- No false completion claims — report real evidence, not assumed results. Use VERIFIED /
  IMPLEMENTED BUT NOT VERIFIED / BLOCKED / NOT COMPLETE for every claim in the final report.

## Immediate next step for the next session

1. Commit the two currently-uncommitted fixes sitting in the worktree: (a) the `ruff format` fix
   for `scripts/qa/seed_schemathesis_admin.py`, (b) the `db_session.expire_all()` fix for
   `tests/modules/billing/test_credit_note_settlement_currency.py` (GitHub #378). Push, confirm
   green in real CI (the `backend-lint` and `backend-test-east-of-utc` jobs specifically).
2. Resume the e2e investigation using a live browser (not just post-mortem traces) — start with
   `clinic-switching.spec.ts`'s `hasMultipleClinics` question, per the recommended next step
   above.
3. Check in on the SA-4 investigation fork before re-launching a new one.
