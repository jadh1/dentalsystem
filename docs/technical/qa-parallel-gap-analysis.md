# Parallel QA gap analysis

Read-only investigation, run alongside the in-progress QA infrastructure installation
(ReportPortal / Semgrep bring-up) without touching any file, container, or Git state those
processes depend on. Nothing below was fixed, modified, or executed against a live environment —
every finding is a **documented gap**, not a confirmed defect, unless marked otherwise. Per the
task's own rule: an untested possibility is never classified as a confirmed defect here.

Scope covered: the 8 investigation areas requested, each with file/code evidence, existing
coverage (if any), the missing scenario, how to verify it, and priority with rationale.

---

## 1. Route catalog review — missing critical user journeys

Source: `frontend/tests/e2e/route-catalog.ts` (128 entries, CI-frozen by
`route-catalog-freshness`).

| Finding | Evidence | Assessment |
|---|---|---|
| `clinical_notes`, `odontogram`, `periodontogram`, `patient_timeline` have **no entries** in the catalog | `grep -E "clinical_notes\|odontogram\|periodontogram\|patient_timeline" frontend/tests/e2e/route-catalog.ts` → zero hits | **Not a gap** — verified these four modules have no `frontend/*/pages/` directory at all (`find backend/app/modules/{clinical_notes,odontogram,periodontogram,patient_timeline}/frontend -path "*pages*"` → empty for all four). They render as tabs/components inside `/patients/:id`, which *is* catalogued (`kind: dynamic`). Reporting this as a non-finding rather than a false "missing route." |
| `/patients/:id`'s tabs are a single catalogued entry, but nothing visits each tab individually | `accessibility.spec.ts`'s `resolveDynamicPath` (lines ~135-165) resolves `/patients/:id` to one concrete patient and scans it once, in whatever tab is active by default; `smoke-patient-detail.spec.ts` asserts only "identity visible" + "at least one interactive element in `main`" — no per-tab assertion | **Real gap.** The odontogram chart, periodontogram chart, clinical-notes editor, and timeline each render complex, module-specific DOM (canvas/chart widgets, forms) that is never individually scanned by axe-core or smoke-tested for presence. `smoke-patient-detail.spec.ts`'s own docstring says its purpose is to catch "half the tabs render empty" — but its assertion (any one interactive element anywhere in `main`) would still pass even if 3 of 4 tabs were blank, as long as one wasn't. |
| No end-to-end route for the full clinical→financial chain | Searched `route-catalog.ts` for a single page that chains appointment → treatment → invoice → payment — none exists (each lives on its own route: `/appointments`, `/patients/:id` (treatment), `/invoices/new`, `/payments`) | Expected, not a gap — these are legitimately separate screens in this app's design. Relevant for §2's workflow test, not a routing defect. |
| `setup.spec.ts` is the only spec requiring `E2E_FRESH=1` / an uninitialized DB | `docs/technical/e2e-testing.md` §"Prerequisites" | Confirms the main suite runs against seeded data only — consistent with the rest of this report; no gap, just a scoping note for anyone adding first-run tests. |

**Priority:** Medium — the missing per-tab a11y/smoke coverage is real but each tab's own
business logic is otherwise covered by backend pytest; this is a UI-completeness gap, not a
correctness one.

**Verification steps (not yet executed):** extend `smoke-patient-detail.spec.ts` to click each
tab (`odontogram`, `periodontogram`, `clinical notes`, `timeline`) and assert tab-specific content
(e.g. a canvas element for charts, a note list for clinical notes) before/after switching; extend
`accessibility.spec.ts`'s dynamic-route handling to scan `/patients/:id` once per tab rather than
once per route.

---

## 2. Complete dental workflow mapping: patient → appointment → exam → treatment plan → invoice → payment

