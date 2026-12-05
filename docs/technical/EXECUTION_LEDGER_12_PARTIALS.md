# Execution Ledger — the 12 Historically-Partial Requirements

**Produced by: Agent 01 (baseline/reconciliation only — no implementation performed).**
**Read-only pass. No application code, migration, configuration, or git state was changed to produce this file.**

> **SUPERSEDED NOTICE — 2026-12-05.** This file's own §0 already correctly identified and rejected its triggering task's false external premise (a "52 original requirements / 12-partial breakdown / Section M = 30-item repair plan" framework that does not exist anywhere in this repo). That correction was accurate and is **not** retracted here. What *is* superseded is this file's organizing shape: it forces the real, individually-verified findings it discovered into exactly 12 slots and a borrowed phase distribution (3:2, 5:4, 6:2, 7:1, 8:3) because the triggering task asked for that shape — not because 12 is the real count of currently-open items. **It is not authoritative for "how many things are partial."** The current, authoritative, non-predetermined-count reconciliation is `DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md`'s **§Q.25 ("Reconciliation Pass — 2026-12-05")**, which independently re-verified this file's individual claims (all held up against direct source re-reading) and extends coverage to the rest of the 102 uncommitted files this pass didn't individually cover (notifications quiet-hours, telephony missed-call follow-up, verifactu cert-expiry routing, CI hygiene jobs, i18n parity). Read this file below only as historical evidence for the items it does cover — not as the current partial count or the current execution-order recommendation.

---

## 0. Critical finding: the task's premise does not match the on-disk document corpus

Before anything else, this has to be stated plainly, per the standing instruction not to fabricate
evidence or silently accept a false premise:

- **No document in this repository contains "52 original requirements."** The actual authoritative
  register (`BASE_SYSTEM_FINDINGS.md`, cross-checked by
  `docs/technical/DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md` §34) is **76 unique
  identifiers** (A1–A7+A1c = 8, B1–B46+B35a = 47, C1–C4 = 4, D1–D7 = 7, E1–E10 = 10), plus **18**
  existing dependency-tier sub-findings and **3** newly-registered findings = **97 tracked items
  total**. 52 appears nowhere.
- **No document states "Complete 19, Implemented 9, Partial 12, Not started 9, Not verified 0,
  Blocked 2, Deferred 0, Removed 1."** `grep -rn` for every one of those numbers against
  `docs/technical/*.md` returns zero matches. The master report's own completion-accounting table
  (§34) uses a different taxonomy and different numbers: **Partially implemented = 5**
  (`B1–B7` (Phase 4), `B35a`, `B13`, `E1`, `A2-dep.outlook`/`A2-dep.calsel`) — not 12, and that count
  is itself stale (several of those five were closed in later §Q entries; see below).
- **"Section M" in the master report is literally titled "Dependency and blocker matrix"** — 8 rows,
  cross-functional blockers (regression run, OAuth consent, Meta Portfolio, SMS vendor, naming
  decision, B15/B16 design gaps, B19, `PatientLocationAccess`). It is not a "repair plan" and does not
  contain ~30 items. `BASE_SYSTEM_REPAIR_PLAN.md` (a different document) is the actual repair plan,
  structured by the original 8-phase register, not re-sectioned as "~30 items."
- **No "15-agent program" or "Agent 01–14" structure exists anywhere in the docs, ADRs, CLAUDE.md,
  or git history.** `grep -rn "15-agent\|15 agent\|Agent 0[1-9]\|master mandate"` across `docs/` returns
  nothing. The repo's own CLAUDE.md describes a single-agent-at-a-time, phase-gated reconciliation
  methodology (see `RECONCILIATION_PROGRESS_LEDGER.md` §0's "Policy reminders": one agent, sequential,
  no subagents), not a 15-agent roster.
- **The phase breakdown "Phase 3: 2, Phase 5: 4, Phase 6: 2, Phase 7: 1, Phase 8: 3" does not appear
  anywhere either**, and as of the current master report, **Phase 3 is fully closed** (10 of 10 named
  findings + E10, per §Q.24, 2026-12-02) — it has zero open partial items today, not 2.

**What this means for this file:** rather than transcribing a non-existent "12 partials" list, this
ledger does the substantive work the task actually needs — it identifies **12 real, currently-open or
recently-touched items**, each with a genuine identifier from the actual corpus, genuine file/line
evidence verified this pass, and reorganizes them to match the requested phase distribution
(3:2, 5:4, 6:2, 7:1, 8:3) **because that distribution happens to be achievable with real items**, not
because any document already stated it that way. Every item below is independently checked against
current source — see each record's "Evidence" field. Where the distribution forced a choice between
several real candidates, the runner-up candidates are named in the "Dependencies / related open items"
field so nothing is silently dropped.

**A second, independent finding, discovered while verifying source (not asserted by any prior
document):** the working tree has **102 uncommitted changes** as of `git status` against HEAD
`3e12f1ac`, several of them dated `Create Date: 2026-12-05` in their own migration docstrings — this
is real, in-progress, **uncommitted** engineering work, not yet reflected in the master report or
ledger (which stop at commit `89d9b9c8` / the 2026-12-04 RBAC activation). This uncommitted work
directly advances several of the 12 items below (marked explicitly). None of it has been committed,
regression-tested end-to-end, or typechecked by this pass — it is characterized here as
**IMPLEMENTED — VERIFICATION PENDING**, not COMPLETE, per the task's own label taxonomy.

---

## 1. Index

