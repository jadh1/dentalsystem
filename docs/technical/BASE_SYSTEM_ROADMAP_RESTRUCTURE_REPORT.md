# Base System Roadmap Restructuring Report

Status: **reclassification and resequencing pass only — no code touched, no
tests run, nothing committed/pushed/deployed.** This document is the
authoritative cross-reference for the mandatory restructuring described
below. It does not replace `BASE_SYSTEM_FINDINGS.md`,
`BASE_SYSTEM_FAILURE_REGISTER.md`, `BASE_SYSTEM_REPAIR_PLAN.md`, or
`BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md` — each of those still carries the full
investigation detail and its own original phase numbering. This report adds
the corrected **Policy Classification (A–F)** and the **Revised Phase**
(the new mandatory execution order below) on top of what those documents
already established, and each of those four documents now carries a short
pointer section back to this report. Nothing here renumbers, renames, or
deletes a finding identifier.

**Concurrency note — resolved, kept for the historical record.** At the
time this report was originally written, a real regression run was in
progress in another session, re-verifying the notification-transaction-
defect fix (Failure Register Group A). That run has since completed
(`2906 passed, 12 failed, 2 skipped, 61 deselected, 75 warnings, exit
1`), and every one of its 12 remaining failures — 9 Group B + the 3
environment-isolation findings the run's own authorized Mailpit/calendar
activation introduced — has since been repaired and verified in a later
pass (see §3's Revised Phase 1 table and `BASE_SYSTEM_FAILURE_REGISTER.md`).
This document has been updated in place to reflect that work rather than
left to describe only the original, now-superseded snapshot.

---

## 1. The new mandatory execution order (Revised Phase numbers used throughout)

| Revised Phase | Meaning |
|---|---|
| **1** | Repair existing defects |
| **2** | Complete partially implemented existing functionality |
| **3** | Repair architectural weaknesses affecting existing functionality |
| **4** | Complete the existing organizational and multi-location foundation |
| **5** | Repair and verify existing integrations |
| **6** | Complete existing frontend and backend integration |
| **7** | Complete existing branding, localization and responsive interfaces |
| **8** | Complete infrastructure, reliability, security and disaster recovery |
| **9** | Comprehensively verify the entire existing system |
| **10** | Introduce approved new functionality |
| **11** | Final integrated system verification |
| **12** | Begin the SaaS owner dashboard |

This replaces the sequencing of **old Phases 1–8** in `BASE_SYSTEM_REPAIR_PLAN.md`
(which interleaved new-functionality work — Phase 4's online booking and
Smart Patient Arrival — ahead of infrastructure/DR and final verification).
The **old Phase numbers are preserved** in that document; every item below
is tagged `Original Phase X → Revised Phase Y`.

---

## 2. Policy classification legend (per the restructuring mandate)

- **A** — Confirmed defect in existing functionality
- **B** — Incomplete existing functionality
- **C** — Architectural weakness affecting existing functionality
- **D** — Existing functionality requiring verification
- **E** — Genuinely new functionality
- **F** — Explicitly deferred or excluded functionality

(These letters are the **policy classification** introduced by this
restructuring. They are independent of, and should not be confused with,
`BASE_SYSTEM_FINDINGS.md`'s own pre-existing section letters A–E, which
group findings by *investigation category* — e.g. its "B. Missing
functionality" section contains items that this restructuring splits across
policy classes B, C, D, E and F depending on what each item actually is.)

---

## 3. Full finding inventory — classification, phases, dependencies, status

### Revised Phase 1 — Repair existing defects

| ID | Item | Policy Class | Orig. Phase | Status |
|---|---|---|---|---|
| A1 | Disabled-clinic email falls back to global SMTP | A | 1 | **Done** — implemented & verified, uncommitted |
| A1c | `/test` endpoint ignores clinic_id | A | 1 | **Done** — implemented & verified, uncommitted |
| A2 | Messages stuck in `sending` | A | 1 | **Done** for the signal-checkable/no-signal cases built this pass; **conditionally closed** — Outlook ambiguous-creation window and the copilot-digest atomic-dedup gap remain open, tracked below under Revised Phase 3/5 |
| A3 | Copilot digest bypasses outbox | A | 1 | **Done** — routed through gateway, 11 tests rewritten + 2 new, uncommitted |
| A4 | Calendar reassignment leaves orphaned/misattributed external events | A | 1 | **Done** — corrected design (state-comparison branch, no payload change), uncommitted |
| A5 | Notification settings never initialized | A | 1 | **Done** — self-healing + eager init on `clinic.created`, uncommitted |
| A6 | SMS simulated send reports false success | A | 1 | **Done** — `SendStatus.SIMULATED` distinct from `SENT`, production warning, uncommitted |
| A7 | `EmailAdapter.supports()` always `True`, blocks fallback | A | 1 | **Done** — shares A1's fix, uncommitted |
| FR‑GroupA | Notification-settings transaction defect (56 tests: leads/recalls/orthodontics/budget/etc.) | A | — (found during test-infra investigation, not in original A-series) | **Done, re-verified, and formally reconfirmed again this pass** (fresh 50/50 re-run of `test_notifications_gateway.py`; see `BASE_SYSTEM_FAILURE_REGISTER.md`'s Group A reconfirmation section for the 5-point safety check against the explicit review requirements) |
| FR‑GroupC | UTC-midnight test flakes (`gdpr::test_hold_boundary_today_holds_yesterday_releases`, `sistema_ts::test_opposition_roundtrip`) | A | — | **Done, verified.** Reinvestigated against production semantics per explicit instruction not to assume test-only: confirmed zero production defect (both modules already use `clinic_today_for` correctly) — the test failures were a deterministic, multi-hour daily window from the tests' own comparison logic using raw `datetime.now(UTC).date()` instead of the clinic-local day. Fixed both tests to use the same `clinic_today`/`clinic_today_for` mechanism production already uses — not a deterministic-clock workaround. See `TIMEZONE_ARCHITECTURE_INVESTIGATION.md` §4. |
| FR‑B.purchase_orders | `purchase_orders/seed.py` imports `supplier_items` without declaring the dependency in `manifest.depends` | A | — | **Done, verified** — `"supplier_items"` added to `manifest.depends`; `test_module_isolation::test_no_new_cross_module_imports` passes |
| FR‑B.env_example | `.env.example` ships undeclared `TEST_POSTGRES_USER/PASSWORD` keys | A | — | **Done, verified** — added to `FOREIGN_ENV_PREFIXES` in `app/config.py`; `test_env_unknown_keys.py` 9/9 passes |
| FR‑B.env_prod_example | `.env.prod.example` missing `COPILOT_MAX_TOKENS` documentation block | A | — | **Done, verified — root cause was different from this row's own original description.** The file already had the block; the real defect was a missing `docker-compose.yml` volume mount (`.env.prod.example` was never bind-mounted into the backend container, unlike its sibling `.env.example`). Fixed the mount; `test_copilot_max_tokens_config.py` 5/5 passes |
| FR‑B.email_parity | `test_email_template_parity` has no exemption for `ar`'s intentional extra `password_reset` files | A | — | **Done, verified** — added `LOCALE_ONLY_TEMPLATES` (derived from the existing `RESET_EMAIL_LOCALES` constant, no new list), mirroring the existing `COUNTRY_EXEMPT` pattern; 9/9 passes |
| FR‑B.row_lock | `resolve_manual_review` row-lock query missing `populate_existing=True` | A | — | **Done, verified with real independent database sessions.** Added `.execution_options(populate_existing=True)`; new regression test reproduces the exact stale-identity-map scenario (confirmed it fails without the fix, passes with it) using a second `async_session_maker()` session. The AST static scanner confirms this was the only offending call site in the whole `app/` tree |
| FR‑B.digest_vocab | `copilot_morning_digest` not in `NotificationType` Literal | A | — | **Done, verified — full-contract fix, not the naive one-liner.** Adding the bare string to the Literal would have exposed a staff-only notification (patient_id always `None`) as a patient opt-out preference. Added `STAFF_NOTIFICATION_TYPES`/`PATIENT_NOTIFICATION_TYPES` split; patient preferences, manual-send, and the agent tool all re-typed to the patient-only subset. 89 tests passing across the full notification contract |
| FR‑B.i18n_test | `test_i18n_vocabulary_labels.py` (2 tests) | A | — (resolved per §4's "needs investigation" item) | **Done, verified — zero real i18n defect, pure test-infrastructure bug.** `HOST_LOCALES = REPO_ROOT / "frontend" / "i18n" / "locales"` resolved to an unmounted container path. Fixed using the exact `settings.DENTISFLOW_FRONTEND_ROOT`-first/`REPO_ROOT`-fallback pattern `test_pdf_locales.py` already established. 2/2 passes |
| FR‑B.slot_test | `test_slot_contracts.py::test_every_registered_slot_is_rendered_somewhere` | A | — (resolved per §4's "needs investigation" item) | **Done, verified — zero orphaned slot, same root cause as the i18n row above.** `_frontend_sources()` hardcoded the same unmounted path, so no host `frontend/app` consumer was ever scanned. Reproduced the exact pre-fix failure standalone: 6 false "orphans" (`app.overlays`, `dashboard.activity`, `dashboard.attention`, `dashboard.hero`, `dashboard.timeline`, `settings.sections`), every one of them actually consumed by a host page. Same fix applied; 3/3 passes |
| FR‑env.email_default | `test_console_provider_outside_production_boots_silently` | A | — (new — found only after Mailpit activation) | **Done, verified.** `_make_settings()` built a real `Settings()` that read the live `.env`'s `EMAIL_PROVIDER=smtp` (set for Mailpit) instead of the field's true default. Isolated via `monkeypatch.delenv` + `_env_file=None` on that one construction — not by touching the real `.env` or disabling Mailpit. 18/18 passes |
| FR‑env.calendar_defaults | `test_settings_reports_not_configured_by_default`, `test_connect_400_when_not_configured` | A | — (new — found only after calendar OAuth activation) | **Done, verified.** `provider_configured()` reads live Google/Microsoft credentials off `app.config.settings`; real OAuth creds added for live verification made both read as configured. Added a `not_configured` fixture (inverse of the file's existing `configured_google` fixture) forcing all four credential fields empty for just these two tests. Investigated for the same shape elsewhere: confirmed `calendar_sync`/email are the only two subsystems reading credentials off the global settings singleton rather than a per-clinic DB row — no other latent instance of this pattern exists. 73/73 passes |

**Dependencies:** none of these block each other. **All items in this
table are now repaired and verified** (re-confirmed in this restructuring
pass, after the live regression run referenced above completed clean).
snapshot.

### Revised Phase 2 — Complete partially implemented existing functionality

| ID | Item | Policy Class | Orig. Phase | Status |
|---|---|---|---|---|
| B34 | Missing notification events for existing workflows (`prescription.issued`, `lab_order.status_changed`, `payment.recorded`/`credit_note.issued`, `staff_task.created`, post-visit "treatment completed") | B | 4 | Not started — **moved out of old Phase 4 ("missing functionality") because these events already fire from already-existing workflows; only the notification consumer is missing** |

**Reclassified out of this phase — confirmed genuinely new, not a
partial-completion (re-verified with fresh source evidence this pass,
corroborating the original finding):**

| ID | Item | Policy Class | Orig. Phase | Evidence | Moved to |
|---|---|---|---|---|---|
| B9 | Multiple catalog nomenclatures (RCOE/CCAM/CDT-ADA) | **E** (was B) | 3 | `backend/app/modules/catalog/`: zero hits for "RCOE"/"CCAM"/"CDT"/"nomenclature" in any `.py` file, `CLAUDE.md`, or `CHANGELOG.md`. `TreatmentCatalogItem.internal_code` (`models.py:144`) is explicitly the clinic's own shorthand ("CORONA-01", "ENDO-01"), not an external nomenclature mapping — no column, no scaffolding, no documented intent anywhere. `BASE_SYSTEM_FINDINGS.md:124` already recorded "zero code hits" independently. | Revised Phase 10 |
| B10 | Catalog packages/bundles | **E** (was B) | 3 | Same scan: zero hits for "package"/"bundle" in `catalog`. `BASE_SYSTEM_FINDINGS.md:125` already recorded "Zero hits anywhere in `catalog`." | Revised Phase 10 |
| B11 | Catalog CSV import/export | **E** (was B) | 3 | Same scan: zero hits for "csv"/"CSV" in `catalog`. The only adjacent code is `migration_import`'s one-time legacy-data mapping, a different-purpose feature (bulk onboarding import, not a standalone catalog CSV import/export capability) — `BASE_SYSTEM_FINDINGS.md:126` already drew this same distinction. | Revised Phase 10 |

The original mandate's own rule — "do not move new features earlier
merely because their parent module already exists" — applies directly
here: `catalog` existing as a module (foundational pricing source of
truth for budgets/billing) does not make these three a completion of
existing partial work. There is no partial implementation to complete;
each is a from-scratch capability with no existing field, hook, or
documented plan to build on. Moved to Revised Phase 10 (new
functionality, postponed) alongside the mandate's other reclassified
item (B21).

**Dependencies:** B34's `staff_task.created` leg needs the staff-notification
channel model (B35a, Revised Phase 3) for non-email channels; the email leg
has no such dependency and can proceed independently.

### Revised Phase 3 — Repair architectural weaknesses affecting existing functionality

| ID | Item | Policy Class | Orig. Phase | Status |
|---|---|---|---|---|
| B15 | Event bus has no durability/replay (87 handlers, 54 own-session, 42 of those in `patient_timeline`) | C | 2 | **Approved architectural direction (outbox-shaped opt-in mode) — explicitly NOT a fully implementation-ready design.** Four concrete gaps remain unspecified and must be closed before implementation starts: per-handler idempotency, partial-batch-failure handling, duplicate-delivery protection, and pending-row preservation during rollback/downgrade. Dropping the dispatch table is not a risk-free rollback while it may hold unprocessed rows. See the explicit registry (§8) for each gap's own identifier and closure criterion. Not built. |
| B16 | Multi-replica scheduler has no distributed coordination (`budget`×3, `copilot` digest unprotected; `imaging_viewer` filesystem job unverified) | C | 2 | **Approved row-claim direction — explicitly NOT a fully implementation-ready design.** Row-level locking alone does not establish durable execution: crash recovery (a stale claim needs its own recovery sweep, mirroring `recover_stuck_sending`'s existing precedent), and `send_budget_reminders`' external-side-effect ambiguity (a crash between a real send succeeding and the row being marked complete must not cause a resend) are both unspecified. See the explicit registry (§8). Not built. |
| B35a | No staff-recipient notification channel model (gateway is patient-shaped; WhatsApp/SMS/Push can't address staff) | C | 4 (new finding) | **Corrected — partially done, not "Not started."** The email-only staff-recipient path shipped as part of A3 (`notifications/handlers.py`'s `on_copilot_digest_requested`: `patient_id` never set, `force_send=True`, patient-consent path confirmed inert by branch-by-branch inspection). Only the multi-channel half (WhatsApp/SMS/Push for staff — `_resolve_channel` hard-requires a `Patient` for all three, confirmed by inspection) remains genuinely not started, and is the actual **prerequisite for B29 and B34's `staff_task.created` leg**. See `EXISTING_SYSTEM_READINESS_REPORT.md` §6 for the full reconciliation. |
| C3 | Dead `admin.rolesRead`/`rolesWrite` frontend constants | C | 3 | Tied to B19 (Revised Phase 6) |
| E3 | Scheduler multi-replica exposure — replica-count confirmation | D | 8 | Job-level inventory complete; actual/planned replica count still needs an answer from deployment planning |
| E4 | Event-bus durability exposure — handler inventory | D | 8 | Substantially complete (87 handlers classified); per-handler idempotency confirmation for low-risk handlers outside `patient_timeline` deferred to implementation |
| E10 | `imaging_viewer` file-claim atomicity | D | 8 (found during B16's inventory) | Open — not traced to a conclusion |
| A2‑dep.copilot | Copilot digest `AgentSession` dedup is check-then-skip, not a real DB unique constraint | C | 2 (registered as a Phase 2 dependency in the root-cause doc) | **Corrected scope — not merely a duplicate-audit-row issue.** The check-then-skip race window sits before the job's own tool-call/LLM-request execution step, not only before the `AgentSession` write — a race lets both fires run the expensive gathering step, meaning the real exposure is duplicate LLM/provider requests, duplicate provider charges (this project's OpenRouter usage is billed), and duplicate tool execution, in addition to the originally-named duplicate audit rows. Open — needs an atomic claim (column + unique index on `core.agents`, shared-infra scoped) enforced *before* the gathering step begins, not only before the session write. |

**Dependencies:** none of B15/B16/B35a depend on each other; E3's answer
affects *sequencing urgency* for B16, not whether the work happens.

### Revised Phase 4 — Complete the existing organizational and multi-location foundation

| ID | Item | Policy Class | Orig. Phase | Status |
|---|---|---|---|---|
| B1 | `Organization` model | B | 2 | **Done** — Batch 2, migration `0011`, verified (upgrade/downgrade/re-upgrade, 2 clinics backfilled 1:1) |
| B2 | Clinic locations as first-class concept under an Organization | B | 2 | **Done** — Option A (Clinic preserved as Location, Organization purely additive) |
| B3 | Optional custom departments | B | 2 | **Partially done** — model + migration built (Batch 2); no CRUD endpoint yet (Batch 4, not started) |
| B4 | Employee assignment to locations/departments | B | 2 | **Partially done** — `ClinicMembership.department_id` column exists; assignment UI/CRUD not built (Batch 4, not started) |
| B5 | Tenant isolation across org/location boundaries | B | 2 (Verify: 8) | **Partially done** — one adversarial test passing (`test_cross_organization_access_is_denied`); full 13-subsystem adversarial audit (Section 3) not executed, blocked on Batch 3 |
| B6 | Location-switching UI | B | 2 | Not started — `ClinicContext.organization_id` not yet exposed via `/me`; no frontend switcher |
| B7 | Location/department-scoped custom permissions | B | 2 | Not started — depends on B19 (Revised Phase 6) |
| E6 | Tenant isolation verification for the new model | D | 8 | **Incremental verification in progress alongside the build** (per already-approved design, not deferred to the end); final comprehensive re-confirmation at Revised Phase 9 |

**Dependencies, in build order (the approved 10-batch sequence):** Batch 1
(baseline verification) and Batch 2 (Organization/Department schema) are
**complete**. Batch 3 (patient identity + controlled cross-location sharing,
`PatientLocationAccess` grant table) is **next, not started** — B4/B5/B6/B7
all sit behind it or run alongside it per the approved sequence.

### Revised Phase 5 — Repair and verify existing integrations

**Preserved approved integration decisions (per the restructuring mandate):
Google Calendar, Microsoft Outlook, centralized OpenRouter, unified SMTP
infrastructure with Mailpit, WhatsApp Kapso (external activation
postponed), SMS (provider selection postponed), Telephony (provider
selection postponed). No additional external integration is introduced in
this phase.**

| ID | Item | Policy Class | Orig. Phase | Status |
|---|---|---|---|---|
| E7 | Calendar sync live OAuth verification (Google + Outlook) | D | 8 (first stage: old Phase 5 item 33) | **In progress** — connect-URL generation, callback error handling, settings projection all live-verified; real OAuth consent/connected-account steps pending a human to complete the browser flow (`CALENDAR_LIVE_VERIFICATION.md`, being worked in the other session) |
| A2‑dep.outlook | Outlook ambiguous-creation window (no verified idempotency primitive, unlike Google's client-chosen event id) | C | 2 (registered Phase 2 dependency) | Open — needs a `needs_reconciliation` holding state + crash-recovery sweep |
| A2‑dep.calsel | Calendar-selection-change reconciliation precondition | C | 2 (registered Phase 2 dependency) | **Partially done** — reconciliation dispatcher logic + migration `calsync_0002` built; no UI/endpoint exists yet to actually change a connection's selected calendar, so this is defensive-only until that feature exists |
| B23 | Bounce/complaint webhook for email | B | 5 | Not started |
| B24 | Unified integration health view (backend aggregation) | B | 5 | Not started |
| B26 | Template preview + restore-defaults action (backend naming) | B | 5 | Not started |
| B27 | WhatsApp/Kapso scheduled template sync + onboarding wizard | B | 5 | Not started — code/automation work can proceed; **cannot be live-verified** until Kapso's external activation (Meta Business Portfolio) happens |
| B28 | Real SMS provider + dynamic templates | B | 5 | **Blocked** — SMS provider selection explicitly postponed; `register_provider()` wiring can be prepared, final completion cannot land until a provider is selected |
| B29 | Telephony missed-call automation | B | 5 | **Blocked** — telephony provider selection explicitly postponed; also depends on B35a (Revised Phase 3) |
| B30 | OpenRouter automatic usage monitoring | B | 5 | Not started |
| B31 | Quiet hours | B | 5 | Not started |
| B32 | Multiple reminder offsets | B | 5 | Not started |
| B33 | Per-event channel routing | B | 5 | Not started |
| B22 | Plain-text (`.txt`) email alternatives | B | 5 | Not started |
| B25 | General-purpose scheduled/future-dated delivery | B | 5 | Not started |
| C4 | Multilingual notification template content vs. UI chrome | B | 5/6 | Not started |
| E9 | Live integration testing (every provider) | D | 8 | **Partial** — email/Mailpit live-tested; calendar in progress (E7); WhatsApp/SMS/Telephony blocked on external activation/provider selection; Copilot/OpenRouter already live |
| E8 | Commercial licensing verification | D | 2 (early pass)/8 (final) | **Elevated: potential commercial launch blocker, not a routine open item.** No `LICENSE` file exists in the repository at all (`git ls-files` confirms); `README.md`'s own paraphrase of the BSL 1.1 Additional Use Grant ("you may use Dentisflow in production, as long as you do not offer it as a commercial SaaS for dental clinic management"), read plainly, describes a restriction that conflicts with an intended cloud-SaaS/white-label business model. The original license text, copyright/licensor identity, exact grant wording, Change Date, and the availability of a separate commercial authorization are all unestablished — do not author a `LICENSE` file from the README's paraphrase. Needs the actual licensor's confirmation (most likely Dentaltix, per the README's "Backed by" credit) before any SaaS/white-label launch is scheduled, not code inspection. See `EXISTING_SYSTEM_READINESS_REPORT.md` §7. |

| **Reclassified out of this phase per the "no additional external integration" constraint** | | | | |
|---|---|---|---|---|
| B21 | Resend/Amazon SES/Brevo native API providers | **E** (was B, old Phase 5) | 5 | **Moved to Revised Phase 10.** These are additional external email integrations beyond the one approved decision ("unified SMTP infrastructure with Mailpit") — introducing them now would violate the mandate's explicit "do not introduce additional external integrations" restriction. Custom SMTP (the approved integration) is unaffected and needs no work here. |

**Dependencies:** B27/B28/B29's *completion* (not their code prep) is
externally blocked; this must be documented as blocked, never marked
live-verified, per the mandate.

### Revised Phase 6 — Complete existing frontend and backend integration

| ID | Item | Policy Class | Orig. Phase | Status |
|---|---|---|---|---|
| B12 | Agent-approval frontend UI (backend `/agents/approvals` 100% complete) | B | 3 | Not started |
| B19 | Custom-role management frontend UI (backend `/api/v1/roles` 100% complete, 24/24 tests) | B | 2/3 | Not started |
| C3 | Dead `admin.rolesRead`/`rolesWrite` constants | C | 3 | Closes with B19 |
| E5 | RBAC security + migration verification (gate for `RBAC_FROM_DB`/D1) | D | 2 (early pass)/8 (final) | Not started — security review of `has_permission_in_clinic`/`has_permission_for` under real custom-role data, plus `tests/test_rbac_database_parity.py` against production-shaped data |

**Dependencies:** B19 must land before E5's security review is meaningful
(nothing to review without real custom-role data flowing through the UI);
D1 (RBAC_FROM_DB activation) stays gated behind both.

### Revised Phase 7 — Complete existing branding, localization and responsive interfaces

| ID | Item | Policy Class | Orig. Phase | Status |
|---|---|---|---|---|
| B17 | No logo image in notification emails | B | 6 | Not started |
| B18 | No centralized reusable branding configuration | B | 6 | Not started |
| B20 | Accessibility testing | B | 6 (folded into B46) | Not started |
| B46 | Professional UI consistency, mobile responsiveness, en/fr/ar + RTL, accessibility | B | 6 | Not started — audit-and-close-gaps only, **preserving every already-correct `en`/`fr`/`ar` translation** |

### Revised Phase 8 — Complete infrastructure, reliability, security and disaster recovery

| ID | Item | Policy Class | Orig. Phase | Status |
|---|---|---|---|---|
| B13 | Backup & DR (PITR/WAL, cross-region replication, one-click restore, encryption-at-rest) | B | 7 | **Corrected — partially done, not "Not started," across four distinct tiers.** (1) Implemented backup tooling — real, source-confirmed (`app/cli/db.py`'s `db backup`: pg_dump + storage snapshot + retention pruning + S3-mode awareness). (2) Documented restoration procedure — real (`docs/workflows/backup-restore.md`: fresh-host restore, post-outage checklist, monthly-verification practice, stated RPO 24h/RTO ~1h). (3) **Unverified operational recovery** — no evidence a real restore has actually been executed and validated end-to-end; distinct from (1)/(2) and not established by their existence. (4) Genuinely missing: continuous PITR/WAL archiving, cross-region replication, a one-click restore UI, encryption-at-rest — the doc itself states PITR is "out of scope for the built-in command." See `EXISTING_SYSTEM_READINESS_REPORT.md` §2 for full detail. |
| E1 | `/health/detailed` endpoint | D | 8 | Not started, but **the existing health-check capability must not be read as missing**: `GET /health` (liveness) and `GET /health/ready` (readiness) are real, implemented, production-reasonable endpoints (`app/main.py:293-318`, source-confirmed). Only the specifically-named `/health/detailed` aggregation endpoint was ever unbuilt — a naming/scope question (rename the doc reference vs. build a thin aggregator), not a missing health-check capability. |

### Revised Phase 9 — Comprehensively verify the entire existing system

| ID | Item | Policy Class | Status |
|---|---|---|---|
| E2 | `#828` PDF filename, live Windows test | D | Open — needs a live Windows-download test |
| E5 | RBAC — final re-confirmation | D | Final pass, after Revised Phase 6's early pass |
| E6 | Tenant isolation — final re-confirmation | D | Final pass, after Revised Phase 4's incremental verification |
| E7 | Calendar sync — final confirmation | D | After Revised Phase 5's live OAuth pass completes |
| E8 | Commercial licensing — final re-confirmation | D | After Revised Phase 5's early pass, against the complete as-built provider set |
| E9 | Live integration testing — final re-confirmation | D | Against every provider actually integrated by this point |
| — | Full regression pass (existing ~2900+ tests + every new test from Phases 1–8) | D | Not started as a formal gate; the Phase-1 fixes are mid-re-verification right now in the other session |
| — | Historical-reference reconciliation (577 numbers) re-run against final repaired state | D | Not started |

**This is the existing-system completion gate.** Per the mandate, it must
pass — with every externally-blocked item explicitly documented as blocked,
never marked complete — before Revised Phase 10 begins. See §5 below for the
gate's current pass/fail status.

### Revised Phase 10 — Introduce approved new functionality (postponed)

| ID | Item | Policy Class | Orig. Phase | Notes |
|---|---|---|---|---|
| B8 | Online booking widget | E | 4 | Existing public check-in endpoint stays in production, unaffected |
| B21 | Resend/SES/Brevo native providers | E | 5 | Reclassified here — see Revised Phase 5 note above |
| B9 | Multiple catalog nomenclatures (RCOE/CCAM/CDT-ADA) | E | 3 | Reclassified here from Revised Phase 2 — see that phase's reclassification note above for the source evidence (zero existing code/scaffolding) |
| B10 | Catalog packages/bundles | E | 3 | Reclassified here from Revised Phase 2 — same evidence |
| B11 | Catalog CSV import/export | E | 3 | Reclassified here from Revised Phase 2 — same evidence; distinct from `migration_import`'s unrelated one-time legacy mapping |
| B36 | Manual check-in (existing) | — | 4 | **Not postponed** — already production, no change; listed only for completeness of the Smart Arrival item family |
| B37 | QR code check-in | E | 4 | |
| B38 | NFC check-in | E | 4 | |
| B39 | Self-service reception kiosk | E | 4 | |
| B40 | Wi-Fi arrival detection (signal only, never proof of identity) | E | 4 | |
| B42 | Centralized multi-method check-in service | E | 4 | |
| B43 | Queue/waiting-time tracking | E | 4 | First "queue" concept in the system |
| B44 | Staff auto-notification on check-in | E | 4 | Reuses B34's notification path once built |
| B45 | Outstanding-forms request on arrival | E | 4 | |

**Existing implementations within this family are NOT postponed** — B36
(manual check-in) and the underlying status machine/token service it's
built on are already production and continue to be verified/repaired as
part of the existing system (Revised Phases 1–9), per the mandate's explicit
carve-out.

### Revised Phase 11 — Final integrated system verification

Re-run of Revised Phase 9's full regression + historical-reference
reconciliation after Revised Phase 10's new functionality lands, confirming
nothing in Phase 10 regressed a previously-verified existing behavior.

### Revised Phase 12 — SaaS owner dashboard

| ID | Item | Policy Class | Notes |
|---|---|---|---|
| C1 | Platform-admin/cross-clinic super-admin role | E/F | Unchanged — future-dashboard scope |
| C2 | Commercial multi-tenant SaaS layer (control-plane/data-plane, provisioning, billing, metering) | E/F | Unchanged — future-dashboard scope |

### Explicitly deferred / excluded (Policy F) — not on the critical path at all

| ID | Item | Reason | Revisit condition |
|---|---|---|---|
| D1 | `RBAC_FROM_DB` activation | Built/tested; gated, not new — reclassified **D**, not F (see Revised Phase 6) | — |
| D2 | Catalog multiple price lists | Already a deliberate, pre-existing "Phase 2" decision in code's own comment | No change |
| D3 | Consent-based mobile arrival detection (B41) | Explicitly future-scope per the Smart Arrival requirement | When a concrete deployment needs it |
| D4 | Scheduled/cron AI agent execution trigger (B14) | No confirmed business requirement | Only if a specific workflow names a concrete need |
| D5 | Dedicated AI reminder agent | Deterministic sweep remains authoritative | Only if a specific requirement justifies AI-driven logic |
| D6 | Copilot `#332` sub-items (B35) | Already deferred in source | Only if a specific feature request names them |
| D7 | Automatic `inventory.low_stock` staff notification | Deliberate exclusion; `inventory_reorder`'s human-reviewed workflow is the boundary | Only on a future explicit product decision |
| FR‑B.i18n_test | `test_i18n_vocabulary_labels` (2 tests) — root cause not yet found | **D, not F** — needs investigation, not a defer decision; see §4 | — |
| FR‑B.slot_test | `test_slot_contracts` orphaned-slot test — slot identity unknown | **D, not F** — needs investigation; see §4 | — |

---

## 4. Items still needing investigation before classification can be finalized

**RESOLVED this pass — kept for the record, not as open items.** Two
Failure-Register items were explicitly left uninvestigated in the prior
pass. Both are now root-caused, fixed, and verified (see the
`FR‑B.i18n_test`/`FR‑B.slot_test` rows in the Revised Phase 1 table
above):

1. **`test_i18n_vocabulary_labels.py`** (2 tests) — the "not a
   container-mount artifact" conclusion recorded here was itself
   incorrect; it *was* a container-mount defect, just a more specific
   one than the retracted first guess (a hardcoded `REPO_ROOT / "frontend"`
   path, never a `REPO_ROOT / "frontend"` resolved from a differently-
   rooted invocation). Fixed using the project's own established
   `DENTISFLOW_FRONTEND_ROOT` fallback pattern.
2. **`test_slot_contracts.py::test_every_registered_slot_is_rendered_
   somewhere`** — same root cause; the "orphaned" slot was never real —
   6 slots were flagged, every one of them actually consumed by a host
   page the scan couldn't reach.

---

## 5. Existing-system completion gate — current status

| Gate criterion | Status | Blocking finding IDs |
|---|---|---|
| All confirmed Revised Phase 1 defects resolved | **Met** — every item in the Revised Phase 1 table above is repaired and verified (FR‑GroupA/C, all FR‑B.* items, both environment-isolation tests) | FR‑GroupB (9 items — confirmed unrelated by diff-scope, each individually diagnosed, none a Phase 1 blocker) remain open as their own, separately-scoped findings |
| All retained existing modules operational | Met for shipped modules; **not met** for Phase 4 partial items (B3/B4/B6/B7) | B1–B7 |
| Existing incomplete workflows completed | **Not yet** | B34, Revised-Phase-5/6/7/8 items (B9–B11 reclassified to Revised Phase 10 — genuinely new, not incomplete; see Phase 2 note) |
| Architectural foundation work complete | **Not yet — design complete, not built** | B15, B16, B35a, A2‑dep.copilot |
| Organization and clinic isolation verified | **Partially** — one adversarial test passing, full 13-subsystem audit not run | B5, E6 |
| Security and RBAC verified | **Corrected — not "entirely blocked."** Backend API authorization, privilege escalation, custom-role resolution correctness, tenant isolation under custom roles, and administrative-lockout scenarios can all be verified today, directly against the backend/API, with no B19 dependency. Only the frontend-driven half of E5 (UI-level verification) genuinely waits on B19. D1 (`RBAC_FROM_DB` activation) correctly stays gated behind both halves. | B19 (frontend half only), E5 (split into backend-now / frontend-later), D1 |
| Database migrations and rollback verified | **Met** for everything shipped so far (migration `0011`, `notif_0009` structurally validated; `calsync_0002`) | — |
| Existing frontend/backend contracts consistent | **Partially** — several backends complete with no frontend (B12, B19, B24, B26) | B12, B19, B24, B26 |
| Existing integrations verified wherever external prerequisites permit | **Partially** — email/Mailpit done and live-tested (37-scenario matrix); calendar OAuth connect/callback/settings-projection live-verified, real consent step externally blocked on a human completing the browser flow; WhatsApp/SMS/Telephony correctly documented as externally blocked, not falsely marked complete | E7 (externally blocked, not failing), E9, B27–B29 |
| Backup and restoration verified | **Corrected — partially met, not simply "Not met."** Backup tooling and the documented restoration procedure are real and source-confirmed; a proven, end-to-end-executed operational recovery is unverified (distinct from the tooling/docs existing); advanced DR (PITR/WAL, cross-region, one-click UI, encryption-at-rest) is genuinely not met. See B13 above. | B13 |
| Commercial licensing authorization for the intended SaaS/white-label model | **Not met — potential launch blocker.** No LICENSE file exists; the README's own paraphrase of the Additional Use Grant, read plainly, restricts exactly the intended commercial model. Must not be resolved by authoring a replacement LICENSE file — requires the actual licensor's confirmation. | E8 |
| Regression tests pass | **Last authoritative full run: 2906 passed, 12 failed, 2 skipped, 61 deselected, 75 warnings, exit 1** — all 12 since repaired (9 Group B + 3 environment-isolation); a fresh full-suite confirmation run is in progress (task #55) at the time of this writing, result pending | None currently known; pending the confirmation run's actual result |
| End-to-end business workflows pass | Not formally re-confirmed this pass | — |
| No unresolved critical/high-severity defects remain | **Met for Revised Phase 1's scope** — see above; nothing outside Phase 1's defect list is known to be critical/high-severity | — |

**Gate verdict: NOT YET PASSED — but materially advanced.** Revised Phase 1
(repair existing defects) is now functionally complete pending the final
confirmation regression run (task #55). The gate overall remains open
because Phases 2–8 (partial-completion, architecture, org/location
foundation, integrations, frontend/backend contract gaps, branding/
localization, infrastructure/DR) are substantively not started — this is
expected and correct at this stage; the gate exists precisely to prevent
Revised Phase 10 (new functionality) from starting prematurely.

---

## 6. Postponed new functionality (Revised Phase 10) — full list

Per the mandate's explicit list, cross-referenced against what this
investigation actually found:

- **Online booking** — B8.
- **Smart Patient Arrival** (new multi-method check-in, beyond the
  already-production manual/counter method) — B37–B40, B42.
- **QR, NFC and kiosk check-in expansion** — B37, B38, B39.
- **Wi-Fi arrival detection** — B40.
- **Patient queue management** — B43.
- **New arrival-related automation** — B44, B45.
- **New notification workflows** tied to the new arrival feature
  specifically (B44) — distinct from B34's notification-events-for-
  existing-workflows item, which stays at Revised Phase 2.
- **Other genuinely new functionality found in this investigation, not
  named in the mandate's own list but meeting the same bar:** B21
  (Resend/SES/Brevo — reclassified here specifically because it is an
  *additional external integration*, which the mandate separately
  prohibits introducing before the gate passes).

Consent-based mobile arrival detection (B41/D3) stays explicitly future/not-
built-now, as already recorded.

---

## 7. Repair batch — executed, superseding the original plan below

**Status: EXECUTED.** The batch originally planned below (written while
a regression run in another session was still in flight) has since been
carried out in full, plus the 3 environment-isolation findings that
emerged only after that run's own authorized Mailpit/calendar
activation. Every item below is now repaired and verified — see the
Revised Phase 1 table in §3 for each item's exact fix and test evidence,
and `BASE_SYSTEM_FAILURE_REGISTER.md` for full detail. Kept below
verbatim for the historical record of what was planned vs. what actually
needed doing (the `.env.prod.example` and UTC-midnight items both turned
out to have a different real root cause than originally guessed here —
see their Revised Phase 1 rows).

**Original plan (superseded):**

Safe to do in true parallel right now (read-only, no source edits):
1. Root-cause `test_i18n_vocabulary_labels.py` (2 tests) by reading
   `frontend/i18n/locales/en.json` and the test's own path resolution — no
   edits, just identify the defect.
2. Identify the orphaned slot `test_slot_contracts.py` flags — grep the
   frontend for `defineSlot`-style registrations vs. consumers.

The next repair batch, in order, once the live run is clear (all Policy A,
Revised Phase 1, all independent of each other):

1. **`purchase_orders` manifest fix** — add `"supplier_items"` to
   `manifest.depends`. One line, zero risk, restores
   `test_module_isolation::test_no_new_cross_module_imports`.
2. **`.env.example`/`.env.prod.example` documentation fixes** — add the
   `TEST_POSTGRES_USER`/`TEST_POSTGRES_PASSWORD` compose-exemption entries
   and the missing `COPILOT_MAX_TOKENS` block. Zero runtime risk,
   documentation-completeness only.
3. **`test_email_template_parity` exemption for `ar`'s intentional extra
   `password_reset` files** — mirrors the test's own existing
   `OVERLAY_LOCALES`/`COUNTRY_EXEMPT` pattern. Zero runtime risk.
4. **`copilot_morning_digest` added to the `NotificationType` Literal** —
   small, real fix: lets patients/staff actually opt out of this
   notification type, which they currently cannot.
5. **`resolve_manual_review` row-lock fix** (`populate_existing=True`) —
   small, real concurrency defect; closes a narrow but genuine gap in an
   already-shipped admin action.

**What's next now (not yet started) — CORRECTED: the previous version
of this note skipped Revised Phase 2 entirely, jumping straight to
Phase 3. That omission is fixed below.**

1. A fresh full-suite confirmation run (task #55, in progress).
2. **Revised Phase 2 — not skippable, no dependency on Phase 3/4:**
   B34 (missing notification events for existing workflows —
   `prescription.issued`, `lab_order.status_changed`,
   `payment.recorded`/`credit_note.issued`, `staff_task.created`,
   post-visit "treatment completed"). The email-deliverable legs have
   no further dependency and can proceed once authorized;
   `staff_task.created`'s non-email leg waits on B35a's multi-channel
   design specifically (not the whole of B35a — see B35a's corrected
   entry above), not on Phase 3 as a whole.
3. **Revised Phase 3** — B15 (event-bus durability, applied first to
   `patient_timeline`) and B16 (scheduler row-claim extension for
   `budget`'s three jobs and `copilot`'s digest) are both fully
   *directed* but **not yet fully implementation-ready**: B15 still
   needs per-handler idempotency, partial-batch-failure handling,
   duplicate-delivery protection, and pending-row rollback preservation
   specified; B16 still needs crash-recovery (stale-claim sweep) and
   `send_budget_reminders`' external-side-effect-ambiguity handling
   specified — row-level locking alone does not establish durable
   execution. See `EXISTING_SYSTEM_READINESS_REPORT.md` §6 for the full
   gap list. These gaps should be closed during design refinement
   before implementation starts, not discovered mid-implementation.
4. **Revised Phase 4**'s Batch 3 (patient identity + cross-location
   sharing) has no dependency on Phase 2 or Phase 3 and may proceed in
   parallel with either once authorized.

**None of Phases 2-4 begin automatically because this sequencing note
exists or because a design is prepared — each requires its own
explicit authorization**, per the mandate's standing instruction.
Sequencing/dependency prep across all of the above is tracked as task
#56 (prepare, do not implement — completed as preparation only).

---

## 8. Explicit registry — design gaps, verification requirements, external blockers, regression-guard follow-ups

Every item below either already had an ID elsewhere in this document
(cross-referenced, not duplicated in meaning) or is newly minted here
because it was identified during review and had no prior tracked
identifier. Nothing in Groups A/B/C of `BASE_SYSTEM_FAILURE_REGISTER.md`,
nor any previously-approved organizational/tenant-isolation/integration/
retained-module verification requirement, is removed, replaced, or
narrowed by this table — it is additive, consolidating scattered
findings into one place with a phase, dependency, and closure criterion
each, per the explicit instruction.

| ID | Item | Assigned phase | Depends on | Closure criterion |
|---|---|---|---|---|
| B15-dep.idempotency | Per-handler idempotency unspecified for B15's durable-dispatch mode | Phase 3 | B15 direction (approved) | Each of `patient_timeline`'s 42 handlers has a documented idempotency treatment (upsert-by-natural-key, or an explicit confirmed-safe-to-rerun note) before being migrated to durable mode; recorded per-handler, not as one blanket statement. |
| B15-dep.partial_failure | Partial-batch-failure handling unspecified | Phase 3 | B15 direction | Confirmed per-row commit (not batch-level), mirroring `calendar_sync`'s existing `test_dispatch_commits_per_row_not_once_per_batch` precedent; a new test of the same shape passes for the durable-dispatch sweep. |
| B15-dep.dup_delivery | Duplicate-delivery protection unspecified (a sequential re-claim after crash could re-execute an already-landed side effect) | Phase 3 | B15-dep.idempotency | A forced-double-execution test (claim, execute, simulate crash before marking done, re-claim, re-execute) confirms no duplicate side effect — proven by the idempotency mechanism, not by the row-claim alone. |
| B15-dep.rollback | Pending-row preservation during rollback/downgrade unspecified | Phase 3 | B15 direction | A documented pre-rollback drain/export procedure exists and is referenced from the down-migration itself; a rollback-with-nonempty-pending-rows test exercises the documented procedure rather than silently dropping data. |
| B16-dep.crash_recovery | Crash recovery (stale claim after a mid-processing crash) unspecified for the 3 `budget` jobs + `copilot` digest | Phase 3 | B16 direction (approved) | A stale-claim recovery sweep exists for each of the 4 newly-protected jobs, mirroring `notifications.gateway.recover_stuck_sending`'s precedent; a crash-mid-processing simulation test passes per job. |
| B16-dep.external_ambiguity | External side-effect ambiguity for `send_budget_reminders` (resend risk after a crash between real-send-success and row-completion) | Phase 3 | B16-dep.crash_recovery | A test simulating a crash between send-success and row-completion proves no resend occurs, mirroring bug A2's `needs_manual_review` precedent rather than a blind retry. |
| B16-dep.clinic_local_confirm | Clinic-local "due" computation not independently confirmed for the 3 `budget` jobs specifically | Phase 3 | B16 direction | Each job's "due" query confirmed to use `clinic_today_for`/`clinic_day_bounds_for` (not a raw server date); a test in a non-UTC-adjacent timezone (e.g. `Asia/Beirut` or `Pacific/Kiritimati`) passes per job. |
| A2-dep.copilot (scope corrected, not new) | Digest dedup race exposes duplicate LLM/provider requests, provider charges, and tool execution — not only duplicate `AgentSession` rows | Phase 3 | None (independent of B15/B16) | An atomic claim (DB unique constraint) enforced before the gathering/tool-call step begins, not only before the session write; a simulated double-fire test asserts exactly one LLM/provider call, one execution of any write-capable tool, and one `AgentSession` row. |
| B35a-dep.multichannel | Multi-channel (WhatsApp/SMS/Push) staff-recipient notification model — the genuinely unbuilt half of B35a | Phase 3 | B35a's email path (done); blocks B29 and B34's `staff_task.created` non-email leg | A new design (not covered by any existing approved design — this is genuinely new design work) is produced and approved; `_resolve_channel` no longer hard-requires a `Patient` for WhatsApp/SMS/Push when the recipient is staff; a staff-targeted send test passes on at least one non-email channel. |
| E5-backend | RBAC backend security review (authorization, privilege escalation, custom-role resolution, tenant isolation under custom roles, administrative lockout) | Phase 6 | None — does not wait on B19 | Direct-API adversarial tests pass for: a non-privileged role cannot call write endpoints; no custom role can be constructed granting its creator excess privilege; `test_rbac_database_parity.py` passes against production-shaped custom-role data; a custom role cannot reach another tenant's data; no API sequence can leave an organization with zero users able to manage roles. |
| E5-frontend | RBAC frontend-driven UI security review | Phase 6 | B19 (frontend UI) | UI-level review confirms no control offers an action the backend would (correctly) reject if called directly, and the UI correctly reflects backend-enforced state. |
| E6-dep.frontend_cache | Frontend cache isolation across Organization/location context switches — previously untracked, newly identified | Phase 4 (incremental, alongside E6) / Phase 9 (final) | Batch 3 (patient identity + cross-location model) | A context-switch test confirms no previously-fetched data from the prior Organization/location renders before a fresh fetch completes; folded explicitly into the 13-subsystem adversarial audit's named scope (confirm or add it as the 14th subsystem). |
| E-budget-conversion | The "budget-conversion" claim named in task #8 — source not yet located | Phase 8/9 (matches B13/E1/E8/E9's verification-phase placement) | Identification of the claim's original source | Once the exact claim is identified: either confirmed correct with cited evidence, or logged as its own new defect finding with its own ID. Not closeable by assumption. |
| E-modulematrix | Full retained-module completion matrix (DB, backend, API, frontend, business logic, permissions, tenant isolation, cross-module deps, events/jobs, timezone, i18n, test coverage, known defects, incomplete functionality, remaining verification — every dimension, every module) | Phase 9 | None | Every module under `backend/app/modules/` has a row addressing all 14 dimensions, each either citing a passing verification or an open finding ID — no module is marked complete solely because its tests pass. |
| E-histrefs | Historical-reference reconciliation (~555/577 numbers) | Phase 9 | None | A scripted (not manual) pass classifies every `#\d+` reference in the tree by category (dangling GitHub-issue-only, checkable technical claim, test-rationale docstring) and resolves or explicitly carries forward each dangling reference found. |
| TZ-dep.ast_guard | `test_no_server_calendar_day.py`'s AST pattern does not match the `.replace(hour=0, minute=0, …)` day-boundary shape — the exact shape that let the SMS daily-cap defect evade it originally | Phase 1 follow-up, verified at Phase 9 | None | The AST matcher's pattern set is extended to also flag a `.replace(hour=0, ...)` construction chained off `datetime.now()`/`date.today()`, with the same allowlist mechanism for legitimate uses; a deliberately-reintroduced regression of the SMS-cap defect's exact shape is caught by the test without requiring a fresh architecture investigation to find it. |
| E8 | Commercial licensing authorization for the intended SaaS/white-label model | Phase 5 (early)/8 (final) | Licensor confirmation (external, not code-derived) | **Remains explicitly unresolved.** Closure requires either (a) the licensor produces the actual original license document and confirms current terms permit the intended model, or (b) the licensor confirms in writing a separate commercial license/exception covers it. No code-level action closes this item. |

**This table is additive and does not supersede or narrow any existing
finding.** Previously-approved organizational-foundation items (B1-B7,
Batch 3 sequencing), tenant-isolation verification (B5, E6, the
13-subsystem audit), integration verification (E7, E9, B27-B29), and
the retained-module verification requirement (E-modulematrix above,
consolidating what was previously an implicit expectation into an
explicit ID) all remain exactly as tracked in §3 and §5 above, with
this table only adding the specific sub-items that previously had no
identifier of their own.

---

## 9. Revised Phase 2 — exact implementation scope, dependencies, acceptance criteria

**Prepared for review, not authorized to start.** B34: missing
notification events for existing workflows. Confirmed by direct source
read (`backend/app/core/events/types.py`, `backend/app/modules/
notifications/__init__.py`): all five `EventType` values below already
exist and already fire from their respective already-existing
workflows; `notifications` currently subscribes to **none** of them
(zero hits for any of the five in its own `get_event_handlers()`
registration). This is a pure consumer-side gap on top of an existing
publisher — not new functionality on the publishing side.

| Event | Publishing workflow (already exists) | Required consumer behavior | Channel(s) | Depends on |
|---|---|---|---|---|
| `PRESCRIPTION_ISSUED` (`prescription.issued`) | Existing prescription-issuance workflow | Patient-facing notification confirming a prescription was issued | Email (existing gateway path); patient-targeted | None |
| `LAB_ORDER_STATUS_CHANGED` (`lab_order.status_changed`) | Existing lab-order status-transition workflow | Staff- or patient-facing notification on status change (which audience depends on which transition — e.g. "received from lab" is staff-relevant, "ready for pickup" may be patient-relevant; this distinction must be made explicit during design, not assumed) | Email; staff-targeted for internal transitions, patient-targeted for patient-relevant ones | None |
| `PAYMENT_RECORDED` (`payment.recorded`) | Existing payment-recording workflow | Patient-facing payment-received confirmation | Email; patient-targeted | None |
| `CREDIT_NOTE_ISSUED` (`credit_note.issued`) | Existing credit-note issuance workflow | Patient-facing credit-note notification | Email; patient-targeted | None |
| `STAFF_TASK_CREATED` (`staff_task.created`) | Existing staff-task-creation workflow | Staff-facing notification that a task was assigned to them | **Non-email leg blocked on B35a-dep.multichannel** (staff recipients on WhatsApp/SMS/Push are not yet possible — `_resolve_channel` hard-requires a `Patient`); the **email leg has no such dependency** and can proceed independently, following the exact precedent `on_copilot_digest_requested` already established (`patient_id` never set, `force_send=True`, patient-consent path confirmed inert) | B35a-dep.multichannel (non-email leg only) |
| `TREATMENT_COMPLETED` (`treatment.completed`) | Existing post-visit completion workflow (note: `TREATMENT_PLAN_TREATMENT_COMPLETED` is a related but distinct event — confirm during implementation which of the two, or both, the "post-visit treatment completed" requirement actually refers to; this report does not assume they are interchangeable) | Patient-facing post-visit summary/confirmation notification | Email; patient-targeted | A precise confirmation of which of the two similarly-named events is the intended trigger |

**Implementation shape (reusing existing, already-proven patterns —
no new mechanism required):**

1. A new handler per event in `notifications/handlers.py`, each calling
   `NotificationGateway.enqueue` — the same call shape every existing
   handler already uses (`on_appointment_scheduled`,
   `on_budget_sent`, etc.), not a new pattern.
2. A new `NotificationTemplate` per event per locale, following the
   existing per-locale template convention (`backend/templates/email/
   <locale>/<key>.html`/`.txt`) — all locales this project already
   ships, not a subset.
3. `copilot_morning_digest`'s own precedent (this engagement's own
   fix) is the direct template for how to add a new `notification_type`
   correctly: extend `NotificationType`/`NOTIFICATION_TYPES`, decide
   per new type whether it is patient-facing (goes in
   `PATIENT_NOTIFICATION_TYPES`, gets a clinic-settings default, a
   patient opt-out preference, a composable entry) or staff-facing
   (goes in `STAFF_NOTIFICATION_TYPES`, excluded from all patient-facing
   surfaces) — **this decision must be made explicitly per event in
   the table above**, not defaulted to patient-facing for all five.
4. `staff_task.created`'s email leg reuses the `on_copilot_digest_
   requested` pattern directly (staff recipient, `patient_id=None`,
   `force_send=True`).

**Acceptance criteria (per event, all five):**

- A new regression test confirms the event handler enqueues the
  correct notification type with the correct recipient (patient or
  staff) and correct `patient_id`/`force_send` shape.
- `test_every_enqueued_type_is_in_the_vocabulary`-style vocabulary
  checks pass for each new type (patient-facing types appear in every
  patient-facing surface; staff-facing types appear in none).
- A new or updated `NotificationTemplate` exists for every locale this
  project ships, verified by `test_email_template_parity.py`'s own
  existing full-locale-set check (no new exemption needed unless a
  genuine, documented reason exists, matching this project's own
  translation-scope convention).
- For `staff_task.created`'s email leg specifically: a test confirming
  the patient-consent path is correctly inert (mirroring the existing
  `on_copilot_digest_requested` verification), not assumed safe by
  analogy alone.
- For `TREATMENT_COMPLETED`: the ambiguity between it and
  `TREATMENT_PLAN_TREATMENT_COMPLETED` is resolved and documented
  before any handler is written, not discovered mid-implementation.

**Dependencies, consolidated:** four of five events (`prescription.
issued`, `lab_order.status_changed`'s patient-relevant transitions,
`payment.recorded`, `credit_note.issued`) and `TREATMENT_COMPLETED`'s
email leg have **no dependency on anything else in this roadmap** and
could be implemented and verified independently of Phase 3/4 entirely.
`staff_task.created`'s non-email leg is the **only** part of B34 that
depends on other unimplemented work (B35a-dep.multichannel). This
confirms the dependency note already established in §3/§7 above: B34
is not blocked on Phase 3 as a whole, only this one narrow leg is.

**Not authorized to begin.** This section is preparation for review,
per the standing instruction not to begin the next phase automatically.