| Stage | Module | Backend evidence | E2E evidence | Gap |
|---|---|---|---|---|
| Patient registration | `patients` | `backend/tests/modules/patients/` (several files, incl. import/verification) | `smoke-patient-detail.spec.ts` (read path only) | No E2E *create*-patient flow — only `agenda-quick-patient-create.spec.ts` covers creation, and only via the appointment-quick-create modal, not the dedicated `/patients` "new patient" form. |
| Appointment booking | `agenda` | 13 top-level `test_appointment_*.py` files (transitions, conflicts, timezones, ICS, cabinet lifecycle, override audit — no dedicated `backend/tests/modules/agenda/` dir, but coverage is real, just organized at top level) | `agenda-quick-patient-create.spec.ts` | Booking-only E2E (no reschedule/cancel E2E flow found — only unit/API-level in `test_appointment_transitions.py`). |
| Clinical examination / charting | `odontogram`, `periodontogram`, `clinical_notes` | Backend test dirs exist for `odontogram`; `periodontogram.spec.ts` is a dedicated E2E spec | `periodontogram.spec.ts` only — no odontogram-specific or clinical-notes-specific E2E spec found (`find frontend/tests/e2e -iname "*odontogram*"` → none; `*clinical-notes*` → none) | Odontogram (the more central clinical screen per the module list) has **no browser-level spec at all** — only periodontogram does. |
| Treatment plan | `treatment_plan` | `backend/tests/test_treatment_plan.py` + reversal suite (`test_treatment_reversal.py`, 10 tests per CLAUDE.md) | None found (`find frontend/tests/e2e -iname "*treatment-plan*"` → none) | No E2E treatment-plan creation/activation flow, despite it being the hinge between clinical work and billing. |
| Budget/quote | `budget` | extensive backend coverage | `budget-new-quote-modal.spec.ts` | Covered. |
| Invoice | `billing` | extensive backend coverage (F3-F5 program) | `invoice-new-modal.spec.ts` | Covered for creation; no E2E for the invoice-from-budget or invoice-edit paths despite both having dedicated routes (`/invoices/from-budget/:budgetId`, `/invoices/:id/edit`). |
| Payment | `payments` | extensive backend coverage | `payments-new-patient-search.spec.ts` | Covered for the search step only — no E2E asserting a payment actually posts and the invoice balance updates. |

**No single E2E spec walks the full chain end-to-end** (create patient → book appointment →
chart a treatment → build a plan → invoice → collect payment). Each link is tested in isolation
(mostly at the backend level, which is appropriate per this project's documented E2E philosophy —
see `docs/technical/e2e-testing.md`, "deliberately narrow — smoke only"), but there is no single
test that would catch a *chain-level* regression (e.g., a treatment-plan item's amount failing to
carry through to the invoice line in the live UI, as opposed to via direct API calls in pytest).

**Priority:** High for the odontogram E2E gap specifically (it's the single most central clinical
screen and has zero browser-level coverage); Medium for the full-chain E2E, consistent with this
project's own documented choice to keep E2E "smoke only" and let pytest own business-logic depth.

---

## 3. Missing RBAC test scenarios, all five roles

Source: `backend/app/core/auth/permissions.py` (`admin`, `dentist`, `hygienist`, `assistant`,
`receptionist`), `frontend/tests/e2e/rbac.spec.ts`, `custom-role-management.spec.ts`,
3× `concurrent-authorization-change*.spec.ts`.

| Role | E2E nav coverage | Gap |
|---|---|---|
| `admin` | 16 spec files use `role: 'admin'` (mostly as the acting user for setup, not as the subject of an RBAC assertion) | Admin is the acting role everywhere but never has its own "sees everything" nav assertion the way hygienist/receptionist/dentist do in `rbac.spec.ts`. Low priority — the wildcard permission (`admin: ["*"]`) makes this the least likely role to regress silently. |
| `dentist` | `rbac.spec.ts` — full clinical nav asserted | Covered. |
| `hygienist` | `rbac.spec.ts` — read-only clinical + scheduling asserted | Covered for nav visibility only — no assertion that write *actions* are actually disabled/hidden within a visible page (e.g., can a hygienist still see an invoice action button that should be hidden). |
| `receptionist` | `rbac.spec.ts` — front-desk nav asserted | Same caveat as hygienist. |
| `assistant` | **Zero** — `grep -rl "role: 'assistant'" frontend/tests/e2e/` returns no files | **Real, confirmed gap.** The `assistant` role exists in `ROLE_PERMISSIONS` with no core grants (identical shape to hygienist/receptionist) but has never been instantiated in a single E2E test. Nothing currently verifies what an assistant's sidebar looks like or what they can/can't reach. |