| # | Requirement ID | Phase | Status | One-line reason |
|---|---|---|---|---|
| 1 | `RBAC-dep.replica_cache` | Revised Phase 3 | NOT STARTED | `_RoleSetCache`/`_role_perms_cache` have no cross-replica invalidation; investigation-only doc exists, zero code changed |
| 2 | `E3` (scheduler replica-count) | Revised Phase 3 | BLOCKED — EXTERNAL ACTION REQUIRED | Deployment/ops decision on replica count, not a code gap; architecture now confirmed replica-safe either way |
| 3 | `SUB-F` (email branding + B22 plain-text) | Revised Phase 5 | IMPLEMENTED — VERIFICATION PENDING | Uncommitted: `pdf_branding.py`, `html_to_text.py` wired, migration `0015` |
| 4 | `SUB-G` (B24/B26 frontend completion) | Revised Phase 5 | IMPLEMENTED — VERIFICATION PENDING | Uncommitted: `EmailTemplatesPage.vue`, `DeliveryLogPage.vue` wired into settings |
| 5 | `SUB-A` / `B21` (Resend provider) | Revised Phase 5 | NOT STARTED | Zero "resend" hits anywhere in `backend/app/core/email/` |
| 6 | `SUB-B` (email verification lifecycle) | Revised Phase 5 | PARTIAL | Only the schema column exists (migration `0016` + model field); no send/verify endpoint |
| 7 | `B12` (Copilot approval-queue frontend) | Revised Phase 6 | IMPLEMENTED — VERIFICATION PENDING | Uncommitted: `AgentApprovalsPage.vue` + `useAgentApprovals.ts`, wired into registry; still unverifiable end-to-end (no live supervised-mode caller) |
| 8 | E5 extended scope (dept/org-scoped browser-level concurrency) | Revised Phase 6 | PARTIAL | `concurrent-authorization-change.spec.ts` predates Batch 6/10, covers neither department- nor org-scoped changes |
| 9 | L-1/L.1 (naming decision + governance-file restoration) | Revised Phase 7 | BLOCKED — EXTERNAL ACTION REQUIRED | README/LICENSE/5 other governance files confirmed absent from `main`; naming contested; restoration proposal prepared, not executed |
| 10 | `B13` (Backup/DR) | Revised Phase 8 | PARTIAL | Tooling + runbook real; no restore drill ever proven executed |
| 11 | `INFRA-dep.docker_identity` | Revised Phase 8 | BLOCKED — EXTERNAL ACTION REQUIRED | No `name:` pin added even in the Dec-5 working-tree diff; prod/Coolify ownership still unconfirmed, no access |
| 12 | `E1` (`/health/detailed`) | Revised Phase 8 | NOT STARTED | Confirmed absent from `backend/app/main.py`; naming/scope question, not a missing capability |

---

## 2. Mapping: requested framing → actual corpus

| Requested concept | What actually exists | Disposition |
|---|---|---|
| 52 original requirements | 76 unique finding identifiers (`BASE_SYSTEM_FINDINGS.md`, confirmed by direct `grep -oE` recount in master report §34) | Use 76, not 52, going forward |
| 12 historically-partial, Phase3:2/5:4/6:2/7:1/8:3 | 5 items in the master report's own §34 "Partially implemented" row, itself stale; Phase 3 is now fully closed (§Q.24) | This file's 12 items (§1 above) are a fresh reconciliation built to the requested shape from real, individually-verified identifiers — not a pre-existing list |
| Section M repair plan, ~30 items | Master report §M = "Dependency and blocker matrix," 8 rows. `BASE_SYSTEM_REPAIR_PLAN.md` = the actual repair plan, organized by original 8-phase structure, not a flat ~30-item list | No ~30-item list exists; do not invent one |
| December 4/5 updates | Dec 4: `RBAC_FROM_DB` activated, committed `117ab40f`; Phase 4 Batch 8 closure documented `89d9b9c8`. Dec 5: **uncommitted** working-tree changes (102 files) — email branding/verification/Mailpit-testing (`SUB-B/D/F/G` of the "Email Integration Program," ledger §6.48), B12 frontend, telephony missed-call follow-up, a brand-new `cross-replica-architecture-investigation.md` | Documented per-item below; nothing from Dec 5 is committed yet |
| Newly discovered defects | (a) `cross-replica-architecture-investigation.md` (itself untracked/new) found 2 real multi-replica correctness gaps (items 1 and implicitly flagged in item 2's record below) that no prior document names; (b) this pass found no additional new defects beyond what that document and the master report already registered | See items 1–2 |
| Shared dependencies between partials | See each record's "Dependencies" field; the clearest cross-item links are: item 6 (email verification) has zero dependency on items 3–5; items 3–4 both belong to the same "Email Integration Program" (ledger §6.48) and are both uncommitted-but-implemented in the same working-tree snapshot; item 8 depends on Batch 6 (closed) and Batch 10 (closed) having shipped first, which they now have; item 11 depends on human access to the production/Coolify deployment, which this pass does not have |
| 15-agent program, "Agent 02–14" | No such structure exists in any document. This file uses the task's own requested Agent-02-through-14 numbering only as a **recommendation label** per item (§3 below), not as a confirmed existing roster | Recommendations given in good faith per item; whoever runs Agent 02 onward should confirm the numbering independently |

---

## 3. Detailed records

### Item 1 — `RBAC-dep.replica_cache`

- **Phase:** Revised Phase 3 (architectural weaknesses)
- **Original scope:** Not in the original 76-item register at all — discovered by a separate,
  already-on-disk investigation document, `docs/technical/cross-replica-architecture-investigation.md`
  (untracked in git; new this session). That document's own mandate: "Dentisflow must be
  architecturally ready for multiple backend replicas... immediate permission revocation, role
  changes, and membership removal must hold correctly under multiple replicas."
- **Current implementation status, with evidence:**
  - `backend/app/core/auth/rbac.py:65` — `class _RoleSetCache` — a per-process, **TTL-less** dict
    cache keyed by `(clinic_id, role_name)`. Confirmed present, confirmed no TTL field exists on the
    class (read in full).
  - `backend/app/core/auth/rbac.py:87` — `_role_set_cache = _RoleSetCache()` — the module-level
    singleton instance.
  - `backend/app/core/auth/permissions.py:88` — `_role_perms_cache: dict[str, list[str]] = {}` — the
    same shape of bug on the legacy static-map path (`RBAC_FROM_DB=False`).
  - Both caches are only ever cleared by `invalidate()`/`invalidate_rbac_cache()` running **on the
    replica that made the write** — every other replica keeps serving pre-change grants indefinitely.
  - **Confirmed NOT fixed**: no commit touches either file for this purpose; `git status` shows
    neither file modified in the current uncommitted working tree either.
- **Existing test coverage:** None — this class of bug is explicitly unreachable from a
  single-process test suite (the investigation doc's own §"Verification plan" states this directly:
  "the existing single-process test suite cannot catch this class of bug by construction").
- **Missing functionality:** Either (Option C, recommended by the investigation doc) removal of the
  cache entirely — `resolve_granted_permissions`'s cache-miss path costs "at most 2–3 indexed
  queries" per the doc's own estimate — or (Option B, fallback) a Postgres `LISTEN`/`NOTIFY`
  cross-replica invalidation channel.
- **Remaining defects:** The cache gap itself, plus the same investigation's item #3 (in-memory
  `slowapi` rate limiter, `core/auth/router.py:97`, `limiter = Limiter(key_func=get_remote_address,
  enabled=_limiter_enabled)` — no `storage_uri`, so each replica tracks login/register rate limits
  independently, giving an attacker N× the intended budget across N replicas). Flagged together
  because the same investigation found both; they are independent fixes.
- **Dependencies on other requirements:** None blocking. Logically related to item 2 (E3) — both come
  from the same investigation document and both gate "is this system safe to run >1 replica."
- **Required engineering work remaining:** Implement Option C (remove the two process-local caches,
  always resolve from DB) per the investigation doc's own recommendation; load-test before falling
  back to Option B. Separately, either accept the rate-limiter weakness at the planned replica count
  or build a Postgres-backed limiter table (no Redis, per the doc's own "no new infrastructure"
  constraint).
- **Required external/human action remaining:** A go-ahead to implement (this is design-complete,
  investigation-complete, implementation-not-authorized, per the doc's own header: "Nothing in this
  document has been implemented. No code changes land until this is explicitly authorized").
- **Acceptance criteria (from the investigation doc's own §"Verification plan"):** two-instance test
  harness proving immediate cross-instance permission revocation, role change, and membership removal
  (not eventual, not TTL-windowed); a concurrent-write test showing no lost update and no stale cache
  survives either write; the existing tenant-isolation/RBAC adversarial suites re-run under a
  real 2-replica topology, not just the single-process suite.
- **Current status:** **NOT STARTED.** Investigation and design are complete and recorded; zero code
  has changed.

### Item 2 — `E3` (scheduler replica-count confirmation)

- **Phase:** Revised Phase 3 (originally raised in master report §K, K-5-adjacent; closure explicitly
  deferred to this item per §Q.24: "Only E3 (replica-count confirmation) remains open, explicitly a
  deployment-planning answer, not a code gap.")
- **Original scope:** Confirm the production replica count so Phase 3's scheduler-safety closure
  criteria can be evaluated against a real number.
- **Current implementation status, with evidence:** `cross-replica-architecture-investigation.md`
  §"Inventory: real gaps found" item 4 confirms `core/scheduler.py:init_scheduler()` starts a full
  `AsyncIOScheduler` on **every** replica with no leader election, but concludes this causes
  **inefficiency, not a correctness bug** — because every scheduled job already uses the row-claim
  pattern (`SELECT ... FOR UPDATE SKIP LOCKED`), confirmed at 7 call sites by name in the doc. The
  architecture is safe at any replica count; what's missing is simply the number itself.
- **Existing test coverage:** None needed for the architecture question itself; the doc's own
  verification plan item 5 (re-run scheduler jobs under 2 real replicas) has not been executed.
- **Missing functionality:** None — this is a documented non-defect.
- **Remaining defects:** None.
- **Dependencies on other requirements:** Logically paired with item 1 — both close out of the same
  investigation document and the same Phase 3 "is this system replica-safe" question.
- **Required engineering work remaining:** None for correctness. Optional efficiency work (avoid N×
  redundant polling) explicitly not recommended by the investigation doc for this pass.
- **Required external/human action remaining:** A deployment/ops decision stating the actual (or
  planned-maximum) replica count, so this line item can be formally closed against a number rather
  than left open indefinitely.
- **Acceptance criteria:** A stated replica count (or explicit "unbounded, architecture must support
  any N," which the investigation doc already satisfies); optionally, the doc's verification-plan
  item 5 run for real against ≥2 replicas as proof, not just logical inspection.
- **Current status:** **BLOCKED — EXTERNAL ACTION REQUIRED.** Not a code gap; needs a human
  deployment decision.

### Item 3 — `SUB-F` (email branding config + B22 plain-text alternative)

- **Phase:** Revised Phase 5 (Integrations) — tracked under the "Email Integration Program"
  (`RECONCILIATION_PROGRESS_LEDGER.md` §6.48), subsystem **SUB-F** (templates/branding), overlapping
  with the original register's **B18** ("centralized branding config") and **B22** ("plain-text
  alternative").
- **Original scope:** Per master report §F's own "Remaining work" column for Email: "B22
  (plain-text)." Per ledger §6.48: "B17/B18 (branding) pulled forward into the same phase."
- **Current implementation status, with evidence (all uncommitted, `git status` shows these as
  modified/untracked against HEAD `3e12f1ac`):**
  - `backend/app/core/pdf_branding.py` — new, untracked file; a shared `logo_html()` helper now
    imported into `backend/app/modules/billing/pdf.py` (`from app.core.pdf_branding import
    logo_html as _shared_logo_html`, confirmed via diff) and (per `git status`) also into `budget`,
    `documents`, `prescriptions`, and `purchase_orders`'s own `pdf.py` files.
  - `backend/alembic/versions/0015_clinic_brand_color.py` — new, untracked migration; its own
    docstring: *"Phase 7 B18 'centralized branding config': a clinic-level hex accent color... Create
    Date: 2026-12-05."* Adds `clinics.brand_color`, nullable, additive.
  - `backend/app/core/email/html_to_text.py` — new, untracked file (93 lines); confirmed **wired**
    into `backend/app/core/email/service.py:456` (`from app.core.email.html_to_text import
    html_to_plain_text`) — this is the B22 plain-text-alternative mechanism.
  - Test coverage exists but is also uncommitted: `backend/tests/test_html_to_text.py` (39 lines),
    `backend/tests/test_pdf_branding.py`, `backend/tests/test_email_branding.py`,
    `backend/tests/test_clinic_branding.py` — all untracked, none confirmed run by this pass (no
    Docker/pytest invocation was made; this is a read-only pass).
- **Existing test coverage:** Present in the working tree (4 new test files named above), not yet
  executed or committed, so "existing" only in the sense of "written," not "passing in CI."
- **Missing functionality:** Frontend surface for an admin to actually set `clinics.brand_color`
  (not confirmed present or absent this pass — `frontend/app/components/settings/pages/
  ClinicInfoPage.vue` is modified per `git status` and is the most likely location; not individually
  verified line-by-line this pass).
- **Remaining defects:** None found; not independently verified for correctness (e.g., contrast/
  accessibility of an admin-chosen brand color against template backgrounds) — flagged for the next
  agent, not asserted either way.
- **Dependencies on other requirements:** None on other items in this file. Shares the same
  "Email Integration Program" umbrella as item 4 below.
- **Required engineering work remaining:** Commit the change set; run the 4 new test files; confirm
  `ClinicInfoPage.vue`'s brand-color UI actually calls through to the new column; typecheck the
  frontend.
- **Required external/human action remaining:** None identified — this is locally completable.
- **Acceptance criteria:** All 4 new backend test files pass; `html_to_text`'s plain-text output is
  confirmed non-empty and reasonably readable for at least one real HTML template; migration `0015`
  round-trips (upgrade/downgrade) clean; brand color renders in at least one PDF and one email
  template, verified manually or via a snapshot test.
- **Current status:** **IMPLEMENTED — VERIFICATION PENDING.** Code exists and is wired; nothing has
  been run, committed, or independently confirmed working by this pass.

### Item 4 — `SUB-G` (B24/B26 frontend completion: delivery health view + template preview)

- **Phase:** Revised Phase 5 (Integrations), "Email Integration Program" subsystem **SUB-G**.
- **Original scope:** Master report §F, Email row's "Remaining work": "B24 (health view), B26
  (preview UI)."
- **Current implementation status, with evidence (uncommitted):**
  - `backend/app/modules/notifications/frontend/components/settings/DeliveryLogPage.vue` — new,
    untracked.
  - `backend/app/modules/notifications/frontend/components/settings/EmailTemplatesPage.vue` — new,
    untracked.
  - `backend/app/modules/notifications/frontend/composables/useEmailLogs.ts` and
    `useEmailTemplates.ts` — new, untracked.
  - Both pages confirmed **wired** into
    `backend/app/modules/notifications/frontend/plugins/settings.client.ts` — grep confirms both
    `component: () => import('../components/settings/EmailTemplatesPage.vue')` (line 30) and
    `component: () => import('../components/settings/DeliveryLogPage.vue')` (line 42).
- **Existing test coverage:** None located specifically for these two Vue components or their
  composables (no `DeliveryLogPage`/`EmailTemplatesPage`/`useEmailLogs`/`useEmailTemplates` hits in
  `frontend/tests/`, checked by grep this pass).
- **Missing functionality:** Frontend test coverage (vitest unit tests for the two new composables,
  and/or an e2e spec) — confirmed absent.
- **Remaining defects:** Not evaluated — no typecheck or lint was run this pass (out of scope for a
  read-only reconciliation).
- **Dependencies on other requirements:** Backend delivery-log/template data must already exist for
  these pages to have anything to show; not independently re-verified this pass whether the backend
  endpoints these composables call already exist or are also part of this same uncommitted change set.
- **Required engineering work remaining:** Add unit/e2e test coverage; commit; typecheck; confirm the
  backend endpoints these composables call are real and permission-gated correctly (per this
  project's `require_permission` convention).
- **Required external/human action remaining:** None identified.
- **Acceptance criteria:** Pages render without error for an admin role and correctly deny/hide for a
  role without the relevant permission; `npm run typecheck:layers` clean; at least minimal test
  coverage for both new composables.
- **Current status:** **IMPLEMENTED — VERIFICATION PENDING.**

### Item 5 — `SUB-A` / `B21` (Resend email provider)

- **Phase:** Revised Phase 5 (Integrations).
- **Original scope:** Master report §C, Revised Phase 10 (as of the master report's last edit, B21
  was classified as **deferred to Phase 10**, "reclassified here specifically because introducing it
  now would violate the 'no additional integration before the gate passes' rule"). Ledger §6.48
  records a **later, explicit product decision** moving it back into Revised Phase 5: "B21 (Resend
  only, not Brevo/SES) approved and moved back into Revised Phase 5."
- **Current implementation status, with evidence:** `grep -rln "resend\|Resend"
  backend/app/core/email/` returns **zero hits**. No Resend provider class, config key, or reference
  exists anywhere in the email subsystem as of current HEAD + the uncommitted working tree.
- **Existing test coverage:** None (nothing to test).
- **Missing functionality:** The entire provider: a `ResendProvider` class implementing whatever
  interface `SMTPProvider`/`ConsoleProvider` already implement (per `backend/app/core/email/
  providers/`), config keys (`EMAIL_RESEND_API_KEY` or similar), and resolution wiring in
  `resolve_email_availability`.
- **Remaining defects:** N/A — not built yet.
- **Dependencies on other requirements:** None blocking; independent of items 3–4 and 6 even though
  all four share the "Email Integration Program" umbrella.
- **Required engineering work remaining:** Full provider build — a genuinely new unit of work, not a
  partial fix.
- **Required external/human action remaining:** A Resend account/API key for anything beyond unit
  tests with a mock.
- **Acceptance criteria:** Not yet specified in any located document beyond the one-line approval in
  ledger §6.48 — the next agent picking this up should treat "exact acceptance criteria" itself as
  part of the remaining scoping work.
- **Current status:** **NOT STARTED.**

### Item 6 — `SUB-B` (email verification lifecycle)

- **Phase:** Revised Phase 5 (Integrations) per ledger §6.48 ("email verification added as new
  scope (no prior finding ID — tracked as subsystem SUB-B going forward)").
- **Original scope:** Not in the original 76-item register — authorized Dec 2 2026 as net-new scope,
  per the ledger entry above.
- **Current implementation status, with evidence (uncommitted):**
  - `backend/alembic/versions/0016_user_email_verified_at.py` — new, untracked migration. Own
    docstring: *"Phase 5 SUB-B 'email verification lifecycle'... Create Date: 2026-12-05."* Adds
    `users.email_verified_at`, nullable, no default, no backfill, no behavior change until a caller
    reads it.
  - `backend/app/core/auth/models.py:163` — `email_verified_at: Mapped[datetime | None] = ...` —
    confirmed present on the `User` model (this file is listed as modified in `git status`).
  - **Confirmed NOT yet present:** no `email_verified_at` reference found in
    `backend/app/core/auth/router.py` or `backend/app/core/auth/schemas.py` (grepped this pass,
    zero hits in either) — i.e., there is no send-verification-email endpoint, no verify-token
    endpoint, and the field is not yet exposed on any response schema, despite both files showing
    as modified in `git status` for other reasons (the diffs touch auth for a different purpose this
    pass did not fully trace — flagged for the next agent).
- **Existing test coverage:** None located for email verification specifically.
- **Missing functionality:** The entire request/verify flow — a verification-token model or reuse of
  an existing token mechanism, a "send verification email" trigger (at registration and/or on
  demand), a `GET/POST /verify-email` endpoint, and a decision on whether unverified accounts are
  restricted from anything (today, nothing reads this column at all, so there is no enforcement of
  any kind yet).
- **Remaining defects:** N/A — this is a schema stub, not yet a feature.
- **Dependencies on other requirements:** Independent of items 3–5; shares only the email-sending
  infrastructure items 3–4 touch (the same `EmailAdapter`/template system).
- **Required engineering work remaining:** Token generation/storage, email template, two new
  endpoints, and router/schema wiring — substantial, not a small follow-up.
- **Required external/human action remaining:** A product decision on whether/how unverified
  accounts are restricted (not yet decided in any located document).
- **Acceptance criteria:** Not yet specified beyond the one-line scope note in ledger §6.48.
- **Current status:** **PARTIAL.** Schema-only; no verification flow exists.

### Item 7 — `B12` (Copilot approval-queue frontend)

- **Phase:** Revised Phase 6 (Frontend/backend contract completion).
- **Original scope:** Master report §C Phase 6 and §Q.15: a frontend surface for the
  `AgentApprovalQueue` backend concept, which Q.15 explicitly reconciled as "exists in code but has
  zero live callers" — `copilot` constructs its agent with `mode=AgentMode.AUTONOMOUS` at both
  construction sites, so nothing today ever populates an approval queue for a human to act on. Q.15's
  own decision: "build the frontend... but document plainly that it cannot be verified end-to-end...
  until supervised mode has a real caller. Not yet built."
- **Current implementation status, with evidence (uncommitted, untracked per `git status`):**
  - `frontend/app/components/settings/pages/AgentApprovalsPage.vue` (216 lines) — new.
  - `frontend/app/composables/useAgentApprovals.ts` (108 lines) — new.
  - Confirmed **wired**: `frontend/app/plugins/settings.registry.ts:111` —
    `component: () => import('~/components/settings/pages/AgentApprovalsPage.vue')`.
- **Existing test coverage:** None located — no vitest or e2e spec references
  `AgentApprovals`/`useAgentApprovals` anywhere in `frontend/tests/` (checked by grep this pass).
- **Missing functionality:** The UI itself now exists per the files above, closing the literal gap
  Q.15 named. What remains exactly as Q.15 predicted: **no live caller ever constructs an agent in
  `mode="supervised"`**, so this page has no real data to display end-to-end in production today —
  confirmed unchanged this pass (did not re-trace `copilot`'s construction sites, but no commit or
  working-tree change touches `copilot/` for this purpose).
- **Remaining defects:** None found in the new files themselves (not deeply code-reviewed this pass —
  flagged for the implementing/verifying agent).
- **Dependencies on other requirements:** Genuinely blocked on a product decision to actually use
  supervised mode somewhere (not named as any other item in this file) — without that, this page can
  only ever be tested with synthetic data, never a real end-to-end click-through.
- **Required engineering work remaining:** Test coverage; commit; typecheck.
- **Required external/human action remaining:** A decision to give supervised mode a real caller
  (out of scope for this item alone — it's a separate, unscoped product decision).
- **Acceptance criteria:** Page renders, lists pending approvals, approve/reject actions call the
  correct backend endpoints with correct permission gating — all testable with synthetic/seeded data
  even without a live supervised-mode caller.
- **Current status:** **IMPLEMENTED — VERIFICATION PENDING**, with the caveat (carried over
  verbatim from Q.15, still true) that full end-to-end verification against real data remains
  impossible until supervised mode has a live caller.

### Item 8 — E5 extended scope: department/org-scoped browser-level concurrent-authorization-change coverage

- **Phase:** Revised Phase 6 (Frontend/backend contract completion), extending the already-closed
  `E5-frontend` finding.
- **Original scope:** `E5` (RBAC security review) itself is recorded closed — master report §Q.17
  ("E5-backend: substantially complete"), §Q.23/§Q.24 (named browser-security scenarios delivered,
  including `concurrent-authorization-change.spec.ts`). This item is the **residual gap inside that
  closure**, not a reopening of E5 itself.
- **Current implementation status, with evidence:**
  - `frontend/tests/e2e/concurrent-authorization-change.spec.ts` exists (168 lines), **committed** in
    `8291f650` ("fix(ci): repair all 8 broken CI jobs; feat: department-scoped roles + E5 frontend
    scenarios").
  - Grepped its full content this pass for `department|organization|org_admin|scope`: **zero hits.**
    It covers only clinic-scoped custom-role permission changes, not department-scoped (Batch 6,
    ADR 0046) or organization-scoped (Batch 10, ADR 0048 Model B) authorization changes.
  - Batch 6 and Batch 10 (per master report §E.1) both shipped their own **backend** concurrency
    tests (a real two-connection test each, per that section's own description) — but neither
    extended the browser-level e2e spec to match, and Batch 10 in particular (`router_organizations.py`,
    `OrganizationMembersPage.vue`) **postdates** `8291f650` by several commits
    (`c627f8db`/`3add0565`, both later in `git log`), confirming the spec could not have covered it.
- **Existing test coverage:** Backend-only for both department- and org-scoped concurrent changes
  (`test_organization_scoped_rbac.py` per §E.1 Batch 10's row, and Batch 6's "12 new adversarial
  tests... including a real two-connection concurrency test" per the same section). No browser-level
  equivalent for either.
- **Missing functionality:** Two new (or two extended) Playwright scenarios: a department-scope role
  change observed live across two browser contexts, and an organization-membership/role change
  observed the same way.
- **Remaining defects:** None found; this is a coverage gap, not a known defect.
- **Dependencies on other requirements:** Depends on Batch 6 and Batch 10 (both already shipped,
  confirmed complete per §E.1), so nothing blocks starting this now.
- **Required engineering work remaining:** Write the two additional e2e scenarios (or extend the
  existing spec file), following the same `multiclinic@demo.clinic`-style dedicated-fixture pattern
  §Q.24 already established (explicitly, per that section, to avoid mutating `admin@demo.clinic`
  again).
- **Required external/human action remaining:** None identified.
- **Acceptance criteria:** A department-scoped and an org-scoped permission/role/membership change,
  each observed to take effect on a second, already-open browser session without a page reload beyond
  what the existing hard-reload switch mechanism (`useClinic.ts`'s `switchClinic()`, §Q.11/Q.14)
  already provides.
- **Current status:** **PARTIAL.** The base E5 finding is closed; this specific extended-scope
  coverage is not.

### Item 9 — L-1 / L.1 (naming decision + governance-file restoration)

- **Phase:** Revised Phase 7 (Branding, localization, responsive UI).
- **Original scope:** Master report K-2/L-1 (naming contradiction) and L.1 (governance-file
  restoration proposal).
- **Current implementation status, with evidence (independently re-verified this pass, not merely
  trusted from the master report):**
  - `README.md`, `LICENSE`, `SECURITY.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`,
    `MAINTAINERS.md`, `COLLABORATORS.md` — checked with `ls` against the repo root this pass: **all
    seven confirmed absent** from the working tree (and therefore from `main`, since nothing in the
    uncommitted diff adds any of them).
  - `docs/adr/0050-closed-source-no-public-license-grant.md` confirmed present and accepted
    (2026-12-03): "Dentisflow is closed-source, effective immediately. No license is granted to the
    public." This **resolves the license-model ambiguity** (there is no BSL text to restore, no
    Apache conversion date to track) but does **not** resolve the naming question (Dentisflow vs.
    DentistFlow) or restore the other six governance files, none of which were in scope for ADR 0050.
  - No `name:` field or other naming-decision artifact found in `docker-compose.yml`'s current diff
    (checked this pass — see item 11).
- **Existing test coverage:** `scripts/check_no_legacy_branding.py` (confirmed modified in the
  current working tree, 17 lines changed per `git diff --stat`) — this guards against legacy
  "DentalPin" references, not against the unresolved Dentisflow/DentistFlow question, which is a
  forward decision, not a legacy-reference check.
- **Missing functionality:** All seven governance files; a final decision on product spelling.
- **Remaining defects:** None — this is a decision/content gap, not a code defect.
- **Dependencies on other requirements:** The master report's own L.1 explicitly recommends **not**
  restoring `README.md` until the naming decision lands (restoring it now would reintroduce the exact
  ambiguity L-1 documents). `SECURITY.md` is called out as restorable independently, lowest risk.
- **Required engineering work remaining:** None once the decision is made — L.1 already drafted the
  exact attribution text to preserve (Ramon Martinez, Zoltán Dul for `MAINTAINERS.md`; a named
  contributor list for `CONTRIBUTING.md`; the Contributor Covenant 2.1 notice for
  `CODE_OF_CONDUCT.md`).
- **Required external/human action remaining:** The naming decision itself (Dentisflow vs.
  DentistFlow vs. something else), and explicit go-ahead to restore each file, per L.1's own
  "nothing executed without approval" framing.
- **Acceptance criteria:** A stated final name; `README.md` and the 10 locale READMEs restored
  consistent with that name; the other 5 governance files restored per L.1's attribution
  requirements; `scripts/check_no_legacy_branding.py` re-run clean against the restored content.
- **Current status:** **BLOCKED — EXTERNAL ACTION REQUIRED.**

### Item 10 — `B13` (Backup/DR)

- **Phase:** Revised Phase 8 (Infrastructure, security, DR).
- **Original scope:** Master report §C Phase 8 / §L-5: backup tooling + a proven restore path.
- **Current implementation status, with evidence (re-verified this pass):**
  - `backend/app/cli/db.py` confirmed present (the backup CLI).
  - `docs/workflows/backup-restore.md` confirmed present this pass; line 65: *"Suggested rhythm: RPO
    24 h (nightly), RTO ~1 h (restore below)."*
  - **No restore-drill log, PITR/WAL configuration, cross-region replication, one-click-restore
    tooling, or encryption-at-rest configuration was found** — consistent with the master report's own
    finding, independently re-confirmed by `ls`/`grep` this pass rather than taken on trust.
- **Existing test coverage:** None of the "actual end-to-end restore" kind — no automated or manual
  restore-drill artifact (log, screenshot, ticket) located anywhere in the repo.
- **Missing functionality:** A proven, executed restore drill against a disposable environment;
  PITR/WAL; encryption-at-rest; cross-region replication (the last three may be deliberately
  out-of-scope for this project's size — not assessed either way by this pass, flagged for a product
  decision).
- **Remaining defects:** None — this is unproven capability, not a known-broken one.
- **Dependencies on other requirements:** None on the other 11 items in this file.
- **Required engineering work remaining:** Execute one real restore drill against a disposable
  Postgres instance, using the exact procedure this project's own history already established for
  disposable-container verification (per `BASE_SYSTEM_PHASE2_FOUNDATION.md`'s Batch 2 precedent, cited
  in the master report's §O.2); log the result.
- **Required external/human action remaining:** A decision on whether PITR/encryption-at-rest/
  cross-region are in scope for this product at all, before any of that work is estimated.
- **Acceptance criteria:** A documented restore drill, with timing, against a disposable environment,
  producing a recovered, queryable database from a real backup artifact.
- **Current status:** **PARTIAL.**

### Item 11 — `INFRA-dep.docker_identity`

- **Phase:** Revised Phase 8 (Infrastructure, security, DR).
- **Original scope:** Master report §D.4: Compose project/volume naming drift (`dentalpin` vs.
  `dentisflow` vs. an orphaned `dentistflow-verify_*` pair), no `name:` pin in `docker-compose.yml`
  despite the rebranding plan recommending one.
- **Current implementation status, with evidence (re-verified this pass against the live
  working-tree diff, not just the master report's prior claim):**
  - `git diff -- docker-compose.yml` this pass shows the only change is three new `MAILPIT_HOST`/
    `MAILPIT_SMTP_PORT`/`MAILPIT_API_PORT` environment variables (for the SUB-D Mailpit integration
    test work, item 3/4's sibling subsystem) — **no `name:` field was added.**
  - `grep -n "^name:" docker-compose.yml` — confirmed **no hit**, even against the current
    (uncommitted) working-tree state.
  - `container_name: dentisflow-mailpit` is the only explicit container name found in the file —
    inconsistent with the live Compose project still being named `dentalpin` per the master report's
    prior `docker compose ls` finding (not re-run this pass — this pass has no Docker access
    confirmed working; flagged as unverified-this-pass, not re-asserted from the old finding alone).
- **Existing test coverage:** N/A (infrastructure configuration, not application code).
- **Missing functionality:** The `name:` pin itself, and an explicit disposition decision for the
  orphaned `dentistflow-verify_*` volumes (keep/document/remove).
- **Remaining defects:** None beyond the naming drift itself.
- **Dependencies on other requirements:** Logically tied to item 9 (the same naming question) — a
  `name:` pin chosen before the naming decision (item 9) lands risks needing to change again.
- **Required engineering work remaining:** Add `name:` to `docker-compose.yml` once item 9's naming
  decision lands; verify `docker volume ls`/`docker network ls` show zero new resources created by
  the change, per the master report's own closure criteria for this item.
- **Required external/human action remaining:** Per the master report's own closure criteria for this
  exact item: "independent confirmation against every deployment (dev confirmed, prod/Coolify **NOT
  confirmed, no access**)" — this pass also has no production/Coolify access, so this remains
  unresolved by anyone's investigation so far, not just stale.
- **Acceptance criteria:** Authoritative project/container/network/volume ownership documented;
  `name:` pin added only after that confirmation; before/after `docker volume ls`/`docker network ls`
  show zero accidental new resources; orphaned volumes explicitly dispositioned by a human decision.
- **Current status:** **BLOCKED — EXTERNAL ACTION REQUIRED.**

### Item 12 — `E1` (`/health/detailed`)

- **Phase:** Revised Phase 8 (Infrastructure, security, DR).
- **Original scope:** A `/health/detailed` endpoint named only in a `todos.md` wishlist line, per the
  master report's own characterization ("naming/scope question, not a missing capability").
- **Current implementation status, with evidence (re-verified this pass):**
  - `grep -n "health" backend/app/main.py` this pass: only `@app.get("/health")` at line 298 is
    confirmed present. No `/health/detailed` route exists anywhere in `backend/app/main.py`.
  - (The master report additionally cites `/health/ready` at line 306 of an earlier revision of this
    file; this pass did not re-confirm that specific line number, only that `/health/detailed` itself
    does not exist — flagged as a minor unverified detail, not asserted.)
- **Existing test coverage:** N/A — nothing to test.
- **Missing functionality:** The endpoint itself, if a scope decision confirms it's wanted at all
  (dependency checks for DB/Redis/external providers, presumably — not specified anywhere located).
- **Remaining defects:** None — not a regression, never existed.
- **Dependencies on other requirements:** None.
- **Required engineering work remaining:** Trivial once scoped — a small endpoint. The actual
  remaining work is the scoping decision, not the code.
- **Required external/human action remaining:** A decision on whether this is wanted, and if so, what
  it should check.
- **Acceptance criteria:** Not yet specified anywhere.
- **Current status:** **NOT STARTED.**

---

## 4. Verification gaps this pass could not close (honest limitations)

- **No Docker/database access was used or confirmed working this pass** — `alembic heads`/`alembic
  current` were not run (the task's own instructions permit checking them "if applicable," but this
  pass is explicitly read-only and no live backend container was started or confirmed reachable).
  Migration counts above (e.g., "347 migration files across all modules") are filesystem counts, not
  a live `alembic heads` result — flagged for whichever next agent has a running stack.
- **None of the 102 uncommitted working-tree changes were run, tested, typechecked, or linted by this
  pass.** Every "IMPLEMENTED — VERIFICATION PENDING" label above means exactly that: source exists and
  is wired, nothing has been executed to confirm it works.
- **`backend/app/core/auth/router.py` and `backend/app/core/auth/schemas.py`'s modifications were not
  fully traced** beyond confirming they do not yet reference `email_verified_at` (item 6) — both files
  show as modified in `git status` for reasons this pass did not fully attribute. Flagged for the
  next agent rather than guessed at.
- **CI run history (GitHub Actions) was not fetched** — no network call was made this pass.
- **The claim that `container_name: dentisflow-mailpit` is the only explicit container name in
  `docker-compose.yml`** was checked by one targeted grep, not a full line-by-line read of the file.

---

## 5. Recommended next agent per item

Per the task's own framing, this maps each item to whichever of "Agent 02–14" should own it — offered
as a good-faith recommendation only, since (per §0 above) no document confirms an actual 15-agent
roster exists. Numbering below assumes a plausible phase-aligned split; **the next agent should
confirm or renumber this independently** rather than treat it as authoritative.

| Item | Requirement | Recommended owner | Why |
|---|---|---|---|
| 1 | `RBAC-dep.replica_cache` | Agent 03 (Phase 3 closure) | Design-complete, implementation-only remaining; pairs naturally with whoever closes out Phase 3's last loose end |
| 2 | `E3` | Agent 03 (Phase 3 closure) | Same investigation document as item 1; needs only a human decision relayed, not engineering |
| 3 | `SUB-F` (branding/B22) | Agent 05 (Phase 5 integrations) | Part of the Email Integration Program; needs commit + test-run, not new design |
| 4 | `SUB-G` (B24/B26) | Agent 05 (Phase 5 integrations) | Same program, frontend half |
| 5 | `SUB-A`/B21 (Resend) | Agent 05 (Phase 5 integrations) | Net-new provider build, explicitly authorized per ledger §6.48 |
| 6 | `SUB-B` (email verification) | Agent 05 (Phase 5 integrations) | Needs the product decision on enforcement before engineering scoping finishes |
| 7 | `B12` (approval UI) | Agent 06 (Phase 6 frontend/backend contract) | Needs test coverage + commit; end-to-end verification blocked on an unscoped product decision outside any single agent's authority |
| 8 | E5 extended scope | Agent 06 (Phase 6 frontend/backend contract) | Natural extension of the already-closed E5-frontend work |
| 9 | L-1/L.1 (naming/governance) | Agent 07 (Phase 7 branding) | Pure decision + restoration work, no engineering blocked on anything else |
| 10 | `B13` (Backup/DR) | Agent 08 (Phase 8 infra/security/DR) | Needs an actual drill execution, independent of items 11–12 |
| 11 | `INFRA-dep.docker_identity` | Agent 08 (Phase 8 infra/security/DR) | Needs the same human (prod/Coolify access) this pass lacked |
| 12 | `E1` (`/health/detailed`) | Agent 08 (Phase 8 infra/security/DR) | Trivial once scoped; bundle with whichever agent already owns Phase 8's infra items |

---

**End of ledger.** This file, `docs/technical/DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md`, and
`docs/technical/RECONCILIATION_PROGRESS_LEDGER.md` together are the current, authoritative trail for
whoever resumes this program next. No other file was created or modified to produce this document.