**Additional structural gap:** every existing RBAC spec tests **nav-link visibility**, not
**in-page action gating**. A role that can see a page (e.g. invoices) but shouldn't be able to
perform a specific action on it (edit/void/delete) has no E2E coverage verifying the action
control itself is hidden or disabled — only that the page's top-level link appears/doesn't appear.
Backend-side permission enforcement is separately and thoroughly tested per CLAUDE.md's own RBAC
section, so this is a UI-regression gap specifically, not a security gap (a hidden-but-reachable
button would still be rejected server-side).

**Priority:** High for the `assistant` role gap (zero coverage for an entire role is a clean,
high-confidence finding); Medium for the action-level-gating gap (defense in depth, not a live
vulnerability given backend enforcement).

**Verification steps:** add an `assistant`-role `describe` block to `rbac.spec.ts` mirroring the
existing three; for action-gating, pick one concrete case (e.g. `hygienist` on `/invoices` — if
reachable at all — asserting the "new invoice" button is absent) and confirm against
`backend/app/core/auth/permissions.py`'s actual grant for that role before writing the assertion.

---

## 4. Multi-tenant isolation & authorization test scenarios

Source: 67 backend test files matched by `tenant|cross_clinic|cross_tenant` (previous pass),
`test_tenant_scope_convention.py`, `test_organization_scoped_rbac.py`.

| Area | Coverage | Gap |
|---|---|---|
| Clinic-level isolation (`clinic_id` scoping) | Broad — 67 files, plus `test_tenant_scope_convention.py`, which (per its name and the project's own stated convention of enforcing `clinic_id` filtering on every query) appears to be a static/structural check rather than a per-module behavioral test | Not independently re-verified this pass what `test_tenant_scope_convention.py` actually asserts (static AST-style check vs. runtime) — flagged as **unverified**, not a gap, pending a direct read of that file. |
| Organization-level isolation | `test_organization_scoped_rbac.py` exists | Only one dedicated file found for the organization layer (vs. 67 for clinic-level) — given ADR 0048's org-membership model is relatively new (per CLAUDE.md's own financial-architecture section noting org-membership seeding gaps), this layer looks comparatively thin. |
| Frontend-side tenant isolation | `clinic-switching.spec.ts` exists | Covers the *switching* UX; does not appear (by name) to assert that data from clinic A never flashes/leaks during the switch — worth a targeted check given this is exactly the kind of race a UI-only test can catch that pytest cannot. |
| Cross-tenant IDOR (direct object reference across clinics) | Backend tests assert `clinic_id` filtering broadly | No E2E spec found that attempts to navigate directly to another clinic's resource URL (e.g. `/patients/:id` for a patient belonging to a different clinic) as a browser-level IDOR check — this class of test exists at the API/pytest layer per the broad tenant-isolation count, but not as a browser navigation attempt specifically. |

**Priority:** Medium — the backend-level foundation is clearly strong (67 files); the gaps here
are about *which layer* catches a regression (browser vs. API) rather than whether isolation
exists at all.

---

## 5. Financial accuracy scenarios: currency, rounding, tax, discounts, refunds, reconciliation

| Area | Coverage | Gap |
|---|---|---|
| Currency decimal precision (USD/LBP/KWD) | Strong — `frontend/tests/composables/useCurrency.test.ts`, `backend/tests/test_currency.py` | Covered, per CLAUDE.md's own documented convention. |
| Letter-code currency position (en/es/fr/ar) | Strong — dedicated regression tests per CLAUDE.md's CUR-03 entry | Covered. |
| Tax/VAT | `test_taxation_enforcement.py`, `test_taxation_default_migration.py`, module-specific (`india_gst`, `sdi_it`) | `test_taxation_enforcement.py` is **currently being modified by another concurrent session** (seen in `git status` this pass) — not reviewed in detail to avoid stepping on in-progress work; flagged as **unverified pending that session's completion**, not claimed as a gap. |
| Discounts | **Only one file found**: `backend/tests/modules/billing/test_invoice_item_clear_discount.py` | Thin. That file appears (by name) to cover clearing a discount on an invoice item, not applying one, not budget-level discounts, and not the interaction between a discount and tax calculation order (apply-discount-then-tax vs. tax-then-discount) — a classically easy-to-get-wrong sequencing question this search found no dedicated test for. |
| Refunds | 6 files across modules (`test_refund_aware_summaries.py`, `test_reports_refund_aware.py`, `test_payment_refund.py`, `test_refund_lifecycle.py`, plus reconciliation-adjacent notification tests) | Reasonably covered. Note open findings DF-73 through DF-76 (the "Finance" category below) are specifically refund/credit-note edge cases *already filed* against this exact area — so this isn't an undiscovered gap, it's a known, already-tracked risk surface. |
| Reconciliation | `test_webhook_reconciliation.py`, `test_domain_create_delete_reconciliation.py` | Both are **notifications/webhook** reconciliation, not **payment/bank** reconciliation. No file found matching payment-to-bank-statement or card-settlement reconciliation testing by name, despite CLAUDE.md documenting a real "card-clearing reconciliation equation" as part of the F4 financial-architecture work — worth a direct check once that program's own test file names are confirmed (not done this pass to avoid duplicating the other session's active financial work). |

**Priority:** High for the discount-sequencing gap (tax-on-discounted-vs-full-amount is a common,
high-impact correctness bug class and current coverage is a single, narrowly-named file); Medium
for payment/bank reconciliation (real risk, but likely already in scope of the in-progress
financial-architecture program rather than a net-new gap).

---

## 6. Clinical-data integrity & validation scenarios

| Area | Coverage | Gap |
|---|---|---|
| Odontogram | Backend test dir exists; **zero E2E** (§2 above) | Real gap, already noted in §2. |
| Periodontogram | `periodontogram.spec.ts` (E2E) + backend tests; **two already-filed open findings**: DF-21 ("Two users can close the same periodontal chart") and DF-22/DF-23 (timeline event ordering) | Already tracked — see §8. |
| Clinical notes | No dedicated E2E; DF-66 already filed ("A stale draft edit can change a prescription after issuance") | Partially tracked via DF-66, but that's prescriptions specifically, not clinical notes' own draft/edit conflict behavior generally — worth confirming whether a parallel draft-conflict risk exists in clinical notes itself. |
| Patient medical alerts | DF-64 already filed ("Critical systemic disease omitted from alerts without a medical-context row") | Already tracked. |
| Document/record integrity on patient restore | DF-65 already filed ("Restoring a patient reactivates previously deleted documents") | Already tracked. |

**Observation:** most of the concrete clinical-data-integrity risk surface this pass would have
flagged as a "missing scenario" **is already captured** in the DF-01..DF-100 static-audit backlog
(Clinical/Records category). The highest-value next step here is verification of those findings
(§8), not generating new hypotheses — new speculative findings would duplicate work already
in flight.

**Priority:** Low for *new* findings in this area (the backlog already covers it well); High for
*verifying* DF-21/22/23/64/65/66 specifically, since they're clinical-safety-adjacent.

---

## 7. Existing test review — gaps without modification

No test file was edited or executed this pass. Static review only:

- **`agenda` module has no `backend/tests/modules/agenda/` directory** — initially looked like a
  zero-coverage module. **Corrected on inspection**: 13 `test_appointment_*.py` files live at
  `backend/tests/` top level instead, covering transitions, conflicts, timezones, ICS, cabinet
  lifecycle, and override audit. This is an organizational inconsistency (every other module's
  tests live under `backend/tests/modules/<name>/`) worth flagging to whoever owns test-layout
  conventions, but it is **not a coverage gap** — reporting it as such would have been the exact
  "untested possibility classified as confirmed defect" mistake this task warns against.
- **Low test-file-count modules** (2 files each): `contacts`, `copilot`, `imaging_ai`,
  `inventory_reorder`, `lab_orders`, `medical_reference`, `medication_catalog`, `orthodontics`,
  `patient_segments`, `payroll`, `purchase_orders`, `recall_reminders`, `sms_gateway`,
  `staff_attendance`, `supplier_items`, `supplier_ratings`, `suppliers`, `treasury`,
  `treatment_consumables`. File *count* alone doesn't establish thin coverage (a module can be
  genuinely simple), so this is listed as a **candidate list for a follow-up depth review**, not
  a finding in itself — each would need its actual test content read against its router's
  endpoint list to confirm or dismiss.
- **`rbac.spec.ts`'s own docstring** already self-documents its scope limit ("Backend-side
  permission enforcement has its own pytest coverage; this file verifies the UI...") — consistent
  with and confirming §3's action-gating gap rather than contradicting it.

---

## 8. Prioritized DF-01–DF-100 reproduction checklist

All 79 currently-open issues retain their existing `qa:needs-investigation` label and GitHub
issue state — nothing below changes any issue's lifecycle status. This is a proposed **reproduction
order**, grouped by blast radius, for whoever runs the verification pass (Task #9 of the parallel
installation track).

| Priority | Category | Issues | Rationale |
|---|---|---|---|
| **P0** | Finance | DF-73, DF-74, DF-75, DF-76, DF-77, DF-78, DF-79, DF-80 (#74-81) | Direct financial-correctness risk (credit/refund double-counting, receivables visibility, duplicate earned-entry linkage) — highest cost if real and un-reproduced. |
| **P0** | Clinical safety | DF-21, DF-22, DF-23, DF-64, DF-66 (#21-23, 64, 66) | Patient-data/clinical-safety adjacent (concurrent chart closure, alert omission, post-issuance prescription mutation). |
| **P1** | Scheduling/Calendar | DF-26, DF-27, DF-67 through DF-72, DF-81 (#27-28, 67-72, 81) | Appointment/calendar correctness — user-visible, moderate blast radius, no direct financial exposure. |
| **P1** | Records | DF-65 (#65) | Deleted-document reactivation — data-integrity, single issue. |
| **P2** | Communications | DF-82 through DF-100 (19 issues, #83-101) | Largest single cluster (19 of 79 open issues). Mostly reliability/retry-classification edge cases in notification delivery — real but lower blast radius than Finance/Clinical; good candidate for batch verification once a reproduction harness exists (many share the same "concurrent claim/lock" or "retry classification" shape, so one harness likely covers several at once). |
| **P2** | B-series backlog (#20-62 that are DF-19/20, DF-33/34/36-40/44-60) | ~30 issues | **Note:** several of these read as *missing features* rather than *defects* on title alone — e.g. DF-47 "Patients cannot book through the reviewed QR flow," DF-48 "Parallel treatment code systems lack a registry," DF-49 "Treatment bundles lack a package definition." These should be triaged first for **defect vs. feature-gap** classification before attempting reproduction — a "repro" for a feature that doesn't exist yet isn't meaningful. This triage question should go back to whoever owns the DF backlog before spending verification time on this group. |

**None of the above were reproduced this pass** (read-only scope) — this is a proposed order, not
a verification result.

---

## What was and wasn't done this pass

**Inspected:** `route-catalog.ts`, `accessibility.spec.ts`, `smoke-patient-detail.spec.ts`,
`rbac.spec.ts`, `custom-role-management.spec.ts`, `concurrent-authorization-change*.spec.ts`,
module directory listings (backend + frontend) for 4 modules with no routes, backend test
directory file counts, targeted greps for refund/reconciliation/discount/tax test files, and the
full list of 79 open `DF-*` GitHub issues with titles.

**Verified by direct evidence (file exists / grep match / directory listing):** the
clinical_notes/odontogram/periodontogram/patient_timeline route omission being correct (no pages
dir), the `assistant` role's zero E2E coverage, the single-file discount test surface, the
`agenda` module's test files being real but differently located.

**Explicitly left unverified, not fabricated:** `test_tenant_scope_convention.py`'s actual
assertion style; current content of `test_taxation_enforcement.py` (being edited by another
session); whether the 19 low-file-count modules listed in §7 are genuinely thin or just simple;
any runtime/browser reproduction of any DF issue.

**Git/Docker/CI state:** nothing was staged, committed, stashed, reset, or checked out; no
container was started, stopped, or rebuilt; no CI workflow file was touched; no package was
installed. `git status` before and after this pass shows only the same pre-existing modifications
from other concurrent sessions (`CLAUDE.md`, `backend/app/modules/budget/service.py`, three
`notifications` files, `test_taxation_enforcement.py`) — none of which this pass read in enough
detail to act on, by design.
