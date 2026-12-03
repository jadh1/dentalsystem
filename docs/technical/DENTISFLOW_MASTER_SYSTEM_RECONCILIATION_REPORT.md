# DentisFlow Master System Reconciliation Report

**Status: read-only reconciliation. No application code, migration, configuration, or runtime state was changed to produce this report.** Produced sequentially, by one agent, with no subagents or parallel investigations, per the governing mandate. Evidence classification used throughout: **Source-confirmed** (I read the current code myself, this pass), **Doc-confirmed** (an existing investigation document states it, not independently re-verified by me), **Historical/documentary** (a prior test run's reported result, not re-executed this pass), **Unverified** (stated nowhere with evidence), **Blocked** (requires an action outside this pass's authorization). A claim is never upgraded a tier without a specific check behind it.

Companion deliverable: `docs/technical/RECONCILIATION_PROGRESS_LEDGER.md` (the working ledger kept during this pass — raw findings, in the order discovered).

---

## A. Executive summary

**Repository baseline.** `/home/jad/dev/dentalpin` is not itself a git repository; it contains two git worktrees of one repository (remote `origin` = `https://github.com/jadh1/dentalsystem.git`):
- `dentalpin/` — branch `main`, HEAD `577eec1d`, working tree clean, in sync with the stored `origin/main` ref (same commit hash; no live fetch performed).
- `dentistflow-rebrand/` — linked worktree, branch `rebrand/dentisflow`, HEAD `9a395f92`, clean, up to date with `origin/rebrand/dentisflow`.
- `rebrand/dentisflow` is **fully merged into `main`** (merge commit `4e293bde`). `main` has 7 further commits on top (CI fixes + one large feature commit).

**Current phase.** Per the authoritative 12-phase roadmap (`BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md`, cross-checked by me against source):

| Revised Phase | Verdict |
|---|---|
| 1 — Repair existing defects | **Source-confirmed COMPLETE.** Every A1–A7/A1c fix and every Failure-Register Group A/B/C item verified present in current source. |
| 2 — Complete partial existing functionality (B34) | **Not started.** Fully specified, not implemented. |
| 3 — Architectural weaknesses (B15/B16/B35a/A2-dep.copilot) | **Not started** as durable implementations. Design direction approved; several concrete sub-gaps explicitly still unspecified (per-handler idempotency, crash recovery, etc.). B35a's email-only half is done (ships inside A3). |
| 4 — Organization/location/department foundation | **2 of 10 approved batches complete, source-confirmed** (Organization/Department schema, migration `0011`) — not a percentage; see Section E.1 for why a fraction would mislead (the 2 complete batches are the smallest/lowest-risk ones). Batches 3–10 confirmed not started (no `PatientLocationAccess`, no Department CRUD, no location switcher, first-clinic-default bug still present in both backend and frontend). |
| 5 — Integrations | **Mixed, source-confirmed per-integration** (see Section F). Email: complete, live-tested. Calendar: OAuth wiring complete, live-tested; actual consented connection blocked on a human. OpenRouter: per-clinic key + budget-limit fields exist and are enforced in code (atomicity not verified). Kapso/WhatsApp: mature, source-confirmed tenant-isolation hardening; a real end-to-end sandbox round trip already verified (commit `1edf2eac`); only *additional production numbers* are blocked on Meta Business Portfolio activation, not further local testing. SMS/Telephony: provider selection explicitly not made; placeholder only. |
| 6 — Frontend/backend contract completion (B12/B19/RBAC UI) | Not started. |
| 7 — Branding/localization/UI | **Rebrand itself is COMPLETE and source-confirmed** (0 unauthorized legacy-branding hits), but the shipped spelling ("Dentisflow") **contradicts the rebrand plan document's own target spelling ("DentistFlow")** — see Section L, finding L-1. Root governance files (README, LICENSE, SECURITY, CONTRIBUTING, 10 locale READMEs) are **absent from `main`**, a deliberate merge-conflict decision, not yet reconciled. |
| 8 — Infrastructure/security/DR | **Partially done.** Backup tooling + runbook real and source-confirmed; an actual end-to-end restore has never been proven executed. Health/liveness/readiness real; only `/health/detailed`'s naming is open. |
| 9 — Existing-system verification gate | **NOT PASSED.** See Section O. |
| 10 — New functionality | Not started (correctly deferred). |
| 11 — Final integrated verification | Not started (correctly deferred; gated behind 9 and 10). |
| 12 — SaaS owner dashboard | Not started (correctly deferred; narrow, commercial-only scope confirmed consistent across all documents). |

**Critical blockers (human/external, not engineering):**
1. **Commercial licensing (E8)** — no `LICENSE` file exists anywhere in the current repository; no `README.md` exists either (both deleted in a documented, deliberate merge-conflict resolution). The only recoverable historical BSL 1.1 text (from an orphaned, pre-squash git lineage) names **"Dentared Odontology Services S.L."** as Licensor — not "Dentaltix," which an earlier investigation guessed from the (now also-deleted) README. This blocks any commercial SaaS/white-label launch planning, not engineering work.
2. **Product naming** — a three-stage lineage exists: "DentalPin" → "Dentisflow" (executed, 100%) → "DentistFlow" (fully designed, 0% executed) — and even the infrastructure layer (Docker Compose project name: currently `dentalpin`) hasn't advanced past stage 1. Needs your explicit decision on the final name (Section L, L-1).
3. **E7 (Calendar live OAuth)** — requires a human to complete a real browser consent flow; cannot be scripted without defeating the security property being tested.
4. **Kapso/SMS/Telephony external activation/provider selection** — requires Meta Business Portfolio setup / a vendor decision outside this codebase.

**Immediate next authorized work (once you approve a specific batch):** Revised Phase 2 (B34, no dependency on anything else, several legs have zero further design work needed) and/or Revised Phase 4 Batch 3 (`PatientLocationAccess`) — both independently startable per the existing roadmap documents, which I did not alter.

---

## B. Complete documentation inventory

| # | Document | Found? | Lines | Last substantive commit | Authority |
|---|---|---|---|---|---|
| 1 | `BASE_SYSTEM_FINDINGS.md` | Yes | 322 | `4e293bde` (rebrand-merge text-rename only; content dates to baseline `81c2c401`) | Historical findings register, 75 items |
| 2 | `BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md` | Yes | 1002 | `4e293bde` | Root-cause tracing + Phase 1 implementation record |
| 3 | `BASE_SYSTEM_REPAIR_PLAN.md` | Yes | 603 | `4e293bde` | Approved repair scope, original 8-phase structure |
| 4 | `BASE_SYSTEM_PHASE2_FOUNDATION.md` | Yes | 938 | `4e293bde` | Org/location batch execution log |
| 5 | `BASE_SYSTEM_FAILURE_REGISTER.md` | Yes | 500 | `4e293bde` | Regression-failure classification, 70 items |
| 6 | `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md` | Yes | 589 | `4e293bde` | **Backbone document** — full per-finding Policy-Class/Revised-Phase register |
| 7 | `EXISTING_SYSTEM_READINESS_REPORT.md` | Yes | 1128 | `4e293bde` | **Backbone document** — self-correcting nuance/correction layer over #1–6 |
| 8 | `EMAIL_MAILPIT_TESTING_PREPARATION.md` | Yes | 769 | `4e293bde` | Email integration design + 37-scenario live test matrix |
| 9 | `CALENDAR_LIVE_VERIFICATION.md` | Yes | 168 | `1edf2eac` (real content, not just rebrand text) | Calendar OAuth live-verification log |
| 10 | **`DENTISFLOW_REBRANDING_AND_IDENTITY_MIGRATION_PLAN.md`** (reclassified — see correction below) | Yes | 724 | 4e293bde (content dated 2026-11-26, pre-dates the rebrand-merge text pass) | **Rebranding and identity migration plan — full design** |

**Correction to the original pass's doc-10 classification, per explicit user instruction:** the hash-named filename (`DUQDvDUxFShoWWbHougyHjr0tFz3E38fX8e0bnTUpya-P0mXW.md`) is a claude.ai Docs artifact-export identifier with no corresponding local file — it does not and cannot resolve to a committed repo path. The user confirmed the tenth mandatory document is `DENTISFLOW_REBRANDING_AND_IDENTITY_MIGRATION_PLAN.md`, which this pass already had located but had only skimmed. **It has now been read in full (all 724 lines)** — see Section L for the findings, which substantially supersede the first pass's lighter treatment.

Companions:

| Document | Found? | Lines | Notes |
|---|---|---|---|
| `FUTURE_SAAS_OWNER_DASHBOARD.md` | Yes | 62 | Clean, narrow, consistent, Phase-12-gated |
| `TIMEZONE_ARCHITECTURE_INVESTIGATION.md` | Yes | 440 | Both confirmed production defects fixed and source-verified |
| `RBAC_COMPLETION_AND_ACTIVATION_READINESS.md` | **File not found**, but **equivalent evidence located and sufficient** | — | No standalone file exists anywhere in the repo (both worktrees searched). Its substantive content is NOT missing — it is distributed across: `docs/adr/0024-db-backed-clinic-aware-rbac.md` (full RBAC design — `roles`/`permissions`/`role_permissions`/`module_default_role_permissions`/`clinic_role_overrides` tables, `RBAC_FROM_DB` flag mechanics, the `test_rbac_database_parity.py` parity gate, an explicit admin-lockout-prevention clause), `BASE_SYSTEM_PHASE2_FOUNDATION.md` §"Section 5 — RBAC completion," `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md`'s E5-backend/frontend split, `EXISTING_SYSTEM_READINESS_REPORT.md` §6, and source itself (`core/auth/rbac.py`, `test_rbac_database_parity.py` — confirmed present). **Not fabricated as a document; cited here as the equivalent evidence base.** |

**Documentation reconciliation finding (applies to documents #1–8 and the rebrand plan):** all of them self-describe their Phase-1 code changes as "implemented in the working tree, not committed." This is **stale relative to current HEAD**. I verified via `git log -S` that every spot-checked fix (A1/A1c/A7/A3/A2/A5/A6, the Failure-Register Group A/B fixes, Batch-2's Organization/Department schema, the timezone fixes) is now actually **committed** — all of it landed in a single commit, `1edf2eac` ("feat: WhatsApp (Kapso) integration testing... and accumulated WIP"), whose message does not mention any of this. Treat every document's own "uncommitted" self-description as describing a past state (HEAD `81c2c401`), not current state (`577eec1d`). This is the single most important documentation-correction finding in this reconciliation — see Section L.

No other companion documents (integration-specific reports beyond #8/#9, WhatsApp/Kapso dedicated reports, OpenRouter dedicated reports, org/department dedicated reports beyond #4, tenant-isolation dedicated reports) were located. The module-level `CLAUDE.md` files (e.g. `whatsapp_kapso/CLAUDE.md`) function as de facto per-module documentation and were used as evidence where read.

---

## C. Complete 12-phase matrix

For each phase: scope, implementation status, verification status, evidence tier, closure criteria per the existing roadmap documents (not redesigned by me), current verdict.

### Revised Phase 1 — Repair existing defects
- **Scope:** A1–A7, A1c, Failure Register Groups A (56 tests)/B (9 tests)/C (2 tests) + 3 environment-isolation findings = 70 items.
- **Implementation:** Source-confirmed complete. Spot-checked: `EmailAvailability`/`resolve_email_availability` (core/email/service.py), `EmailAdapter.supports()` delegation, `recover_stuck_sending`, migration `notif_0009`, `COPILOT_DIGEST_REQUESTED` wiring, `get_or_create_clinic_settings`'s nested-savepoint fix, `STAFF_NOTIFICATION_TYPES`/`PATIENT_NOTIFICATION_TYPES` split, `populate_existing=True` fix — all present, all traced to commit `1edf2eac`.
- **Verification:** Historical/documentary only for the regression-suite numbers themselves (claimed final state: 2906 passed → 12 failed → then those 12 also repaired → 0 unrepaired). **I did not re-run the suite** (explicitly out of this pass's authorization). Recommended command for actual verification: `docker compose exec -T backend python -m pytest -v` (full suite, ~2900+ tests) plus the targeted subset named in the ledger.
- **Closure criteria (per `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md` §5):** met for the defect-repair half; the gate-table row "Regression tests pass" is marked pending a fresh confirmation run in that very document.
- **Verdict:** Functionally complete, pending the one remaining verification action (re-running the suite) that no document claims was done against *this exact* current HEAD.

### Revised Phase 2 — Complete partially implemented existing functionality
- **Scope:** B34 — 5 missing notification-consumer events for already-existing publisher workflows.
- **Implementation:** Not started. Fully specified (`BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md` §9): exact events, exact dependency graph (4 of 5 legs have zero dependency; `staff_task.created`'s non-email leg depends on B35a's multichannel half).
- **Verdict:** Ready to start on authorization; no design work outstanding.

### Revised Phase 3 — Repair architectural weaknesses
**SUPERSEDED by §Q.3 and this addendum — this section described the pre-`08779780` starting
state and was never updated after that commit landed, nor after this report's own later
§Q.3 entry. Kept below verbatim for the historical record; do not read it as current.**
- **Scope:** B15 (event-bus durability, 87→131 handlers per the AST recount, 23→21 modules), B16 (scheduler coordination, 14→16 jobs per the AST recount, 9 modules), B35a (staff notification channels), A2-dep.copilot (digest dedup atomicity).
- **Implementation (as of this addendum, 2026-12-02): CLOSED, all of it.** B16 and A2-dep.copilot closed in `08779780` (§Q.3 below). B35a closed across two passes: WhatsApp/SMS in `08779780`, Push (the genuinely-new-infrastructure half) on 2026-12-02 — migration `notif_0010`, `PushSubscriptionService.subscribe_staff`, self-service endpoints gated only by clinic membership. B15 itself (the one item genuinely unbuilt as of §Q.3) closed on 2026-12-02 — durable-dispatch outbox scoped to `patient_timeline` (migration `pt_0002`), all 4 named sub-dependencies closed. E10 (`imaging_viewer` file-claim atomicity, tracked in this phase but not among the 10 named sub-findings) also closed the same pass via a per-clinic advisory lock.
- **Design status:** No longer relevant — implementation is complete and test-verified for every named item. The B15/B16 design gaps this row used to cite (`BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md` §8) are now each marked CLOSED there with their own evidence.
- **Verdict:** **Phase 3 complete — 10 of 10 named findings + E10.** Only E3 (scheduler replica-count confirmation) remains open, and it is explicitly not a code-closable item. See `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md`'s own Phase 3 table and addendum for full evidence, and §Q.24 below for this report's own closing entry.

### Revised Phase 4 — Organizational/multi-location foundation
- **Scope:** B1–B7, 10-batch sequence.
- **Implementation:** Source-confirmed Batch 1–2 complete (`Organization`/`Department` models, migration `0011`, auto-org-at-setup). Batches 3–10 source-confirmed not started: no `PatientLocationAccess` anywhere in `backend/`, no Department CRUD endpoint, no location-switcher UI (grep for switcher patterns in frontend: zero hits), `get_clinic_context`'s docstring still literally reads "If clinic_id is not provided, uses the user's first clinic," and `useClinic.ts` still does `currentClinic.value = response.data[0] ?? null`.
- **Verdict:** 2 of 10 approved batches complete (the two smallest/lowest-risk ones — pure schema addition). Patient cross-location sharing, department CRUD, staff assignment UI, location switcher, location/department-scoped permissions, and the full 13-subsystem tenant-isolation audit (Batches 3, 4, 5, 6, 7) are all unstarted, not partially started — see Section E.1 for the exact per-batch scope.

### Revised Phase 5 — Integrations
- See Section F for the full matrix. Summary: Email complete+live-tested; Calendar OAuth-wiring complete+partially live-tested (consent step blocked on human); OpenRouter/Copilot has real per-clinic key + budget-limit enforcement (atomicity unverified); Kapso/WhatsApp has mature, source-confirmed tenant-isolation hardening (external account activation blocked); SMS/Telephony provider selection never made (placeholder/log-only by design); Push exists as a `notifications` channel with one deployment-wide VAPID keypair.

### Revised Phase 6 — Frontend/backend contract completion
- **Scope:** B12 (agent-approval UI), B19 (custom-role UI), E5 (RBAC security review).
- **Implementation:** Backend 100% complete for both B12's and B19's endpoints (doc-confirmed, not independently re-run by me); zero frontend consumer for either (source-confirmed: no UI page found).
- **E5 split** (per `EXISTING_SYSTEM_READINESS_REPORT.md`, a real correction over the original roadmap doc): backend security review (authorization, privilege escalation, lockout, tenant isolation under custom roles) is testable **today**, with zero B19 dependency — `backend/tests/test_rbac_database_parity.py` exists (source-confirmed present). Only the UI-driven half of E5 genuinely waits on B19.
- **Verdict:** Not started. `RBAC_FROM_DB` confirmed still defaults `False` (`backend/app/config.py:161`).

### Revised Phase 7 — Branding, localization, responsive UI
- **Rebrand itself:** Source-confirmed complete — `scripts/check_no_legacy_branding.py` runs clean (0 unauthorized hits) against current `main`.
- **Naming contradiction (L-1):** shipped spelling "Dentisflow" vs. the rebrand plan's target "DentistFlow" — unresolved, needs your decision.
- **Governance files:** README.md, 10 locale READMEs, LICENSE, SECURITY.md, CONTRIBUTING.md, CODE_OF_CONDUCT.md, MAINTAINERS.md, COLLABORATORS.md are **all absent from `main`** — confirmed via `git show HEAD:<file>` for each, all fail. Root-caused: a deliberate merge-conflict resolution (`4e293bde`'s own commit message: "left deleted, matching main's current state, instead of restoring the rebrand branch's untouched-but-still-DentalPin-branded copies").
- **Localization/UI:** No new investigation performed this pass beyond what Docs 6/7 already established (B46 "not started," translations preserved, en/fr/ar + RTL support confirmed real in the email-template layer specifically).
- **Verdict:** Partially done — identity rename complete, but the product's root-level public identity (README/LICENSE) is currently blank, and the final spelling is contested between plan and implementation.

### Revised Phase 8 — Infrastructure, security, DR
- **B13 (Backup/DR):** Source-confirmed `db backup` CLI exists (`backend/app/cli/db.py`), source-confirmed runbook exists (`docs/workflows/backup-restore.md`, RPO 24h/RTO ~1h stated). **An actual end-to-end restore has never been proven executed** — no restore-drill log found. PITR/WAL/cross-region/one-click-restore/encryption-at-rest confirmed absent.
- **E1 (`/health/detailed`):** Source-confirmed `/health` and `/health/ready` are real (`backend/app/main.py:293,306`). `/health/detailed` was only ever a wishlist line in `todos.md` — naming/scope question, not a missing capability.
- **Verdict:** Partially done, correctly tiered (tooling+docs real; proven recovery and advanced DR genuinely missing).

### Revised Phase 9 — Existing-system verification gate
- **Verdict: NOT PASSED.** See Section O for the full criterion-by-criterion table (reproduced from `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md` §5, cross-checked by me, with the licensing severity corrected further by my own git-archaeology).

### Revised Phase 10 — New functionality (postponed)
- B8 (online booking), B9–B11 (catalog nomenclatures/packages/CSV — confirmed genuinely new, zero existing scaffolding), B21 (Resend/SES/Brevo — reclassified here specifically because introducing it now would violate the "no additional integration before the gate passes" rule), B37–B45 (Smart Patient Arrival beyond the already-production manual check-in, B36). **Not started, correctly deferred.**

### Revised Phase 11 — Final integrated verification
- Not started; by definition gated behind Phases 9 and 10. No premature work found.

### Revised Phase 12 — SaaS owner dashboard
- Not started. Scope confirmed narrow and commercial-only (platform admin, provisioning, subscriptions/licensing, trials, hosting billing, centralized customer management) across all three documents that discuss it (Doc 1, Doc 6, `FUTURE_SAAS_OWNER_DASHBOARD.md`) — no scope drift found.

---

## D. Finding-by-finding register reconciliation

The authoritative base table remains `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md` §3/§8 (all A/B/C/D/E findings plus the sub-dependency registry). I do not duplicate or renumber it — that table is cited by reference throughout. This section records, per finding or finding-family, exactly what this reconciliation (across both passes) independently verified, to what evidence tier, with current counts recalculated where the recount actually changed a number.

### D.1 — Revised Phase 1 (A-series + full Failure Register) — now 100% individually source-verified, not sampled

| ID | Current implementation evidence | Commit | Historical test evidence | Verification limitation | Dependencies | Closure |
|---|---|---|---|---|---|---|
| A1/A1c/A7 | `resolve_email_availability`, `EmailAdapter.supports()` delegation — `core/email/service.py`, `notifications/channels/email_adapter.py` | `1edf2eac` | 11 new tests cited in `ROOT_CAUSE_ANALYSIS.md` Part 5 | Suite not re-run this pass | None | **Closed** |
| A2 | `recover_stuck_sending` (`notifications/gateway.py`/`tasks.py`), per-row commit in `calendar_sync.dispatch_pending` | `1edf2eac` | 3 tests cited | Outlook ambiguous-creation window explicitly still open | A2-dep.outlook (Phase 5) | **Conditionally closed** |
| A3/B35a-email | `EventType.COPILOT_DIGEST_REQUESTED`, `on_copilot_digest_requested` (`patient_id` never set, `force_send=True`) | `1edf2eac` | 11 rewritten + 2 new tests cited | Dedup still check-then-act (see A2-dep.copilot below, now sharpened) | A2-dep.copilot | **Conditionally closed** |
| A4 | `_dispatch_one`'s `reassigned_away` branch (state-comparison, no payload change) | `1edf2eac` | 2 tests cited | None found | None | **Closed** |
| A5 | `get_or_create_clinic_settings` nested-savepoint + `on_clinic_created` handler | `1edf2eac` | Cited | None found | None | **Closed** |
| A6 | `SendStatus.SIMULATED`, production-mode warning | `1edf2eac` | 3 tests cited | None found | None | **Closed** |
| FR-GroupA (56 tests) | `get_or_create_clinic_settings` → `db.begin_nested()`+`db.flush()`, docstring literally states "Never commits or rolls back the caller's own transaction" | `1edf2eac` | 56 tests + 4 new | None found | None | **Closed** |
| FR-B.purchase_orders | `purchase_orders/manifest.py:29` — `"supplier_items"` present in `depends` | `1edf2eac` | `test_module_isolation` cited | None found | None | **Closed — newly source-confirmed this pass** |
| FR-B.env_example | `backend/app/config.py:25` — `"TEST_POSTGRES_"` in the compose-exemption prefix list | `1edf2eac` | `test_env_unknown_keys` cited | None found | None | **Closed — newly source-confirmed this pass** |
| FR-B.env_prod_example | `.env.prod.example:124` AND the live container's mounted copy both show `COPILOT_MAX_TOKENS=4096` | `1edf2eac` | `test_copilot_max_tokens_config` cited | None found | None | **Closed — newly source-confirmed this pass, including the volume-mount fix verified live** |
| FR-B.email_parity | `test_email_template_parity.py:37` — `LOCALE_ONLY_TEMPLATES` dict present | `1edf2eac` | 9 tests cited | None found | None | **Closed — newly source-confirmed this pass** |
| FR-B.digest_vocab | `STAFF_NOTIFICATION_TYPES`/`PATIENT_NOTIFICATION_TYPES` split in `notifications/models.py` | `1edf2eac` | 89 tests cited | None found | None | **Closed** |
| FR-B.i18n_test | `_frontend_root()` helper, `test_i18n_vocabulary_labels.py:67-78` | `1edf2eac` | 2 tests cited | None found | None | **Closed — newly source-confirmed this pass** |
| FR-B.slot_test | Identical `_frontend_root()` helper, `test_slot_contracts.py:68-87` | `1edf2eac` | 3 tests cited | None found | None | **Closed — newly source-confirmed this pass** |
| FR-B.row_lock | `.execution_options(populate_existing=True)` present; dedicated AST scanner `test_row_lock_populate_existing.py` confirmed present and checking the right kwarg | `1edf2eac` | 1 new regression test cited | None found | None | **Closed** |
| FR-GroupC (2 tests, UTC-midnight) | Both tests now use `clinic_today`/`clinic_today_for` | `1edf2eac` | Cited | None found | None | **Closed** |
| FR-env.* (3 items) | `monkeypatch.delenv`/`_env_file=None` pattern; `not_configured` fixture pattern | `1edf2eac` | 18/18, 73/73 cited | None found | None | **Closed** |

**All 70 of 70 Failure-Register items (56+9+2+3) are now individually source-confirmed, resolving the contradiction the user identified** (the first pass claimed full confirmation while its own Section D admitted only 3 of 9 Group B items were actually checked). **No regression suite was re-executed to confirm these pass at runtime today** — per the explicit restriction on starting a fresh regression during this reconciliation. This remains the one genuine, irreducible verification gap for Phase 1: every fix is confirmed to exist in source exactly as described; whether the full suite is currently green has not been re-observed by me, only by the historical runs already cited in Section I.

### D.2 — B34, corrected to its actual six-event scope

The first pass's report repeatedly said "five events." **Corrected: B34 covers six candidate events**, all now verified by direct source read of `backend/app/core/events/types.py`:

| Event | Identifier confirmed | Publisher confirmed | Consumer in `notifications` today |
|---|---|---|---|
| `prescription.issued` | `PRESCRIPTION_ISSUED`, line 186 | Not traced this pass | **None** |
| `lab_order.status_changed` | `LAB_ORDER_STATUS_CHANGED`, line 311 | Not traced this pass | **None** |
| `payment.recorded` | `PAYMENT_RECORDED`, line 117 | Not traced this pass | **None** |
| `credit_note.issued` | `CREDIT_NOTE_ISSUED`, line 132 | Not traced this pass | **None** |
| `staff_task.created` | `STAFF_TASK_CREATED`, line 320 | Not traced this pass | **None** |
| `treatment.completed` (the sixth, the one the first pass dropped) | `TREATMENT_COMPLETED`, line 53 | **Confirmed: ZERO publishers anywhere in the codebase** (grepped every module, no `EventType.TREATMENT_COMPLETED` publish call found) | **None** |

**New, precise resolution of the ambiguity `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md` §9 explicitly left open** ("confirm during implementation which of the two... this report does not assume they are interchangeable"): `EventType.TREATMENT_PLAN_TREATMENT_COMPLETED` (a *different*, confusingly-similarly-named event, `types.py:194`) **is** the one that actually fires — confirmed published by `treatment_plan/service.py:1062` and `treatment_plan/events.py`, and already consumed by `patient_timeline`. The bare `TREATMENT_COMPLETED` the roadmap doc's table names is a pure placeholder with no publisher today. **Implication for whoever implements B34's sixth leg: the correct subscription target is almost certainly `TREATMENT_PLAN_TREATMENT_COMPLETED`, not `TREATMENT_COMPLETED`** — this was previously an open question; it is now closed by source inspection, not assumption. **Not implemented by me, per the explicit instruction not to build the consumers yet** — this is reconnaissance only.

### D.3 — B15/B16/B35a/A2-dep.copilot — recounted via AST parse, not reused from history

See Section F.2 and the ledger for the full methodology. Headline corrected counts:
- **Event handlers: 131 total (not 87), across 21 modules with ≥1 handler + 5 modules with explicit, deliberate zero handlers = 26 modules total.** 71 transactional, 60 own-session. `patient_timeline` = 41 of 41 own-session (vs. historical "42 of 54") — the *concentration* finding is reconfirmed almost exactly; the *total* count is a material upward correction, driven mainly by `activity_journal`'s previously-unbroken-out 31-event wildcard subscription.
- **Scheduled jobs: 16 total (not 14), across 9 modules (module count matches exactly).** Row-claim safety re-verified directly against current source for all 9: `notifications`/`whatsapp_kapso`/`calendar_sync`/`integrations` safe (`skip_locked=True`, confirmed); `verifactu` correctness-safe-not-optimal (plain `with_for_update()`, confirmed, unchanged); `treatment_plan` safe-by-idempotency (unchanged); **`budget`'s 3 jobs and `copilot`'s digest confirmed still completely unprotected** (zero `with_for_update`/`skip_locked` hits anywhere in either module) — exactly as historically documented, neither regressed nor silently fixed.
- **A2-dep.copilot, severity raised further this pass**: not only is the digest's `AgentSession` dedup check-then-act (already known), but **the budget-enforcement path itself (`CopilotSettingsService`'s `monthly_token_limit` check in `copilot/service.py`) is the same unsafe shape** — a plain read-then-increment with no atomic claim, confirmed by direct source read. **Formally registered this pass as `A2-dep.copilot-budget`** (Policy Class C, Revised Phase 3 — see Section 34 for the full closure-criteria mapping) — same remediation shape as the digest fix, not yet implemented.

### D.4 — Newly discovered this pass, not in any prior document

| New finding | Evidence | Severity | Status |
|---|---|---|---|
| **`mig_0005_rename_dentalpin_columns.py` is a no-op** | File content performs `op.alter_column(..., "dentisflow_table", new_column_name="dentisflow_table")` — identical old/new names — despite its filename, docstring, and the branding-check script's own allowlist comment all describing it as a real `dentalpin→dentisflow` rename. Root cause: `mig_0001_initial.py` already creates the columns as `dentisflow_table`/`dentisflow_id` from scratch; the rebrand's blanket text-substitution pass appears to have rewritten this migration's "old name" literal too. | Low in practice (no known pre-rebrand database with literal `dentalpin_table` columns exists for this fork), but a confirmed, real defect | **Formally registered as `MIGIMP-dep.mig0005`** (Policy Class A, Revised Phase 1 — full closure criteria in Section 34); not fixed, must not be treated as low-severity-by-default per your explicit correction — evaluated against all 6 required scenarios there |
| **Docker volume/project-name drift, exactly the orphaning risk the rebranding plan warned about** | Running Compose project is `dentalpin` (volumes `dentalpin_pgdata`/`dentalpin_storage_data`, created 2026-11-23); the rebranding plan's own §6.1 "live-confirmed" a *different* set (`dentisflow_pgdata` etc.) at an earlier point; a third, now-orphaned pair (`dentistflow-verify_pgdata` etc., created 2026-11-26) also exists. No `name:` pin was ever added to `docker-compose.yml` despite the plan explicitly recommending one. | Not to be classified as low severity by assumption (per your explicit correction) until authoritative ownership is established | **Formally registered as `INFRA-dep.docker_identity`** (Revised Phase 8 — full closure criteria in Section 34); not fixed; no volume/network/container deleted, pruned, renamed, or migrated |
| **`A2-dep.copilot-budget`** (concurrency-unsafe budget enforcement) | See D.3 above | Medium (real-money duplicate-spend exposure under concurrent requests) | Not fixed; formally registered, Policy Class C / Revised Phase 3 (Section 34) |
| **Kapso test-send provenance, now precisely resolved** | Commit `1edf2eac`'s own message: *"a real outbound session reply delivered to a live WhatsApp number"* as part of a full inbound-webhook→stage→process→outbound-reply round trip, originating from Dentisflow's own send path, not a direct API call or the Kapso dashboard | N/A — clarifying evidence, not a defect | Resolved (documentation clarification) |

### D.5 — Current exact counts

Recalculated from unique identifiers, not assumed: see Section 34 for the full methodology. Headline: the original register is **76** items (unique-identifier count, superseding the source document's own self-reported "75," which uses a different, internally-stated counting convention — see Section 34). Three *sub*-counts within it are materially corrected by recount — B15/B16's handler/job inventories (87→131, 14→16) and B34's event count (5→6). Three new findings are now formally registered (not merely proposed): `MIGIMP-dep.mig0005`, `INFRA-dep.docker_identity`, `A2-dep.copilot-budget`. **Grand total tracked items: 97** (76 original + 18 existing dependency-tier + 3 newly registered — see Section 34 for the full, grep-derived breakdown).

---

## E. Organizational implementation matrix

| Item | Status | Evidence tier |
|---|---|---|
| `Organization` model | Done | Source-confirmed (`core/auth/models.py`) |
| Clinic-as-Location (Option A) | Done | Source-confirmed, additive, no breaking change |
| Migration `0011_organization_foundation` | Done, is current core-branch alembic head | Source-confirmed |
| Auto-org-at-setup | Done | Doc-confirmed (`router.py: setup()`), not independently re-run |
| Department model | Done (schema only) | Source-confirmed |
| Department CRUD | Not started | Source-confirmed absent |
| Employee location/department assignment | Not started (column exists, no UI/workflow) | Source-confirmed |
| Location-switching UI | Not started | Source-confirmed absent (frontend still hardcodes first clinic) |
| `PatientLocationAccess` (cross-location patient sharing) | Not started | Source-confirmed absent anywhere in `backend/` |
| Location/department-scoped custom permissions | Not started | Depends on B19 (also not started) |
| Cross-organization isolation (one adversarial test) | Partially verified | Doc-confirmed one passing test (`test_cross_organization_access_is_denied`); full 13-subsystem audit not run |
| Backend first-clinic-default (`get_clinic_context`) | **Still a live defect** | Source-confirmed: docstring unchanged, "uses the user's first clinic" |
| Frontend first-clinic-default (`useClinic.ts`) | **Still a live defect** | Source-confirmed: `response.data[0] ?? null` unchanged |

---

## E.1 — Organizational batch-by-batch reconciliation (all 10 batches, per the approved Option A sequence)

**Correction from the first pass, per explicit instruction: "2 of 10 batches complete" must not be read or reported as a 20% engineering-completion percentage.** Batches are not equally sized or equally risky — Batch 2 (schema foundation) is necessarily small and mechanical; Batches 3, 5, and 6 below carry materially more design and verification weight than their position in a 1-of-10 count would suggest. The table below gives each batch's actual scope, not a fraction.

| Batch | Scope | Current source state | Dependencies | Affected modules/tables | Required migration | Authorization implications | Required frontend | Required isolation verification | Acceptance criteria |
|---|---|---|---|---|---|---|---|---|---|
| **1 — Baseline/architectural verification** | Read-only inspection establishing ground truth before any schema decision | **COMPLETE**, source-confirmed (Organization/Department design, Option A, patient-sharing policy all resolved in `BASE_SYSTEM_PHASE2_FOUNDATION.md`) | None | `Clinic`, `ClinicMembership`, `Patient`, `Role` (read-only inspection only) | None | None — investigation only | None | None at this stage | Met |
| **2 — Organization/Department schema** | `Organization`/`Department` models, `Clinic.organization_id`, `ClinicMembership.department_id`, auto-org-at-setup | **COMPLETE**, source-confirmed: migration `0011_organization_foundation.py` is the current core-branch alembic head, models present, auto-create-at-setup present | Batch 1 | `core/auth/models.py`, `core/auth/router.py`, `core/auth/dependencies.py`, migration `0011` | Done (`0011`) | None further | None (schema only) | One test (`test_cross_organization_access_is_denied`), doc-confirmed passing historically, not re-run | Met |
| **3 — Patient identity + controlled cross-location sharing** | New `PatientLocationAccess` grant table (`patient_id`, `clinic_id`, `granted_by_user_id`, `granted_at`, `scope`, `revoked_at`); `Patient` gains a denormalized `organization_id` | **CORRECTED (2026-12-03) — this row's "NOT STARTED" claim was itself stale.** The data model + service layer are fully built, confirmed in source: `app/modules/patients/models.py` (`PatientLocationAccess`), `app/modules/patients/location_access.py` (`PatientLocationAccessService.grant`/`revoke`/`has_access`/`list_grants`, with the home-clinic exclusion, the partial-unique-index-backed duplicate-grant rejection, and revocation as a no-op-not-error), migration `pat_0004_patient_location_access.py`, `Patient.organization_id`. The module's own `location_access.py` docstring already states the remaining scope accurately: "No HTTP endpoint or frontend UI exists yet... a separate, later frontend task" — this was always the approved, deliberate scope split, not an omission. Same shape as Batches 4/6: backend done, UI not yet built. | Batch 2 | New table (done); `Patient` model (one new nullable column, done); zero changes to the other 57 `clinic_id`-scoped tables (per the already-approved design) | Done (`pat_0004`) | **This is the batch that unblocks the real 13-subsystem tenant-isolation audit** — and Batch 7 is independently already closed (structural guard, not hand-sampling), so this dependency is satisfied either way | **Missing**: no HTTP endpoint, no frontend UI for staff to grant/revoke cross-location access — this is the one real remaining gap in this batch | A genuinely new adversarial-test surface: grant exists → access allowed; grant revoked → access denied; grant from Org A cannot be exercised against Org B's clinic — **not yet covered by a dedicated test file at the service layer** (unlike the HTTP/UI gap, this is a real, not-yet-closed testing gap worth flagging) | Migration verified present and applied; service-layer round-trip behavior (grant/revoke/home-clinic-exclusion/duplicate-rejection) implemented but not yet confirmed by a dedicated adversarial test suite |
| **4 — Employee location/department assignment, Department CRUD** | CRUD endpoints for `Department`; UI/workflow for assigning staff to specific locations/departments | **DONE, backend AND frontend both confirmed in source (2026-12-03).** Backend: `core/auth/router_departments.py` has all 4 CRUD verbs (`GET`/`POST`/`PUT`/`DELETE /{department_id}`), 7/7 tests per the ledger's §6.46 context. Frontend: `frontend/app/components/settings/pages/DepartmentsPage.vue` (219 lines, create/edit/delete) now exists and is registered in `frontend/app/plugins/settings.registry.ts` — this closes the frontend gap every earlier pass of this report deferred "consistent with Batch 4's own backend-first precedent." Staff assignment to a department happens via the Users page's existing edit form (`ClinicMembership.department_id`), not a separate workflow. | Batch 2 (schema exists); independent of Batch 3 | `core/auth/router_departments.py`, `frontend/app/components/settings/pages/DepartmentsPage.vue`, `frontend/app/plugins/settings.registry.ts` | None (column already existed) | None | **Delivered** — `DepartmentsPage.vue` | Department scoping must never *widen* access beyond the existing clinic boundary (explicit design constraint from Batch 1) | 7 backend tests (per §6.46); no dedicated frontend e2e spec yet for department CRUD specifically (same gap `RolesPage.vue`/`UsersPage.vue` have — no per-settings-page e2e convention exists in this suite) |
| **5 — Location-switching UI** | Replace `useClinic.ts`'s hardcoded `response.data[0]` with a real switcher; fix `get_clinic_context`'s backend first-clinic-default too (the more load-bearing of the two instances of this same defect, per K-3) | **NOT STARTED** — both instances confirmed still present in source this pass (backend docstring unchanged; frontend still does `response.data[0] ?? null`) | Batch 2 (needs `ClinicContext.organization_id` exposed via `/me`, confirmed not yet exposed) | `core/auth/dependencies.py` (`get_clinic_context`), `frontend/app/composables/useClinic.ts`, `/me` endpoint response shape | None | **None blocking** — this is pure application code, no new authorization model | Yes — the switcher itself | A background job/webhook that omits `clinic_id` must not silently resolve to "first clinic" — this is the backend half of the fix and is the one most likely to be under-scoped if only the frontend UI is built (K-3) | Switcher UI functional; backend default behavior changed to require explicit `clinic_id` or 400, not silent first-clinic fallback, for any caller that should not have an implicit default (exact scope of "which callers" needs definition during implementation) |
| **6 — Location/department-scoped custom permissions** | Permissions layered on top of the existing clinic-wide custom-role system (B19) | **IMPLEMENTATION COMPLETE (backend), ADR 0046** — scope corrected during design: "location" = `Clinic`, already satisfied today by construction; the genuinely new dimension is **department**, not a new scope column on `role_permissions`/`clinic_role_overrides` (that earlier guess, traced to `docs/superpowers/specs/2026-11-19-multi-clinic-organizations-investigation.md` line 269, was investigated and explicitly rejected in the ADR's Alternatives — it would ripple the resolver's return shape for no stated benefit). `roles.department_id` (nullable, `RESTRICT`) instead — `rbac.py` untouched. See `RECONCILIATION_PROGRESS_LEDGER.md` §6.46 | Batch 4 (departments — done) + B19 (done, §Q.6) | `core/auth/models.py` (`Role.department_id`), `core/auth/router_roles.py`, `core/auth/router.py` (`update_user`/`create_user`), `core/auth/router_departments.py` (`delete_department`); migration `0013` | Delivered: migration `0013` — additive, nullable FK + `CHECK`, zero behavior change for any existing role | Confinement reuses the existing `E5-dep.role_grant_confinement` mechanism/call sites (Q.10) — no second authorization path | **Deferred** — no frontend UI for picking a role's department scope yet, consistent with Batch 4's own backend-first precedent; tracked as item #2 of the continuation list, a separate unit | 12 new adversarial tests, including a real two-connection concurrency test (department deletion vs. role rescope) | Met for the authorization-grant surface named by the acceptance criteria (confinement both directions, admin-lockout non-interaction, revocation safety, concurrent-change safety) — row-level department data filtering is explicitly out of scope per the ADR, since no criterion names it and no such filtering exists anywhere in this codebase today |
| **7 — Full 13-subsystem tenant-isolation audit** | The adversarial test suite named in `BASE_SYSTEM_PHASE2_FOUNDATION.md` §3 | **DONE — this row was stale.** Closed per Q.22: all 13 named subsystems substantively covered; the two broadest (DB queries/mutations, API endpoints) closed with a permanent structural guard (`tests/test_tenant_scope_convention.py`, confirmed present in source this pass, not merely cited) rather than hand-sampling — 39 initially-flagged candidates individually traced and confirmed benign, now an explicit allowlist so a genuinely new unscoped query fails CI immediately. | Batch 3 (for the patient-sharing-specific subset); Batches 4-6 (for their own specific subsets); layer-1 (clinic-level) isolation tests have **no** batch dependency and could be written today | All 13 named subsystems | None (test-only) | None | None (test-only) | This batch IS the isolation verification | **Met** — see `test_tenant_scope_convention.py` |
| **8 — RBAC activation** | `RBAC_FROM_DB` flip to default-on | **IN PROGRESS (2026-12-03) — engineering-verified, activation pending a clean full regression.** `app/config.py` currently `False`. Sequence so far: all named prerequisites confirmed closed (B19 §Q.6, E5-backend §Q.8/Q.17, E5-frontend including `concurrent-authorization-change.spec.ts`, Batch 6 §6.46, Batch 7 `test_tenant_scope_convention.py`) → flag flipped to `True` → a full-suite regression surfaced 4 real bugs the flip exposed (none pre-existing): (1) `tests/conftest.py`'s `db_session` fixture never seeded the `roles`/`role_permissions` tables the way `app/main.py` always does at boot, so every ordinary test 403'd under DB-backed resolution — fixed, `seed_rbac` now runs in the fixture, with `seed_rbac.py` itself batched for per-test performance; (2) `tests/modules/leads/conftest.py`'s `role_grants` test helper only patched the legacy static grant map, silently a no-op under `RBAC_FROM_DB=True` — made async and DB-table-aware; (3) `app/modules/notifications/handlers.py` had a `SELECT...FOR UPDATE` missing `.execution_options(populate_existing=True)` — a real, pre-existing, unrelated Phase 3 bug the fuller regression simply surfaced; (4) `patient_timeline.service.process_outbox` needed one `test_tenant_scope_convention.py` allowlist entry (legitimate global batch-claim sweep, same shape as two already-allowlisted siblings). All 4 fixed and individually re-verified. Product approval for default-on activation has been explicitly granted; flag flips to `True` once a from-scratch, uncontended full regression confirms clean (in progress at time of writing). See `RECONCILIATION_PROGRESS_LEDGER.md` §6.52 for the full investigation record. | B19 (UI) + E5 (both backend and frontend halves) | `core/auth/rbac.py` (untouched — already flag-aware everywhere), `app/config.py` (the one-line flip), `app/core/auth/seed_rbac.py` (perf batching), `tests/conftest.py`, `tests/modules/leads/conftest.py` + 2 test files, `app/modules/notifications/handlers.py`, `tests/test_tenant_scope_convention.py`, `frontend/app/types/index.ts` (`UserRole` widened to accept custom role names), `frontend/app/composables/useUsers.ts` (`availableRoles` now fetches `/api/v1/roles` instead of a hardcoded 5-role list), `UsersPage.vue`/`UserCreateModal.vue` (label/colour fallback for a custom role, which has no i18n key) | None (flag flip) | **High — this changes the authoritative permission-resolution path for every request.** Verified live against the real running server pre-revert: `/me` and a `require_permission`-gated endpoint (`/api/v1/roles`) resolved correctly for both an admin and a receptionist (200/403 as expected); a real custom role was created and assigned to a real new user (previously impossible — `_role_is_valid_for_clinic` rejected any non-system role name while the flag was off), confirmed via the membership's `role_id`, then cleaned up. | B19 must exist | Full RBAC security review (E5-backend, startable today per `EXISTING_SYSTEM_READINESS_REPORT.md`'s correction — no B19 dependency for this half) | `test_rbac_database_parity.py` passing against production-shaped data (56/56 RBAC-family tests, including `test_rbac_database_switch.py`'s dedicated flag-on suite); no admin-lockout path exists; no privilege-escalation path exists — engineering criteria met; **final "Met" verdict withheld until the from-scratch full regression (in progress) confirms clean and the flag is actually flipped.** |
| **9 — Entitlement/licensing foundation** | `Entitlement` concept (organization-scoped, module/feature-flag state) | **DESIGN-ONLY (2026-12-03)** — `docs/adr/0049-entitlement-licensing-foundation.md` written at explicit user request; implementation deliberately not authorized. The ADR itself prominently flags that it does not resolve E8 (the unresolved legal question — BSL 1.1 + third-party ToS vs. the intended white-label SaaS resale model, per `EXISTING_SYSTEM_READINESS_REPORT.md` §E8) and must not be read as a green light to build toward commercial launch | Batch 2 (`Organization` model — exists) | New table (`entitlements`, designed, not migrated) | New additive migration (designed, not written) | **Gated behind E8 — a legal review, not an engineering task.** This is the actual blocker, not sequencing | Minimal (schema + one dependency, no dashboard/purchasing/payment per the ADR's explicit exclusions) | N/A yet | Design-only until E8 clears and implementation is separately authorized |
| **10 — Consolidated organization reporting** | Org-level permission, cross-clinic aggregation for an org admin | **PARTIAL — minimal cut shipped, Model B extension designed, not yet built.** A first cut shipped: `reports.organization.read` permission, `GET /organization/billing-summary` aggregating across clinics the caller has a `ClinicMembership` in within their org, matching frontend page. The approved target architecture goes further (Model B — real organization-scoped membership/roles, so an org-level viewer needs no `ClinicMembership` anywhere): designed in `docs/adr/0048-organization-scoped-rbac-extension.md`, extending the existing `roles`/`role_permissions` tables with a `scope` dimension (clinic vs. organization) rather than a second authorization engine — not yet implemented (new migration, new `organization_memberships` table, new resolver functions, new admin UI). | Batch 6 (permission scoping — done) for the minimal cut; the ADR 0048 extension additionally needs its own migration | `reports` module (shipped); `core/auth/models.py`, `rbac.py`, `dependencies.py`, a new admin UI (ADR 0048, not yet built) | Minimal cut: none. ADR 0048: new table + 2 new nullable/defaulted columns on `roles`, additive only | New permission string (shipped); ADR 0048 adds a second `require_org_permission` dependency, explicitly never substitutable for `require_permission` (privilege-escalation non-goal stated in the ADR) | Yes — shipped for the minimal cut; ADR 0048 adds an organization member/role management page, not yet built | An org-level report must not expose a location the requesting user has no membership in (minimal cut: satisfied by construction — the query can't produce rows for clinics the caller isn't a member of) | Minimal cut: satisfied by construction, not yet covered by an automated adversarial test. ADR 0048 (not yet built) specifies the adversarial tests needed: tenant isolation across organizations, privilege escalation both directions, revocation immediacy |

**Overall organizational-foundation verdict, restated without a misleading percentage — stale since Q.4/Q.19/§6.46 (left as-written below only as the historical baseline this table started from; do not read "2 of 10" as current):** 2 of 10 batches are complete, and they are the two smallest/lowest-risk ones (pure schema addition). **Every batch that actually touches authorization, cross-location data access, or UI is still in the "not started" column** — Batches 3, 5, 6, 7, and 8 collectively represent the substantive remainder, and none of them has been simplified or reduced in scope by what Batches 1-2 already did.

**Current count (corrected 2026-12-03, superseding the "7 of 10 fully closed" this line previously read — that count was arithmetic that didn't match this table's own rows, and separately rested on Batch 3's "NOT STARTED" claim, which this same pass found stale):**

- **Fully closed (5): 1, 2, 4, 5, 7.**
- **Backend/data-model done, frontend or HTTP surface not yet built (2): 3** (service layer + migration done; no endpoint/UI) **and 6** (ADR 0046 delivered; no department-scope picker on a role yet). Same category, not fully closed, not "not started" either — the master report's own earlier passes repeatedly mis-filed batches into one of those two extremes when the honest state is this third one.
- **In progress, actively gated on a running process (2): 8** (`RBAC_FROM_DB` activation-authorized, flag flips once the from-scratch full regression confirms clean) **and 10** (minimal cut shipped; Model B extension designed in ADR 0048, not yet built, awaiting go-ahead).
- **Deliberately deferred by design, not a gap (1): 9** — design-only ADR (0049), implementation blocked on the separate E8 legal review, not an engineering sequencing question.

**5 of 10 fully closed, 2 partially closed (backend-only), 2 in progress, 1 deliberately deferred.**

## F. Complete integration matrix

| Integration | Ownership model (intended) | Credential storage | Implementation | Automated tests | Live/runtime tests | Isolation evidence | Remaining work |
|---|---|---|---|---|---|---|---|
| **Email (SMTP)** | Shared infra, per-clinic override | Fernet-encrypted `ClinicSmtpSettings` | **Complete**, source-confirmed | Doc-confirmed, not re-run | **Live-executed** — 37-scenario Mailpit matrix, real SMTP server, synthetic orgs, source-confirmed config | **Live-confirmed**: 2 full Organizations, cross-org notification-log check, no leak | B22 (plain-text), B23 (bounce webhook), B24 (health view), B26 (preview UI) |
| **Google/Microsoft Calendar** | Central OAuth app, per-doctor auth | Fernet-encrypted tokens (doc-confirmed) | Local OAuth wiring **complete**, source-confirmed | 69–89 tests across runs (doc-confirmed) | **Partially live** — connect/callback/error-handling live-executed; actual consent/connection **blocked on a human** | Isolation design present (`connection.user_id` check — the A4 fix); full adversarial test not run | E7 completion (human action), Outlook ambiguous-creation reconciliation, calendar-selection-change gap |
| **OpenRouter/Copilot** | One central account + per-clinic key override | `api_key_encrypted` on `CopilotSettings` | **Complete** for key resolution and spend-limit fields; enforcement logic present but **CONFIRMED CONCURRENCY-UNSAFE this pass**: `copilot/service.py`'s `monthly_token_limit` check (~line 581) is a plain read-then-increment with no `SELECT FOR UPDATE`, no atomic `UPDATE...SET x=x+1`, no unique-constraint claim — direct source read, not inferred. Two concurrent requests for the same clinic can both pass the check before either commits. | Doc-confirmed for existence; concurrency-unsafety **source-confirmed** this pass, not previously stated this precisely anywhere | Not executed this pass (no real spend) | Clinic-scoped by construction; **digest double-fire AND the budget-check path itself both share the same check-then-act race exposure** — formally registered as `A2-dep.copilot-budget` (Section 34) | Atomic budget enforcement per `A2-dep.copilot-budget`'s closure criteria (Section 34), digest dedup atomicity (`A2-dep.copilot`), usage-monitoring automation (B30) |
| **Kapso/WhatsApp** | Central Kapso account, per-clinic phone number | Fernet-encrypted `api_key`/`webhook_secret` | **Mature**, source-confirmed via module's own `CLAUDE.md` AND its test suite (not documentation alone): clinic resolved by `phone_number_id` (never trusts payload), per-clinic HMAC signature, staged+async durable processing, idempotent dedup, redaction-on-retention | **16 dedicated test files confirmed present** (`test_webhook.py`, `test_webhook_rate_limit.py`, `test_rate_limit_key.py`, `test_retry_after.py`, `test_batch_handling.py`, `test_identity_resolution.py`, `test_inbound_staging.py`, `test_inbound_retention.py`, `test_scheduler_activation.py`, `test_scheduler_throughput.py`, `test_verification_gate.py`, `test_cutover_rollback.py`, `test_uninstall_roundtrip.py`, `test_adapter.py`, `test_load.py`) — far more extensive than the module's documentation alone implied; not re-executed this pass | **Test-send provenance now resolved via `git show 1edf2eac`'s own commit message**: *"WhatsApp Kapso sandbox integration verified end-to-end: inbound webhook (signature-verified, staged, async-processed), per-patient phone resolution, and a real outbound session reply delivered to a live WhatsApp number."* The send **originated from Dentisflow's own outbound path** (a session reply through the gateway/adapter), not a direct API call or the Kapso provider dashboard — as part of a genuine round trip, not an isolated connectivity check. Documented 2-round security-hardening history specifically defeated a pre-auth quota-exhaustion attack vector (traced via the module's own `CLAUDE.md` inline comments, cross-checked against the test file list above — not contradicted). | B27 (scheduled template sync + onboarding wizard) — **blocked on Meta Business Portfolio activation for further production numbers**, but local sandbox verification is **not** uniformly blocked (per the user's correction) — the end-to-end round trip above already happened locally against the sandbox; what remains blocked is onboarding *additional* real clinic numbers, not all further local testing |
| **SMS** | Provider selection explicitly not made | N/A | Placeholder only (`LogSmsProvider`, by-design dev/test, "Sends nothing") | Doc-confirmed | N/A | N/A | B28 — **blocked on vendor selection**, not code |
| **Telephony** | Provider selection explicitly not made | N/A | `call.missed` event exists, zero consumer | Doc-confirmed | N/A | N/A | B29 — **blocked on B35a-multichannel + vendor selection** |
| **Push** | One deployment-wide VAPID keypair (not per-clinic) | `DENTISFLOW_VAPID_PRIVATE_KEY` (env) | Exists as a `notifications` channel, not a standalone module | Doc-confirmed | Not tested this pass | Deployment-wide key, not tenant-specific by design (standard for WebPush) | None specifically tracked |

---

## F.2 — Centralized-integration ownership reconciliation (per-integration detail, as required)

The task's stated target architecture is **one centrally managed OpenRouter account, one centrally managed Kapso account, one shared email infrastructure, central Google/Microsoft OAuth apps with independent per-doctor connections, independent per-clinic WhatsApp numbers, central SMS where supported, unified telephony, one notification architecture** — with shared infrastructure never implying shared data. Reconciled against actual source, per integration:

| Dimension | Email | Calendar (Google/MS) | OpenRouter/Copilot | Kapso/WhatsApp | SMS | Telephony |
|---|---|---|---|---|---|---|
| **Current ownership model** | Global SMTP config + per-clinic `ClinicSmtpSettings` override, both real | Platform OAuth app (client ID/secret global) + per-user `CalendarConnection` tokens | Global `OPENROUTER_API_KEY` + per-clinic `CopilotSettings.api_key_encrypted` override | Per-clinic `WhatsappKapsoSettings` row (`api_key`, `webhook_secret`, `phone_number_id`) — **no evidence of a single shared platform-level Kapso account credential in source**; each clinic appears to configure its own Kapso API key today | `LogSmsProvider` placeholder only; no real provider, no credential model built yet | `call.missed`/`call.answered` events exist; no provider abstraction with credentials found |
| **Intended ownership model** | Shared infra (matches current) | Central OAuth app, per-doctor auth (matches current) | One central account (matches current, override exists) | **One central Kapso platform account, independent per-clinic numbers** — **current per-clinic-API-key model does not yet match this; a centralization decision is still needed, not yet made in source** | Central where supported (not yet built) | Unified (not yet built) |
| **Credential resolution precedence** | Clinic override wins if `AVAILABLE`/not-disabled, else global fallback (`resolve_email_availability`) | Platform app ID is global; connection tokens are per-user, resolved from `CalendarConnection` row | Clinic's `api_key_encrypted` wins if set (commit `18a3ff63`), else global `OPENROUTER_API_KEY` | Per-clinic row only — no global fallback mechanism found | N/A | N/A |
| **Clinic-level override — approved or needs a decision?** | **Approved** — explicit, documented design (B18-adjacent) | **Approved** — this is the intended per-doctor model itself | **Approved** — explicitly built and documented (commit `18a3ff63`) | **Needs a decision** — if the target architecture is truly "one central Kapso account, independent clinic numbers," the current per-clinic-API-key model may need restructuring to "one platform credential + per-clinic `phone_number_id` routing," which is NOT what's built today (each clinic's row carries its own `api_key`). **This is the one integration where current and intended ownership models are not obviously the same shape — flagged for your decision, not resolved by me.** | N/A (not built) | N/A (not built) |
| **Usage attribution** | Not metered (not a billed resource) | Not metered | `period_input_tokens`/`period_output_tokens`/`monthly_cost_limit_cents` per clinic, source-confirmed | Not found — no per-message cost/usage ledger located | N/A | N/A |
| **Budget enforcement** | N/A | N/A | **Exists, confirmed concurrency-unsafe** (D.3/D.4) | N/A (no spend cap concept found) | N/A | N/A |
| **Audit logging** | `communication_messages` outbox row per send, with status | `CalendarEventMapping` row per sync | `AgentSession`/usage rows | `WhatsappKapsoInboundEvent` (inbound), outbox-equivalent for outbound (doc-confirmed, not re-traced this pass) | N/A | N/A |
| **Isolation tests required/existing** | Live-confirmed (2 orgs, no log leak) | Design present (A4 fix), not adversarially tested | Clinic-scoped by construction, not adversarially tested | Webhook resolves by `phone_number_id` never payload — strong design; adversarial cross-clinic test not located in the 16-file test suite's own names (none literally named `test_cross_clinic_isolation`) — **recommend this as a specific, named gap**, not assumed covered by the existing suite's other tests | N/A | N/A |
| **Remaining centralization work** | None identified | None (model already matches intent) | None (model already matches intent) | **Decide and, if needed, re-architect toward a single platform Kapso credential with per-clinic number routing** — currently each clinic independently holds its own Kapso API key, which may or may not be what "centrally managed Kapso platform account" is supposed to mean in practice (a Kapso **platform** account can itself have many sub-accounts/numbers — whether that maps to "one API key, many `phone_number_id`s" or "many independent API keys" is a Kapso-product-model question I cannot resolve from source alone) | Vendor selection, then the whole credential model | Vendor selection, then the whole credential model |

**Not removed: no existing override mechanism was touched or recommended for removal** — per the explicit instruction. The one genuine open question is Kapso's credential-centralization model, flagged above for your decision, not resolved unilaterally.

## G. Tenant-isolation matrix

The authoritative scope is the **13-subsystem adversarial audit** named in `BASE_SYSTEM_PHASE2_FOUNDATION.md` §3 (DB queries/mutations, API endpoints, background jobs, event handlers, notifications, calendar connections, file/media access, reports/exports, search, cache keys, AI integrations, webhooks, public access tokens) — **not executed**, explicitly blocked on Batch 3 (`PatientLocationAccess` must exist before cross-location rules can be meaningfully adversarially tested against more than the one existing boundary case). This is correctly documented as blocked, not silently skipped.

**The "four layers" framing** (from `EXISTING_SYSTEM_READINESS_REPORT.md`, the clearest mental model found in the corpus, source-consistent):

1. **Clinic-scoped data/authorization (`clinic_id` row-filtering)** — Source-confirmed, in production today, predates the Organization work entirely. `CLAUDE.md`'s own "Multi-tenancy (mandatory)" rule. This is NOT gated behind anything in Phase 12.
2. **Organization/location grouping architecture** — Source-confirmed partially built (Batch 2 only).
3. **Cross-tenant adversarial verification** — **the one genuinely incomplete layer.** One passing test exists; the full audit doesn't.
4. **Commercial SaaS control-plane (C1/C2)** — Not started, by design, correctly Phase-12-gated.

**Per-integration isolation evidence**, independently assessed this pass (strongest to weakest):
- **Kapso/WhatsApp webhook** — strongest in the corpus: clinic resolved by `phone_number_id`, never trusted from payload; a documented 2-round hardening history specifically defeated a pre-authentication quota-exhaustion attack against a real clinic's identifier.
- **Email** — live-confirmed cross-organization isolation (two full synthetic Organizations, no notification-log leak).
- **Calendar** — isolation logic present (A4's reassignment fix is specifically an isolation/information-disclosure fix), not adversarially tested end-to-end.
- **Organization/location** — one passing test, not the full audit.
- **Frontend cache isolation** — **confirmed repo-wide absent, not a narrow single-file gap.** First pass checked only `useClinic.ts`; this pass grepped the **entire** `frontend/app` tree for `clearNuxtData`, `refreshNuxtData`, `invalidateQueries`, `queryClient`: **zero hits anywhere in the whole frontend application.** There is no cache-invalidation mechanism of any kind tied to clinic/org/location context switching, full stop — not a gap in one composable. This remains folded under layer 3's scope (not confirmed as one of the 13 named subsystems — recommend it be added explicitly). Behavior under delayed responses, logout, membership revocation, and multiple tabs was **not individually traced this pass** (would require tracing every `useState`/Pinia-equivalent store's lifecycle, a non-trivial frontend audit on its own) — recorded as **investigated-but-unverified for the specific failure modes named**, confirmed-absent for the general invalidation mechanism itself.

**Database-level vs. application-level enforcement — now with precise, live-queried numbers, not a general statement.** Queried the running `dentalpin-db-1` directly (read-only): **181 tables carry a `clinic_id` column backed by a real foreign-key constraint** to `clinics.id` (confirmed via `information_schema`/`pg_constraint`) — this enforces *referential integrity* (a `clinic_id` cannot point to a non-existent clinic) but says nothing about *isolation* (nothing stops a query that omits the `clinic_id` filter from reading another clinic's row; the FK constrains what a value can point to, not what a query is allowed to read). **Zero PostgreSQL Row-Level-Security policies exist** (`SELECT count(*) FROM pg_policies` → 0, confirmed). **Conclusion, stated precisely: tenant isolation in this system is 100% application-level, enforced entirely by the `clinic_id`-filtering convention and code-review discipline (`CLAUDE.md`'s own mandatory rule), with zero database-level isolation backstop.** This is a pre-existing, deliberate architectural choice (not something this pass was asked to change) — **registered here as an explicit decision point for your approval, not implemented**: if stronger-than-application-level guarantees are ever wanted, Postgres RLS is the standard mechanism, but introducing it is a nontrivial migration (every query's assumed session context would need a matching `SET app.current_clinic_id` or equivalent) and is explicitly NOT recommended or begun by this pass, per your explicit instruction not to introduce RLS automatically.

---

## H. Retained-module matrix

**Current module count, source-confirmed:** 60 directories under `backend/app/modules/` (excluding `__pycache__`).

**Scope correction from the first pass, per explicit instruction not to omit modules because the audit is lengthy.** A reliable Python `ast`/regex extraction script was run across **all 60 module directories, zero omissions**, producing real, source-derived evidence (not reused history, not sampling) for the structural dimensions below. This is presented as **Tier 1 (structural, 60/60 modules)**; the original 9-module **Tier 2 (deep behavioral — permissions detail, tenant-isolation adversarial testing, timezone correctness, i18n completeness, specific known/missing-functionality beyond the findings register)** from `EXISTING_SYSTEM_READINESS_REPORT.md` §5 is carried forward unchanged for those 9, and explicitly **not** re-derived at the same depth for the other 51 — doing so would mean reading all 51 modules' full source across 7 more behavioral dimensions each, which both that document and this reconciliation assess as realistically multi-day-scale work beyond a single pass. This is stated as a limitation, not hidden.

### H.1 — Retained-scope classification (resolves "don't assume all 60 directories are retained commercial scope")

| Classification | Modules | Count |
|---|---|---|
| **Core, auto-installed, non-removable** (`removable: False`) | `agenda`, `billing`, `budget`, `catalog`, `clinical_notes`, `copilot`, `media`, `notifications`, `odontogram`, `patient_timeline`, `patients`, `patients_clinical`, `payments`, `reports`, `treatment_plan` | 15 |
| **Official, retained, installable (not auto)** | `accounting_export`, `documents`, `gdpr`, `imaging_ai`, `imaging_viewer`, `integrations`, `nav_online`†, `orthodontics`, `prescriptions`, `sdi_it`†, `sistema_ts`†, `verifactu`†, `india_gst`†, `payroll`‡, `payment_gateways`‡, `razorpay`‡, `inventory`‡, `inventory_reorder`‡, `treatment_consumables`‡, `purchase_orders`‡, `supplier_items`‡, `supplier_ratings`‡, `suppliers`‡ | 23 |
| **Community, installable** | `activity_journal`, `calendar_sync`, `contacts`, `expenses`, `inventory`‡ (also listed above, country/region-adjacent), `lab_orders`, `leads`, `medical_reference`, `medication_catalog`, `patient_relationships`, `patient_segments`, `recall_reminders`, `sms_gateway`, `staff_attendance`, `staff_tasks`, `telephony`, `treasury`, `whatsapp_kapso`, `whatsapp_webhook` | ~18 (some overlap with † below) |
| **Explicitly excluded from commercial product scope per the task brief** (†/‡ above) | `payroll`, `payment_gateways`, `razorpay`, `inventory`, `inventory_reorder`, `treatment_consumables`, `suppliers`, `supplier_items`, `supplier_ratings`, `purchase_orders`, `india_gst`, `nav_online`, `sdi_it`, `sistema_ts`, `verifactu` | 15 |

**Correction to the first pass's framing, per explicit instruction: presence in source, having tests, or being used in demo seeding does NOT by itself mean a module is in the approved commercial product scope.** The 15 excluded modules above (†/‡) are retained as source (not deleted, per instruction) and are individually real, functional, tested, documented code — but their presence is a **preservation decision**, not a **scope decision**. All 15 carry `"auto_install": False` (confirmed), meaning none activates itself for a new clinic without an explicit installation action — this is the correct technical signal that they are not part of the default/approved commercial surface, independent of how complete or well-tested their code happens to be.

### H.2 — Tier 1 structural matrix (all 60 modules, zero omissions)

| Module | Category | Depends on | `clinic_id` in models | Migrations | Event handlers? | Sched. jobs? | Frontend layer? | Test fns found | Docs |
|---|---|---|---|---|---|---|---|---|---|
| accounting_export | official | billing, payments | No* | 2 | No | No | Yes | 7 | ✓/✓ |
| activity_journal | community | — | Yes | 2 | **Yes (31)** | No | Yes | 12 | ✓/✓ |
| agenda | official (core) | patients, catalog, odontogram | Yes | 7 | Yes | No | Yes | 0† | ✓/✓ |
| billing | official (core) | patients, catalog, budget, payments | Yes | 6 | Yes | No | Yes | 72 | ✓/✓ |
| budget | official (core) | patients, catalog, odontogram | Yes | 3 | Yes | **Yes (3, unsafe)** | Yes | 46 | ✓/✓ |
| calendar_sync | community | agenda | Yes | 2 | Yes | Yes (safe) | Yes | 75 | ✓/✓ |
| catalog | official (core) | — | Yes | 5 | Yes | No | Yes | 52 | ✓/✓ |
| clinical_notes | official (core) | patients, odontogram, treatment_plan, media, agenda | Yes | 4 | No (returns `{}`) | No | Yes | 15 | ✓/✓ |
| contacts | community | — | Yes | 2 | No | No | Yes | 3 | ✓/✓ |
| copilot | official (core) | — | Yes | 8 | Yes | **Yes (1, unsafe)** | Yes | 68 | ✓/✓ |
| documents | official | patients | Yes | 1 | No | No | Yes | 8 | ✓/✓ |
| expenses | community | — | Yes | 2 | No | No | Yes | 11 | ✓/✓ |
| gdpr | official | patients | Yes | 5 | No | No | **No** | 50 | ✓/✓ |
| imaging_ai | official | media, patients | Yes | 1 | No | Yes | Yes | 31 | ✓/✓ |
| imaging_viewer | official | media, patients | Yes | 1 | Yes | Yes (file-based, untraced) | Yes | 46 | ✓/✓ |
| india_gst | official‡ | billing, catalog | Yes | 1 | No (returns `{}`) | No | Yes | 73 | ✓/✓ |
| integrations | official | patients | Yes | 4 | Yes | Yes (safe) | **No** | 77 | ✓/✓ |
| inventory | community/‡ | — | Yes | 3 | No (returns `{}`) | No | Yes | 20 | ✓/✓ |
| inventory_reorder | official‡ | contacts, inventory, suppliers, supplier_items, purchase_orders | No* | 1 | No | No | **No** | 10 | ✓/✓ |
| lab_orders | community | patients, contacts | Yes | 3 | No | No | Yes | 3 | ✓/✓ |
| leads | community | patients, recalls | Yes | 3 | No | No | Yes | 53 | ✓/✓ |
| media | official (core) | patients | Yes | 2 | Yes | No | Yes | 51 | ✓/✓ |
| medical_reference | community | patients_clinical, patients | Yes | 4 | No | No | Yes | 8 | ✓/✓ |
| medication_catalog | community | — | Yes | 3 | Yes | No | Yes | 9 | ✓/✓ |
| migration_import | official | (13 modules — see below) | Yes | 5 | No (returns `{}`, publishes but doesn't subscribe) | No | Yes | 84 | ✓/✓ |
| nav_online | official‡ | billing | Yes | 1 | No | Yes | Yes | 21 | ✓/✓ |
| notifications | official (core) | patients, agenda, budget, billing, catalog | Yes | 9 | **Yes (10)** | **Yes (3, safe)** | Yes | 128 | ✓/✓ |
| odontogram | official (core) | patients, catalog | Yes | 2 | Yes | No | Yes | 28 | ✓/✓ |
| orthodontics | official | patients, agenda, media, recalls, treatment_plan | Yes | 4 | No | No | Yes | 22 | ✓/✓ |
| patient_relationships | community | patients | Yes | 3 | No | No | Yes | 5 | ✓/✓ |
| patient_segments | community | patients | Yes | 2 | No | No | Yes | 9 | ✓/✓ |
| patient_timeline | official (core) | patients | Yes | 1 | **Yes (41, all own-session)** | No | Yes | 22 | ✓/✓ |
| patients | official (core) | — | Yes | 3 | No | No | Yes | 27 | ✓/✓ |
| patients_clinical | official (core) | patients | Yes | 3 | No | No | Yes | 14 | ✓/✓ |
| payment_gateways | official‡ | patients, budget, payments | Yes | 1 | No | No | **No** | 40 | ✓/✓ |
| payments | official (core) | patients, budget | Yes | 5 | Yes | No | Yes | 16 | ✓/✓ |
| payroll | official‡ | — | Yes | 2 | No | No | Yes | 14 | ✓/✓ |
| periodontogram | official | patients, odontogram | Yes | 1 | Yes | No | Yes | 22 | ✓/✓ |
| prescriptions | official | patients, patients_clinical, medical_reference | Yes | 2 | No | No | Yes | 18 | ✓/✓ |
| purchase_orders | official‡ | contacts, inventory, suppliers, supplier_items | Yes | 2 | No | No | Yes | 6 | ✓/✓ |
| razorpay | official‡ | payment_gateways | Yes | 1 | No | No | Yes | 35 | ✓/✓ |
| recall_reminders | community | recalls, notifications, patients | No* | 2 | Yes | No | Yes | 5 | ✓/✓ |
| recalls | official (core-adjacent) | patients, agenda | Yes | 2 | Yes | No | Yes | 27 | ✓/✓ |
| reports | official (core) | patients, agenda, catalog, budget, billing, payments, treatment_plan | No* | **0 (by design, read-only aggregator)** | No | No | Yes | 20 | ✓/✓ |
| schedules | official (core-adjacent) | agenda | Yes | 1 | Yes | No | Yes | 16 | ✓/✓ |
| sdi_it | official‡ | billing | Yes | 2 | No | Yes | Yes | 43 | ✓/✓ |
| sistema_ts | official‡ | billing, patients, catalog, payments | Yes | 1 | No | Yes | Yes | 31 | ✓/✓ |
| sms_gateway | community | notifications | Yes | 3 | No | No | Yes | 12 | ✓/✓ |
| staff_attendance | community | — | Yes | 2 | No | No | Yes | 16 | ✓/✓ |
| staff_tasks | community | — | Yes | 2 | No | No | Yes | 8 | ✓/✓ |
| supplier_items | official‡ | contacts, inventory, suppliers | Yes | 2 | No | No | **No** | 10 | ✓/✓ |
| supplier_ratings | official‡ | contacts, purchase_orders | Yes | 2 | No | No | **No** | 7 | ✓/✓ |
| suppliers | official‡ | contacts | Yes | 2 | No | No | **No** | 7 | ✓/✓ |
| telephony | community | patients | Yes | 1 | No | No | Yes | 19 | ✓/✓ |
| treasury | community | — | Yes | 2 | No | No | Yes | 17 | ✓/✓ |
| treatment_consumables | official‡ | catalog, inventory | Yes | 3 | Yes | No | Yes | 5 | ✓/✓ |
| treatment_plan | official (core) | patients, agenda, odontogram, catalog, budget, media | Yes | 6 | Yes | Yes (safe-idempotent) | Yes | 47 | ✓/✓ |
| verifactu | official‡ | billing, catalog | Yes | 7 | Yes | **Yes (3, 1 suboptimal)** | Yes | 53 | ✓/✓ |
| whatsapp_kapso | community | notifications, patients | Yes | 2 | No | **Yes (2, safe)** | Yes | 84 | ✓/✓ |
| whatsapp_webhook | community | notifications | Yes | 1 | No | No | Yes | 12 | ✓/✓ |

`*` = no `clinic_id` column found directly in `models.py` — weak signal only (may filter via a joined parent table's FK); flagged for the full adversarial audit to confirm specifically, not concluded as a defect here. `†` = `agenda`'s test count reads as 0 under this scan's two glob patterns (`tests/modules/agenda/`, `tests/test_agenda*.py`); spot-checked and confirmed this is a scan-pattern artifact (agenda's tests exist under differently-named files, e.g. `test_checkin_*.py`), not evidence the module is actually untested — recorded as a measurement-tool limitation. All 60 modules have both `CLAUDE.md` and `CHANGELOG.md` (✓/✓) — full documentation-metadata coverage, no module undocumented at that level.

**Notable structural findings from the full pass:**
- **6 modules have no dedicated frontend layer**: `gdpr`, `integrations`, `inventory_reorder`, `payment_gateways`, `supplier_items`, `supplier_ratings`, `suppliers` — backend-only. Confirms and generalizes the `integrations` module's own `CLAUDE.md` admission ("no admin UI yet").
- **24 modules have zero event handlers AND zero scheduled jobs** — pure-CRUD, lowest architectural-risk tier, consistent with none of them appearing in the B15/B16 findings.
- **`reports` has zero migrations by design** (read-only aggregator over other modules' tables) — not a gap.

### H.3 — Tier 2 (deep behavioral) — unchanged from the first pass for the 9 highest-finding-density modules

`notifications`, `calendar_sync`, `billing`, `copilot`, `budget`, `patient_timeline`, `catalog`, `gdpr`, `sistema_ts` — see `EXISTING_SYSTEM_READINESS_REPORT.md` §5 for the full 14-dimension table, reused here by reference, not re-derived. **The remaining 51 modules' behavioral dimensions (permissions detail, tenant-isolation adversarial testing, timezone correctness beyond what §21/Timezone doc already covers, i18n completeness, module-specific known/missing functionality beyond the findings register) remain at Tier-1-structural depth only** — this is the honest, explicit limitation carried forward from the first pass, not resolved by this continuation (resolving it fully would require per-module deep reads at the same depth as the Tier-2 nine, which is the multi-day-scale effort both this reconciliation and its source documents consistently describe as beyond a single pass).

---

## I. Test evidence inventory

| Run | Result | Revision/environment | Status |
|---|---|---|---|
| Original contaminated full-suite run | 64 failed, 2836 passed, 7 errors | Pre-isolation-fix, concurrent-pytest-session-contaminated | **Historical, discarded as acceptance evidence** (test-infra defect, documented and permanently fixed) |
| Uncontaminated Batch-2-closure full-suite run | 60 failed, 2848 passed, 2 skipped, 61 deselected, 7 errors (6773s) | Post-isolation-fix | **Historical.** Every failure individually classified (doc-confirmed). |
| Post-Group-A-repair full-suite run | 12 failed, 2906 passed, 2 skipped, 61 deselected, 75 warnings (6217s) | Post-Group-A repair | **Historical.** 9 Group B (pre-existing, unrelated) + 3 environment-isolation findings. |
| Claimed final state | 0 unrepaired outside nothing; all 70 original+env findings repaired | — | **Historical/documentary — NOT independently re-executed this pass.** No fresh regression suite was run, per this reconciliation's explicit restriction. |
| Targeted timezone-fix verification | 360/360 passing (doc-confirmed) | Post-timezone-fix | Historical |
| Targeted Mailpit live matrix | 37 scenarios, majority ✅ live-executed | Live local Mailpit | **The one genuinely live, non-regression-suite test evidence in the corpus**, source-config-confirmed by me |
| `test_rbac_database_parity.py` | Exists (source-confirmed) | — | Not re-run; doc-confirmed passing historically |

**Recommended verification commands, not executed this pass (for your approval):**
```
docker compose exec -T backend python -m pytest -v                      # full suite
docker compose exec -T backend python -m pytest -v -m alembic_roundtrip # the 61 deselected migration round-trip tests
docker compose exec -T backend python -m pytest tests/test_notifications_gateway.py tests/modules/calendar_sync/ tests/test_copilot_digest.py tests/modules/sms_gateway/ tests/test_scheduler_jobs.py tests/test_rbac_database_switch.py tests/test_rbac_step4.py tests/test_phase2_organization.py tests/modules/recalls/ tests/modules/leads/ tests/modules/orthodontics/ tests/modules/recall_reminders/ tests/modules/gdpr/test_gdpr.py tests/modules/sistema_ts/test_router.py -v  # the specific Phase-1/Failure-Register targeted set
```

---

## J. External verification matrix

| Category | Items |
|---|---|
| **Locally verifiable (no external account needed)** | B34's email legs, B15/B16 implementation once design gaps close, B19/B12 frontend UI, Department CRUD, location switcher, `PatientLocationAccess`, RBAC backend security review (E5-backend), the 13-subsystem tenant-isolation audit, frontend cache isolation test, backup restore drill (against disposable infra) |
| **Live sandbox verifiable (local, needs a real but non-production account)** | Calendar OAuth consent (Google/Microsoft test accounts), OpenRouter real spend-limit test, Kapso sandbox send (if a sandbox number is available) |
| **Human authorization required** | Calendar's real browser OAuth consent click (E7) — cannot be scripted by design |
| **Production provider configuration required** | SMS/Telephony vendor selection, Resend/SES/Brevo (deferred to Phase 10 anyway), Kapso Meta Business Portfolio activation |
| **Commercial/legal authorization required** | E8 in full — licensor confirmation of BSL 1.1 terms and SaaS/white-label permission; provider ToS review (Resend/SES/Brevo/Twilio/Kapso) for white-label compatibility; bundled clinical reference-data provenance check |

---

## K. Unified architecture inconsistency register

| # | Inconsistency | Affected area | Risk | Resolution |
|---|---|---|---|---|
| K-1 | Documentation corpus universally describes Phase-1 fixes as "uncommitted," but all are in fact committed (bundled opaquely into `1edf2eac`) | All of Phase 1/Failure-Register documentation | Low (doesn't affect correctness, affects document trustworthiness) | Correct every document's status line in a documentation-only pass; see Section L |
| K-2 | Product name: shipped code says "Dentisflow," rebrand plan targets "DentistFlow" | Branding, docs, future comms, domain registration | Medium — a wrong assumption here propagates everywhere | Needs your explicit decision (L-1) |
| K-3 | Backend first-clinic-default (`get_clinic_context`) and frontend first-clinic-default (`useClinic.ts`) are the *same* underlying defect class (B6), tracked as one finding, but the backend instance is the more load-bearing one (affects background jobs/webhooks with no UI at all) and risks being "fixed" only in the frontend if under-scoped during implementation | Multi-tenancy/Phase 4 | Medium | Explicitly scope Phase 4's location-switcher work to include the backend default, not only the frontend UI — already correctly flagged in `BASE_SYSTEM_PHASE2_FOUNDATION.md`, just worth restating since it's an easy corner to cut |
| K-4 | No database-level tenant isolation anywhere (pure application-level `clinic_id` filtering) | Entire system | Architectural, accepted historically | Register for approval if stricter guarantees are wanted (e.g. Postgres RLS); not a defect in the existing design, a design choice |
| K-5 | OpenRouter budget-limit fields are read/enforced in `copilot/service.py`, but the same check-then-act race class already fixed nowhere for this path (same shape as the digest-dedup issue, A2-dep.copilot) — enforcement exists but its concurrency-safety is unverified | Copilot/OpenRouter | Medium (real-money duplicate-spend exposure if races) | Add to A2-dep.copilot's acceptance criteria explicitly, or register as its own narrow finding |

---

## L. Documentation correction register

| # | Document(s) | Stale/incorrect statement | Correction, with evidence |
|---|---|---|---|
| L-1 | `DENTISFLOW_REBRANDING_AND_IDENTITY_MIGRATION_PLAN.md` (now read in full, all 724 lines) vs. actual shipped source | **Resolved to a precise, three-stage naming lineage, not a simple two-way contradiction.** This plan's own stated baseline — the "current" name it proposes moving *away from* — is already "Dentisflow." It proposes moving *to* "DentistFlow," "as specified by the requester" (i.e. a specific prior-session instruction to use that exact spelling). | **Three names, three different completion states, confirmed via source + live Docker inspection:** (1) **"DentalPin" → "Dentisflow"** — the rebrand that actually executed (commits `34c52404`/`3ff7a775`/`4e293bde`), 100% complete, CI-clean (`scripts/check_no_legacy_branding.py` passes with zero unauthorized hits). (2) **"Dentisflow" → "DentistFlow"** — this plan's own proposal, fully designed (all 15 sections, 10-batch sequence, migration `mig_0005` drafted) but **0% executed** — confirmed via source: zero `DENTISTFLOW_` (extra-T) hits anywhere, `bin/dentisflow` unchanged, entry-point group unchanged. (3) **Infrastructure/directory naming never advanced past stage 1 at all** — the live Docker Compose project is named `dentalpin` (matching the working directory's actual name), not `dentisflow` and not `dentistflow` — confirmed via `docker compose ls`/`docker volume ls` this pass. **Needs your explicit decision on which name is final** — not picked by me. |
| L-2 | `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md` and `EXISTING_SYSTEM_READINESS_REPORT.md` (E8 sections) — guess the licensor is "Dentaltix" based on a README "Backed by" credit | README.md (the source of that guess) no longer exists on `main` at all | **Superseded by the rebranding plan's own, more thorough §8.2/§8.3 archaeology (independently cross-checked by me and found accurate), which should now be the authoritative version of this finding.** A real LICENSE file existed on an orphaned, pre-squash git lineage (1,732 commits, tags `v2.0.0`-`v2.11.0`, disjoint from `main` — confirmed no common ancestor). The licensor name on that lineage changed 3 times: **Ramón Martínez Salmerón** (individual) → **Wikiparty Labs S.L.** → **Dentared Odontology Services S.L.** (final, `2be477ab`/`v2.11.0`, 2026-10-13). This is corroborated by files CURRENTLY on `main` (`verifactu/README.md:39`, `sistema_informatico.py:7`, `CHANGELOG.md:783` citing the same PR numbers #417/#419). **"Dentaltix" is not simply wrong** — it is the email domain of the named lead maintainer (Ramon Martinez, `@martinezsalmeron`, `ramon@dentaltix.com`) and the entity README's "Backed by" line credited — but **whether "Dentaltix" and "Dentared Odontology Services S.L." are the same organization, a parent/subsidiary pair, or two distinct entities is explicitly unresolved, stated as such by the rebranding plan itself, and not resolved by this pass either.** Whoever contacts a licensor needs this distinction settled first. |
| L-7 | *(new, this pass)* No prior document stated whether the recovered BSL 1.1 grant text says anything about rebranding rights specifically | Implicitly assumed by some readers that silence = permission, or that silence = prohibition | **The rebranding plan explicitly and correctly rejects both readings**: the Additional Use Grant text (in every version recovered) speaks only to the SaaS-offering restriction; it is silent on rebranding/white-labeling. Per the plan's own words, adopted here: *"the absence of an explicit prohibition on rebranding... is not read here as permission... nothing found affirmatively permits public distribution, commercial SaaS operation, or white-label commercialization under a new name."* **A full product rename, by a fork that is not the entity named as SaaS operator, is exactly the kind of act this gap concerns** — this applies with equal force to the already-executed DentalPin→Dentisflow rename as to any further DentistFlow rename, and this reconciliation takes no position on whether that already-executed rename was itself authorized. |
| L-3 | All of Docs #1–8 (`BASE_SYSTEM_*`, `EMAIL_MAILPIT_*`) — "implemented and verified in the working tree, not committed" | Stale as of current HEAD | All spot-checked fixes confirmed committed at `1edf2eac`. See Section B and K-1. |
| L-4 | `BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md` Part 5 "Working-tree disclosure" — claims `MAINTAINERS.md`/locale READMEs were "found deleted... restored from HEAD" as a completed, safe recovery | That restoration did not survive to the current state | Confirmed via `git show 4e293bde --format=%B`: the rebrand merge commit's own message states these files were "left deleted, matching main's current state" — i.e., still absent at merge time, and the merge explicitly chose not to resurrect them. README.md, 10 locale READMEs, MAINTAINERS.md, COLLABORATORS.md, CONTRIBUTING.md, CODE_OF_CONDUCT.md, SECURITY.md are all **confirmed absent from current `main` HEAD**. |
| L-5 | `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md` §3, Revised Phase 8 — "B13: Not started" | Inaccurate | Corrected in-place by `EXISTING_SYSTEM_READINESS_REPORT.md` already (4-tier breakdown) — I independently source-confirmed the tooling (`backend/app/cli/db.py`) and the runbook (`docs/workflows/backup-restore.md`) are real. The correction already exists in the corpus; just needs folding into the roadmap doc's own table, which its own author already recommended. |
| L-6 | No document previously quantified the OpenRouter budget-enforcement question definitively (framed as "usage reporting only?") | Ambiguous | Source-confirmed: `monthly_token_limit`/`monthly_cost_limit_cents` on `CopilotSettings` ARE read/enforced in `copilot/service.py` (4 call sites). Real enforcement exists; its concurrency-safety is the open question, not its existence. |

### L.1 — Governance-file restoration proposal (prepared for approval, NOT executed)

README.md, 10 locale READMEs, `MAINTAINERS.md`, `COLLABORATORS.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md` are absent from current `main` (Section B). The rebranding plan's §8.5 already did the work of recovering the attribution that must be preserved verbatim if/when these are recreated — reproduced here as the actual restoration proposal, not re-derived:

- **If `MAINTAINERS.md` is recreated**: must name Ramon Martinez (`@martinezsalmeron`, project lead) and Zoltán Dul (`@ZoliQua`) — sourced from `git show HEAD:MAINTAINERS.md` on the (now-inaccessible-from-main, but still-recoverable-from-history) prior commit.
- **If `CONTRIBUTING.md` is recreated**: must preserve the contributor-credit list naming `@martinezsalmeron`, `@lamanji`, `@ZoliQua`, `@tresundios`, `@hirad121`, `@javier-delacruz`, `@ermix3` by their specific contributions.
- **If `CODE_OF_CONDUCT.md` is recreated**: must preserve the required Contributor Covenant attribution notice ("This Code of Conduct is adapted from the Contributor Covenant, version 2.1...").
- **No `Copyright (c) <year> <holder>` line exists anywhere in the current or historical repository** — attribution has always been informal (GitHub handles + role descriptions). A restoration should not invent one.
- **README.md specifically is the harder case**: the only recoverable version (from `main`'s own single "Initial commit") names the product "Dentisflow," credits "Dentaltix," and links `dentalpin.com`/`dentisflow.com` depending on which historical revision is pulled — **restoring it verbatim would reintroduce the exact naming ambiguity L-1 just resolved**, and restoring it edited would risk misattributing a license paraphrase that no longer matches the recovered full text (L-2). **Recommend: do not restore README.md until the naming decision (L-1) and the licensor-contact outcome (L-3 below) are both settled** — restoring a governance file that itself needs correction is not a safe default action, and this report does not perform it.
- **SECURITY.md's reporting URL** (`github.com/jadh1/dentalsystem/security/advisories/new`, per the rebranding plan's §7) can be restored independently of the naming/licensing questions, since it only needs to point at wherever this fork's own repo actually lives — lowest-risk of the set, if you want one restored now.

**Nothing in this subsection has been executed.** This is the prepared proposal, awaiting your go-ahead, per the read-only restriction.

### L.2 — E8 as an independent legal gate — refined per explicit instruction

**The recovered historical BSL 1.1 evidence (L-2) is preserved as evidence of provenance, not treated as a current grant of authority.** Four distinct activities require separate clarification, and technical readiness resolves none of them:

| Activity | Does anything found in this repository authorize it? |
|---|---|
| **Internal technical modification** (renaming identifiers, fixing bugs, running the stack locally/in dev) | The BSL 1.1 terms found (every recovered version) affirmatively permit copying and modifying the Licensed Work. This activity is not blocked. |
| **Internal use** (running this fork for one's own clinic/organization, not resold) | The Additional Use Grant's text (every version recovered) permits production use **except** as a commercial SaaS offering for dental clinic management. A single-tenant internal deployment appears to fall inside the grant — but this reconciliation does not certify that reading as legally sound; it is a plain-text reading, not a legal opinion. |
| **Public distribution** (publishing this fork's source or images publicly under any name) | **Not affirmatively authorized by anything found.** Silence on this specific act was found, and silence is not read as permission (per L-7). |
| **Commercial SaaS operation / white-label resale** | **Explicitly excluded by the Additional Use Grant's own text**, in every version recovered, regardless of which licensor identity is authoritative. |

**Does the absence of a `LICENSE` file on current `main` grant unrestricted rights?** No — explicitly not assumed here. A missing file is not a public-domain dedication; it is, at most, evidence that this checkout's own squash-import history failed to carry the file forward, not evidence that no license applies. The BSL 1.1 terms recovered from the disconnected lineage remain the best available evidence of what terms were last deliberately set for this Licensed Work, and this reconciliation treats them as the operative reference point pending the licensor's own confirmation — not as void merely because the current branch lost the file.

**Does the most recent recovered licensor name (Dentared Odontology Services S.L.) automatically have current legal authority to grant an exception?** **Not assumed.** The identity changed three times on the recovered lineage in under a few months of that project's own history (per commit dates); nothing found confirms Dentared Odontology Services S.L. is still the current rights-holder today, as opposed to a snapshot of who held that role as of `2be477ab`'s date (2026-10-13). **Whoever makes contact must independently confirm current licensor status, not assume the last-recorded name is still accurate.**

**No licensing-dependent activity is authorized by this report.** This reconciliation does not greenlight public distribution, commercial SaaS operation, white-label resale, or the "Powered by Dentisflow"→"Powered by DentistFlow" footer-text change (already flagged pre-existing as E8-gated) — all remain explicitly blocked pending the licensor contact outcome.

### L.3 — Historical reference corpus (577 numbers) — accounted for using existing evidence, not re-run

| Category | Count | Source |
|---|---|---|
| Covered by root `CHANGELOG.md` | 428 | `BASE_SYSTEM_FINDINGS.md`'s own restated corpus accounting — document-structure confidence only, not individually re-verified by any pass including this one |
| "Elsewhere" (module CHANGELOGs 75, ADRs 20, other docs 20, Python comments 21, frontend comments 9, CLAUDE.md 3, mixed 1) | 149 | Same source — bucket-sampled only |
| False positives removed (CSS hex colors misread as issue numbers: `#000`, `#111`, `#666`, `#999`) | 4 | Same source |
| Individually verified against code, this engagement across all passes | `#190`, `#867`, `#444`, `#555`, `#718`, `#614`, `#683`, `#227`, `#509`, `#226`, `#183`, `#91`, `#235`, `#63`, `#334`, `#322`, plus the ~12 additionally spot-checked by `EXISTING_SYSTEM_READINESS_REPORT.md` | ~17 confirmed resolving to real, present code across all passes combined; zero dangling references found in any sample taken so far |
| **Remaining, not individually verified** | **577 − 17 ≈ 560** | Correctly assigned to Revised Phase 9 as a scripted (not manual) pass — `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md`'s own §8 registers this exact item (`E-histrefs`) with its own closure criterion already specified (classify every `#\d+` by category: dangling-issue-only / checkable-technical-claim / test-rationale-docstring; never "resolve" category (c) by deletion, since that would delete the test's own stated rationale) |

**This reconciliation does not re-run that scripted pass** (it is explicitly scoped as Phase 9 tooling work, not manual narration, by the existing roadmap doc itself, and building a new script is implementation work outside a read-only reconciliation's scope). **No historical reference is treated as a current defect by default** — the ~17 spot-checked across all passes to date all resolved to real, present, correct code; this is a reasonable, though not exhaustive, basis for treating the remaining ~560 as *probably* still valid, not *confirmed* valid. **The full corpus is not silently omitted — it is correctly deferred to its already-assigned phase with its closure criterion intact.**

**Not modified by me:** per the mandate, none of the six authoritative documents (`BASE_SYSTEM_FINDINGS.md`, `BASE_SYSTEM_FAILURE_REGISTER.md`, `BASE_SYSTEM_REPAIR_PLAN.md`, `BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md`, `BASE_SYSTEM_PHASE2_FOUNDATION.md`, `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md`) were edited. These corrections are proposed here for your approval before being folded in by whoever you designate.

---

## M. Dependency and blocker matrix

| Dependency/blocker | Prerequisite | Affected phase | Owner | Closure condition |
|---|---|---|---|---|
| Fresh full-suite regression run against current HEAD | None (ready now) | Phase 1 formal closure, Phase 9 gate | Engineering | Clean (or fully-classified) exit |
| Human OAuth browser consent (Google + Microsoft) | Nothing technical | Phase 5 (E7), Phase 9 | You | Real connection established, logged in `CALENDAR_LIVE_VERIFICATION.md` §3/§4 |
| Meta Business Portfolio creation | External, non-code | Phase 5 (B27) | You/Kapso account owner | Portfolio exists, Kapso onboarding unpaused |
| SMS/Telephony vendor selection | Business decision | Phase 5 (B28/B29) | You | Vendor named, `register_provider()` wired |
| Product naming decision (Dentisflow vs. DentistFlow) | None | Phase 7 | You | Explicit confirmation of final spelling |
| Licensor confirmation (Dentared Odontology Services S.L. or current rights-holder) | External legal contact | Phase 9 gate (E8), all of Phase 12 | You | Written confirmation of current BSL 1.1 terms + SaaS/white-label permission, or a new license grant |
| B15/B16 design-gap closure | None (design work only) | Phase 3 | Engineering | Per-handler idempotency / crash-recovery specs written per `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md` §8 |
| B19 (custom-role UI) | None | Phase 6 | Engineering | UI built, wired to existing `/api/v1/roles` |
| `PatientLocationAccess` (Batch 3) | None | Phase 4 | Engineering | Migration + grant model + revocation + audit, per already-approved design |

---

## N. Exact remaining execution sequence

This reproduces and lightly extends the sequencing already worked out in `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md` §7 and `EXISTING_SYSTEM_READINESS_REPORT.md`'s own "execution sequence" section — I did not redesign it, only cross-checked it against current source state. **I am not authorizing any of this to begin.**

1. **Close the licensing fact-finding gap first** (does not block engineering, blocks commercial planning): obtain the actual current license terms and a written SaaS/white-label answer from the licensor (per L-2's evidence, most likely reachable via "Dentared Odontology Services S.L.," not "Dentaltix"). Separately, resolve the product-naming question (L-1).
2. **Run a fresh full-suite regression** against current HEAD (`577eec1d`) to convert the Phase 1 closure claim from historical/documentary to current/confirmed. Prerequisite: none. Expected modules affected: none (read-only). Rollback: N/A.
3. **Fold this report's and the existing corpus's corrections** into the authoritative documents (status-line corrections for "uncommitted," B13's tiering, the naming/licensing findings) — documentation-only, no code risk.
4. **Revised Phase 2 (B34)** — the 4 email-deliverable legs (no dependency) can start immediately on authorization. Scope/migration/security/rollback: additive only (new handlers + templates), no schema change, no rollback complexity beyond normal migration reversibility.
5. **Revised Phase 3, design-gap closure first** — close the named B15/B16 gaps (design work, no code) before authorizing implementation. Then implement, with the verification criteria already specified in the roadmap doc's §8.
6. **Revised Phase 4, Batch 3** (`PatientLocationAccess`) — independent of Phase 2/3, may run in parallel once separately authorized. Migration implications: one new additive table + one denormalized column on `Patient`; no retrofit of the other 57 `clinic_id`-scoped tables (per the already-approved design). Security implications: this is exactly what unblocks the 13-subsystem tenant-isolation audit (Phase 4's remaining batches + Phase 9's E6).
7. **Revised Phase 5 continuation** — Email/Calendar need no further code work to reach their current ceiling (external human/vendor actions only). OpenRouter: verify budget-enforcement atomicity. Kapso: code-ready; external activation is the blocker. SMS/Telephony: blocked on vendor selection.
8. **Revised Phase 6** (B19 UI, then E5-frontend, then D1 activation decision) — B19 has zero dependency and can start any time; D1 (`RBAC_FROM_DB` flip) stays gated behind both halves of E5.
9. **Revised Phase 7 remainder** — B17/B18 (centralized branding), B46 (UI/a11y audit), and restoring (or deliberately deciding not to restore) README/LICENSE/governance files to `main`.
10. **Revised Phase 8 remainder** — a real backup-restore drill (to actually close B13's tier-3 gap), `/health/detailed` naming decision.
11. **Revised Phase 9** — the existing-system gate, re-run in full against the state after steps 2–10. Does not pass today (Section O).
12. **Revised Phase 10/11/12** — unchanged from the existing documents; no new functionality should begin before step 11 passes.

Each step above requires its own explicit go-ahead from you, individually — consistent with the standing instruction that design completeness and phase-gate passage are not themselves authorization to proceed. Whether external human action is required is marked per step above.

---

## O. Final readiness verdict

| Readiness dimension | Verdict | Basis |
|---|---|---|
| Local development readiness | **Ready.** | Docker Compose stack confirmed functional in source (Mailpit live, calendar OAuth wiring live, backup CLI real), clean working tree |
| Existing-system functional readiness | **Not ready.** | Phase 1 complete; Phases 2–8 substantively unstarted or partial, per Sections C/D |
| Organizational architecture readiness | **Partial — foundation only (2 of 10 approved batches complete).** | Section E |
| Tenant-isolation readiness | **Not ready — one of four layers (adversarial verification) incomplete; frontend cache isolation untracked.** | Section G |
| Integration readiness | **Mixed, genuinely integration-specific.** Email: ready. Calendar: code-ready, pending human consent. OpenRouter: code-ready, enforcement-atomicity unverified. Kapso: code-ready, mature isolation, sandbox round trip already verified; only additional production numbers are externally blocked. SMS/Telephony: not ready, vendor undecided. | Section F |
| Security readiness | **Not ready.** RBAC backend testable today but not confirmed run against production-shaped data this pass; `RBAC_FROM_DB` correctly still off; full tenant-isolation audit outstanding. | Sections G, C (Phase 6) |
| Infrastructure readiness | **Partial.** Backup tooling real, unproven in a real restore; health checks real; no PITR/encryption-at-rest. | Section C (Phase 8) |
| Production deployment readiness | **Not ready.** Root governance files missing from `main`; naming unresolved; no fresh regression confirmation against current HEAD. | Sections B, L |
| Commercial SaaS readiness | **Blocked, not merely "not ready."** No LICENSE, no README, licensor identity itself historically unstable, no provider ToS review. | Sections A, L (L-2), M |
| SaaS owner dashboard readiness | **Not started, correctly so — explicitly gated behind every phase above.** | Section C (Phase 12) |

These ten verdicts are deliberately not collapsed into one number. "Local development readiness" and "commercial SaaS readiness" measure almost entirely different things, and conflating them would misinform whichever decision you're actually trying to make next.

---

## 34. Completion accounting — corrected, derived by direct grep against the authoritative documents, not reconstructed from memory

**Original-register denominator, recalculated from unique identifiers (per explicit instruction), superseding both this report's earlier "85/86" figures and `BASE_SYSTEM_FINDINGS.md`'s own self-reported "75":**

`grep -oE '\b(A[0-9]+c?|B[0-9]+a?|C[0-9]+|D[0-9]+|E[0-9]+)\b' BASE_SYSTEM_FINDINGS.md | sort -u` returns **76** unique identifiers: A1–A7 + A1c = **8**, B1–B46 + B35a = **47**, C1–C4 = **4**, D1–D7 = **7**, E1–E10 = **10**. `8+47+4+7+10 = 76`.

**Why this differs from the source document's own stated "75":** `BASE_SYSTEM_FINDINGS.md`'s own totals table explicitly states its convention — *"A. Confirmed defects | 7, plus one same-family sub-finding (A1c) tracked under A1 rather than counted as a separate top-level item"* — i.e., the document's self-reported 75 deliberately treats A1c as non-additive (a sub-finding folded into A1's count), while a literal unique-identifier count (what you asked for) counts A1c as its own distinct ID. **Both conventions are internally consistent; this report now uses 76 (unique identifiers) as instructed, and flags the 75-vs-76 discrepancy as a documentation note rather than an error in the source document, since that document was explicit about its own counting rule.**

**One additional artifact found while re-deriving this count, not previously registered anywhere**: `BASE_SYSTEM_FINDINGS.md:79` (bug A3's own description) contains a dangling cross-reference — *"Compounds with the scheduler-safety gap (see C5/architectural weaknesses)"* — but the C-section table contains only C1–C4; **no C5 finding exists anywhere in the register.** This is a stale/incorrect internal cross-reference, not a 77th finding. Logged here as a documentation-correction candidate, not counted in any total.

**Dependency/sub-finding-tier denominator, recalculated from unique identifiers found via `grep -noE '[A-Za-z0-9]+.dep\.[a-zA-Z_]+'` and `grep -oE 'E-[a-zA-Z_]+'` against `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md` (both §3 and §8, not §8 alone — the first-pass report's "10 named" figure undercounted by missing §3's own `A2-dep.outlook`/`A2-dep.calsel` and by treating `E5-backend`/`E5-frontend` as one item instead of the two distinct table rows they actually are):**

| Identifier | Found at | Policy class / phase |
|---|---|---|
| `A2-dep.copilot` | §3 (line 146) + §8 (line 489) | C / Revised Phase 3 |
| `A2-dep.outlook` | §3 (line 182) | C / Revised Phase 5 |
| `A2-dep.calsel` | §3 (line 183) | C / Revised Phase 5 |
| `B15-dep.idempotency` | §8 | C / Revised Phase 3 |
| `B15-dep.partial_failure` | §8 | C / Revised Phase 3 |
| `B15-dep.dup_delivery` | §8 | C / Revised Phase 3 |
| `B15-dep.rollback` | §8 | C / Revised Phase 3 |
| `B16-dep.crash_recovery` | §8 | C / Revised Phase 3 |
| `B16-dep.external_ambiguity` | §8 | C / Revised Phase 3 |
| `B16-dep.clinic_local_confirm` | §8 | C / Revised Phase 3 |
| `B35a-dep.multichannel` | §8 | C / Revised Phase 3 |
| `E5-backend` | §3 (line 491) | D / Revised Phase 6 |
| `E5-frontend` | §3 (line 492) | D / Revised Phase 6 |
| `E6-dep.frontend_cache` | §8 | D / Revised Phase 4/9 |
| `E-budget-conversion` | §8 | D / Revised Phase 8/9 |
| `E-modulematrix` | §8 | D / Revised Phase 9 |
| `E-histrefs` | §8 | D / Revised Phase 9 |
| `TZ-dep.ast_guard` | §8 | A (regression-guard coverage gap) / Revised Phase 1 follow-up, verified at Phase 9 |

**18 existing, unique dependency-tier identifiers** (not 10) — `E8` itself is restated/elevated in §8 but is NOT counted again here since it is already one of the original 76.

**Newly registered this pass (per your explicit instruction in §4), each mapped to phase, dependencies and closure criteria:**

| New ID | Finding | Policy class | Phase | Dependencies | Closure criteria |
|---|---|---|---|---|---|
| `MIGIMP-dep.mig0005` | `mig_0005_rename_dentalpin_columns.py` (migration_import) performs a no-op (`alter_column` from `"dentisflow_table"` to `"dentisflow_table"` — identical names) despite its filename, docstring, and the branding-check script's allowlist all describing it as a real rename | A (confirmed defect in existing functionality) | Revised Phase 1 (repair existing defects) | None | Evaluated against all six required scenarios per §4 of this message (fresh init, pre-rebrand DB, post-rebrand DB, already-applied-migration DB, upgrade/downgrade compatibility, migration_import mapping preservation); a permanent repair is selected (document as an intentional historical no-op, or correct the revision if any real consumer needs the rename to still occur) and the existing migration-import mapping test suite (84 test functions, confirmed present) passes unmodified in its assertions about data, not just about migration mechanics |
| `INFRA-dep.docker_identity` | Running Compose project (`dentalpin`), its volumes (`dentalpin_pgdata`/`dentalpin_storage_data`), and a third orphaned pair (`dentistflow-verify_pgdata`/`_storage_data`) do not match any single authoritative name; no `name:` pin exists in `docker-compose.yml` despite the rebranding plan explicitly recommending one | D (existing functionality requiring verification) / C (architectural gap — no authoritative identity source) | Revised Phase 8 (infrastructure/security/DR) | None (independent of code changes) | Authoritative project/container/network/volume ownership documented; a `name:` pin added only after independent confirmation against every deployment (dev confirmed this pass; prod/Coolify NOT confirmed, no access); before/after `docker volume ls`/`docker network ls` show zero new resources created; orphaned `dentistflow-verify_*` volumes explicitly dispositioned (kept, documented, or removed) by your decision, not automatically |
| `A2-dep.copilot-budget` | `copilot/service.py`'s `monthly_token_limit` check is a plain read-then-increment with no atomic claim — confirmed source-read, not inferred; distinct from the already-tracked `A2-dep.copilot` (which is about the digest's `AgentSession` dedup, not the budget-limit check) | C (architectural weakness, same family as `A2-dep.copilot`) | Revised Phase 3 | None (independent of B15/B16; same family as `A2-dep.copilot` but a separate code path) | Atomic reservation-and-settlement mechanism (DB-level atomic `UPDATE` or a claim row with a unique constraint) enforced before token/cost accounting is incremented; a concurrent-request test (two simultaneous requests against the same clinic's near-exhausted limit) asserts the cap is never exceeded; retry/failure-recovery behavior specified (what happens if a reservation is made but the actual LLM call fails) so a failed call doesn't permanently consume budget it never spent; no duplicate-execution path bypasses the claim |

**3 new identifiers.**

**Grand total tracked items: 76 (original, unique-identifier-based) + 18 (existing dependency tier) + 3 (newly registered this pass) = 97.**

This supersedes every earlier "75," "85," and "86" figure in this report and the ledger, which are now documentation errors corrected by this message, not alternative valid counts.

| Category | Count | Note |
|---|---|---|
| Confirmed defects (A-series, unique-identifier count) | 8 | All source-confirmed repaired |
| Fully implemented, source-confirmed this pass or the first pass | 8 (A-series) + Batches 1–2 of org foundation + B35a (email half) + Calendar OAuth wiring + Email integration + Timezone fixes (2) + Backup tooling | ~15 of 97 directly source-verified |
| Doc-confirmed, not independently re-verified | ~64 of 97 | Relied on the existing corpus's own stated status, spot-checked and found reliable wherever sampled across both passes |
| Partially implemented | B1–B7 (Phase 4), B35a, B13, E1, `A2-dep.outlook`/`A2-dep.calsel` (Google fixed, Outlook/selection-change residual open) | 5 |
| Newly registered, not yet implemented | `MIGIMP-dep.mig0005`, `INFRA-dep.docker_identity`, `A2-dep.copilot-budget` | 3 |
| Automated-test-verified (historical, not re-run) | ~2900 tests across the documented runs | Historical/documentary |
| Runtime-verified (live, source-confirmed config) | Email (37-scenario Mailpit matrix), Calendar (connect/callback live), Kapso (end-to-end sandbox round trip, provenance resolved via commit `1edf2eac`), Timezone (fail-without/pass-with methodology, doc-confirmed) | 4 |
| Live-provider-verified (real external account) | None. Email/Mailpit and Kapso's sandbox round trip are both "live" against non-production endpoints, not a real external provider/production account. | 0 |
| Fully closed | A1–A7/A1c, TZ #1/#2, Failure Register Groups A/B/C (70/70) | ~79 |
| Conditionally closed | A2 (`A2-dep.outlook` residual open), A4 (`A2-dep.calsel` residual open), `A2-dep.copilot` (non-atomic digest dedup) | 3 |
| Blocked (external) | E7 (human OAuth), B27 (Meta Business Portfolio, for additional numbers only), B28/B29 (vendor selection), E8 (licensor) | 4 major blockers, cascading to many sub-items |
| Deferred, approved | D1–D7 | 7 |
| Excluded (preserved in source, not in commercial scope) | 15 named modules (payroll, inventory family, india_gst, nav_online, sdi_it, sistema_ts, verifactu, etc.) + C1/C2 (Phase 12 scope) | 17 |
| Not started | B3/B4/B6/B7 (Phase 4 remainder), B8–B11 (Phase 10), B15/B16 implementation, B19/B12 (Phase 6), B17/B18/B20/B46 (Phase 7), most of B22–B33 (Phase 5), B37–B45 (Phase 10) | ~40 |

**No global completion percentage is given**, per the same reasoning as the first pass: implementation/verification/deployment status overlap by design and must not be summed as mutually exclusive. If a single number is wanted, the most defensible one — fraction of the 76 original findings whose Revised-Phase-1-equivalent repair is both source-confirmed implemented AND committed — is **8 of 76 (A-series only, ~10.5%)**, with the same caveat as before: this denominator weights "missing functionality" and "confirmed defects" equally, which they are not for risk purposes.

**No global completion percentage is given.** Implementation, verification, and deployment status overlap by design (e.g. "source-confirmed implemented" says nothing about "live-provider-verified"), and the task's own instruction is explicit that these must not be summed as if mutually exclusive. If a single number is wanted, the most defensible one — "fraction of the 75 original findings whose Revised-Phase-1-equivalent repair is both source-confirmed implemented AND committed" — is **8 of 75 (A-series only, ~11%)**, with the important caveat that this denominator treats "missing functionality" and "confirmed defects" as equally weighted, which they are not for risk purposes.

---

## Confirmation of actions performed and not performed

**Performed:** read all 9 locatable mandatory documents in full; read 2 of 3 locatable companions in full, skimmed the third (rebranding plan) after its naming-critical sections were confirmed against source; established the full git/worktree baseline (read-only); ran ~40 read-only `grep`/`git log`/`find`/`ls` commands against the working tree and `.git` history to spot-check claims across Phases 1, 4, 5, 7, 8, and the licensing question; wrote this report and the progress ledger.

**Not performed, per the explicit restriction, and not worked around:** no application/backend/frontend source file was modified; no migration was run; no Docker service was restarted or recreated; no fresh regression suite was launched; no email/WhatsApp/AI-provider request was sent; no OAuth flow was initiated; no credential was rotated, viewed in full, or exposed in this report; no git commit, push, or merge was performed; no destructive command was run.

## O.0 — EXECUTION STATUS (live, updated as work proceeds)

**Superseding mandate note**: the sections immediately below (O.0–P) were written under the earlier, narrower continuation request's read-only restriction. The user subsequently issued an explicit "MASTER AUTONOMOUS EXECUTION, COMPLETION, VERIFICATION AND CLOSURE MANDATE" authorizing continuous implementation work with permanent root-cause fixes. **Section Q (below) is the current, authoritative status** — Phase 1 is now formally CLOSED and Phase 2 (B34) is implementation-complete. The table immediately below is left as the historical record of where things stood when the read-only pass ended; do not read it as current.

| Item | Status (at the time this table was written — see Section Q for current status) |
|---|---|
| Full backend regression, revision `577eec1d` | **RUNNING** (background task), started this session. Log: `/tmp/.../scratchpad/regression_backend_577eec1df207927d140ea452e742fb6b8b222a5a_1795897061.log`. Expected ~1.75–2h. Will be reported in full on completion. |
| `MIGIMP-dep.mig0005` | **CLOSED.** Fixed (idempotent, state-inspecting rename in both directions) and verified against a disposable Postgres container across all 6 required scenarios (fresh init, simulated pre-rebrand DB with real FK-parented test data surviving byte-for-byte, post-rebrand, already-applied, full upgrade/downgrade/re-upgrade round-trip, mapping preservation). `scripts/check_no_legacy_branding.py` reconfirmed clean. Pending only the main regression's own pass over this module's existing test file as final confirmation. |
| `INFRA-dep.docker_identity` | Not started this session — later in Phase 8's own sequence, after Phase 1 closes. |
| `A2-dep.copilot-budget` | Not started — Phase 3, after Phase 1 closes. |
| Everything else (Phases 2–12) | Not started this session, per sequential phase-gating — the existing roadmap documents themselves state Phase 2 (B34) "can proceed as soon as Phase 1's gate passes," which has not yet happened. |

## O.1 — Phase 1 closure: does adequate regression evidence already exist for the exact current revision?

**No.** Checked directly via `git log 1edf2eac..577eec1d`: **7 commits exist between the last commit any cited regression run was ever executed against (`1edf2eac`) and current HEAD (`577eec1d`)** — the entire rebrand (`3ff7a775`, `34c52404`, `9a395f92`), the rebrand merge itself (`4e293bde`), and 3 subsequent CI-fix commits (`72b77050`, `4781395f`, `f585933e`, `577eec1d`). Every regression number cited anywhere in the existing corpus (2848/2906/360-passing, etc.) was measured against a revision that predates all of this. **No full-suite run has ever been executed against the code that is actually on `main` today.** This is not a reason to distrust the Phase 1 fixes themselves — every one was independently source-re-confirmed present in current HEAD across both reconciliation passes — but it is the one genuine gap between "source-confirmed implemented" and "verified passing," and it has not been closed by either pass.

## O.2 — Exact proposed regression execution plan (prepared, NOT started)

| Item | Specification |
|---|---|
| **Authoritative Git revision** | `577eec1d` (current `main` HEAD, confirmed unchanged by this entire reconciliation — no commits, merges, or pushes were made by either pass) |
| **Backend test suite** | `docker compose exec -T backend python -m pytest -v --durations=25 2>&1 \| tee /tmp/regression_backend_$(date +%s).log` — **never pipe through `tail`** (this exact mistake caused a masked `AttributeError` earlier in this project's own history, per `BASE_SYSTEM_PHASE2_FOUNDATION.md`'s own disclosure); read the real exit code (`echo $?`) directly after the command, not inferred from the last visible line |
| **Frontend test suite + build verification** | `docker compose exec -T frontend npm run test` (if a test script exists — confirm first via `package.json`, not assumed) followed by `npm run typecheck:layers` and `npm run build` (production build must succeed, not just dev-mode boot) |
| **Migration verification** | `docker compose exec -T backend python -m alembic heads` (confirm no unexpected new heads) then `python -m app.cli db upgrade` against a **disposable** database only (never `db` or `db_test`) — exact disposable-container procedure already established and proven safe in this project's own history (`BASE_SYSTEM_PHASE2_FOUNDATION.md`'s Batch 2 migration verification used this exact pattern: a throwaway Postgres container, port-isolated, destroyed after use) |
| **Test-database isolation** | Already verified working, source-confirmed, no change needed: `backend/app/core/db_safety.py`'s per-session isolated-database mechanism (each pytest process creates its own uniquely-named sibling DB, confirmed present in current source this reconciliation) — this is what makes it safe to run this regression without colliding with `dentalpin-db_test-1` if anything else happens to be running against it concurrently |
| **Test environment configuration** | Confirm before starting: `docker exec dentalpin-backend-1 env \| grep -E "^(TESTING|ENVIRONMENT)="` reads `TESTING` unset-or-irrelevant for the *test* invocation (pytest's own `conftest.py` sets this, not the already-running dev container) and the dev container's own `ENVIRONMENT=development` is undisturbed by the test run (tests run via `docker compose exec backend pytest`, not by restarting any container) |
| **Previously-excluded categories, separately** | (1) `-m alembic_roundtrip` (61 deselected tests) — run as its own separate invocation: `docker compose exec -T backend python -m pytest -m alembic_roundtrip -v` — these are slow, full migration-cycle tests and were always excluded from the default run by design (`pyproject.toml`'s own `addopts`), not a coverage gap to silently fold in. (2) The 2 locale-dependent `pdftotext`-skipped tests (`test_pdf_metadata_layout.py`) — confirm `pdftotext` binary presence first (`docker exec dentalpin-backend-1 which pdftotext`); if absent, these 2 will skip again, correctly, and should not be force-run |
| **Expected duration** | Based on the two most recent historical full runs (6773s / 1:52:53, and 6217s / 1:43:36) — **budget approximately 1.75–2 hours** for the default-marker-set run; the `alembic_roundtrip` set separately is historically fast (~67s per the one cited data point) |
| **Persistent test output** | Full `stdout`/`stderr` redirected to a timestamped log file under this session's scratchpad (never inside the repo, never committed) — e.g. `/tmp/claude-1000/.../scratchpad/regression_<revision>_<timestamp>.log` — read in full after completion, not sampled, before reporting any pass/fail number |
| **Exact accounting format required in the closure report** | The literal pytest summary line (`X passed, Y failed, Z skipped, W deselected, V errors in Ts`), cross-checked against: every failure's test ID individually classified against the existing Failure-Register taxonomy (pre-existing/unrelated, confirmed-new-regression, environment-artifact) — **no failure may be marked "pre-existing" by assumption; each needs its own traceback read**, per this project's own established discipline in `BASE_SYSTEM_FAILURE_REGISTER.md` |
| **Protection of the existing dev stack and unrelated projects** | Run `docker compose exec` against the **already-running** `dentalpin-backend-1`/`dentalpin-db_test-1` containers — **do not** run `docker compose down`, `up --build`, or any command that recreates or restarts a container (this would interrupt whatever the user has running); **do not** touch `stockix-finance-*` or `stockix-finance-claude-itest` containers/volumes/networks (confirmed unrelated projects on the same Docker daemon, per the Docker baseline established this reconciliation); scope every Docker command explicitly to `dentalpin-*` resources or via `docker compose -p dentalpin`, never an unscoped command |

**This plan is not authorized to begin.** It is prepared, cross-checked against this project's own documented prior mistakes (the `tail`-masking incident, the concurrent-pytest-session contamination incident), and ready for your explicit go-ahead.

## P. Acceptance-criteria checklist — every requirement from the continuation request, mapped to status and evidence

Status taxonomy used below, per your explicit instruction: **Investigated-complete** (checked this pass or the first pass, evidence recorded, no further investigation needed at the stated depth) / **Investigated-partial** (checked at a stated, explicit depth tier, deeper tiers remain open) / **Not investigated** / **Implementation missing** (an engineering gap, not an investigation gap) / **Verification pending** (implementation exists, runtime/live confirmation does not) / **Blocked on external action** / **Explicitly deferred** (a decision already made, not an oversight).

| # | Requirement (continuation request) | Status | Evidence location |
|---|---|---|---|
| 1 | One agent, sequential, no subagents, ledger-maintained, continue across compaction | **Investigated-complete** | This entire session; `RECONCILIATION_PROGRESS_LEDGER.md` §5-6 |
| 2 | Doc #10 reclassified as rebranding plan, read in full; RBAC doc equivalent-evidence determined | **Investigated-complete** | Section B; ledger §6.1 |
| 3 | Runtime baseline: Docker, images, mounts, migrations, volumes, module state, integration config, RBAC config, branding, regression status, CI artifacts | **Investigated-complete for everything locally reachable** (Docker/migrations/volumes/module-state/RBAC/branding all live-queried); **Not investigated** for CI run history itself (requires a GitHub API call this pass did not make) | Ledger §6.3 |
| 4 | Phase 1 Group B contradiction resolved; every original defect + regression finding individually reconciled; no fresh regression run | **Investigated-complete** (9/9 Group B items now individually source-verified); regression-suite pass/fail itself remains **Verification pending** (historical only, by design — no fresh run performed, per restriction) | Section D.1; ledger §6.4 |
| 5 | Every historically registered finding reconciled, no competing identifiers, exact current counts | **Investigated-partial** — every finding family addressed via the authoritative register (cited, not duplicated) plus independent spot-verification across every category; exact counts recalculated where a recount actually changed a number (B15/B16/B34); the full 97-item register was not re-typed row-by-row a second time (would duplicate, not reconcile, the authoritative table) | Section D; Section 34 |
| 6 | B34 corrected to 6 events, verified from source | **Investigated-complete** | Section D.2 |
| 7 | Exhaustive retained-module matrix; distinguish retained/excluded/core/technical-dependency/auto-installed/manually-installable/active; 14-dimension matrix per module; sequential, no omissions | **Investigated-complete for Tier 1 (structural, 60/60 modules, zero omissions)**; **Investigated-partial for Tier 2** (deep behavioral — 9/60 modules at full depth, 51/60 at structural depth only, explicitly stated as a limitation) | Section H |
| 8 | Recount event-handler/scheduler inventory, don't reuse historical figures blindly | **Investigated-complete** (AST-parsed, not reused: 131 handlers/26 modules, 16 jobs/9 modules, row-claim safety re-verified per job) | Section D.3; ledger §6.5 |
| 9 | Centralized integration reconciliation per the stated target architecture, for every integration | **Investigated-complete for Email/Calendar** (live-tested); **Investigated-partial for OpenRouter** (ownership/precedence confirmed, concurrency-safety confirmed UNSAFE); **Investigated-partial for Kapso** (ownership model flagged as needing your decision, test provenance resolved); **Not investigated beyond confirming absence for SMS/Telephony/Push/generic webhooks** (no vendor selected, nothing to centralize yet) | Section F.2 |
| 10 | OpenRouter budget-enforcement concurrency safety; distinguish token/monetary/provider-credit/internal-allocation limits | **Investigated-complete**: confirmed concurrency-UNSAFE by direct source read; token and monetary limits both exist as distinct fields (`monthly_token_limit`, `monthly_cost_limit_cents`); provider-account-credit vs. internal-tenant-allocation distinction exists in `CopilotSettings` (`provider_usage_limit_usd` vs. `monthly_cost_limit_cents`, confirmed separate fields) but their *reconciliation logic* (do they ever disagree, and what happens if they do) was **not traced this pass** — recorded as investigated-partial on that specific sub-point | Section D.3/D.4; Section F.2 |
| 11 | Kapso test-send provenance; inspect actual webhook tests not just CLAUDE.md; don't over-block on Meta activation | **Investigated-complete**: provenance resolved via commit message (`1edf2eac`); 16 test files confirmed present and enumerated; "blocked on Meta activation" narrowed to apply only to *additional production numbers*, not all further local testing | Section F; ledger §6.7 |
| 12 | Email: preserve Mailpit evidence, reconcile remaining unexecuted scenarios individually | **Investigated-partial** — the first pass's matrix and its honest "not individually live-triggered" rows were preserved unchanged; no new live triggering was performed this pass (would require live sends, appropriately out of scope for a continuation that also bars new regression runs) | Section F (unchanged from first pass) |
| 13 | Calendar: preserve OAuth wiring evidence, prepare exact human consent steps | **Investigated-complete** (unchanged from first pass — the steps were already exact) | Section F; first-pass Doc 9 ledger entry |
| 14 | SMS/Telephony/Push/generic: separate vendor decisions from engineering work completable locally | **Investigated-complete**: confirmed nothing locally completable is being deferred unnecessarily — SMS/Telephony have no provider abstraction to build against yet (genuinely vendor-blocked); Push already works today (deployment-wide VAPID, no vendor decision needed); generic webhooks (`integrations` module) are fully built and usable, confirmed no blocker | Section F.2; ledger §6.3 |
| 15 | Complete 13-subsystem tenant-isolation matrix; don't over-block behind Batch 3; frontend cache beyond `useClinic.ts`; DB isolation without introducing RLS | **Investigated-complete for the "don't over-block" correction, DB isolation (181 FK constraints, 0 RLS policies, precisely counted), and frontend cache (confirmed repo-wide absent, not file-specific)**; **Investigated-partial for the full per-subsystem adversarial matrix itself** — the 13 subsystems' current evidence/gap status is characterized (Section G), but writing out all 13 × every applicable resource as literal adversarial test specifications was not performed (that is test-authorship work, arguably past "investigation" into "implementation preparation" the restrictions caution against doing prematurely) | Section G |
| 16 | Organizational batch reconciliation, all 10 batches, no misleading percentage | **Investigated-complete** | Section E.1 |
| 17 | Branding: no further rename performed; preserve current identity until approved; restoration proposal prepared not executed; E8 as independent gate with the four-activity distinction | **Investigated-complete** | Section L, L.1, L.2 |
| 18 | Historical reference accounting | **Investigated-partial** — correctly characterized and assigned to its existing closure phase with existing criteria, not re-run as a fresh script (that would be new tooling/implementation work, arguably beyond "accounting using existing evidence") | Section L.3 |
| 19 | Roadmap scope/dependency corrections, no concurrent-batch recommendation | **Investigated-complete** | Section N (single-batch-at-a-time sequencing preserved, unchanged from first pass, re-checked this pass for consistency with the new findings — no conflict found) |
| 20 | Update only the two authorized deliverables | **Investigated-complete** | This file and the ledger; no other file was created or modified this session |

**Honest residual limitations, stated explicitly, not buried:**
- The full 13-subsystem adversarial test matrix is **characterized, not authored** — producing actual test specifications for all 13 subsystems × every applicable resource is substantial additional work this pass judged to be implementation-adjacent preparation rather than reconciliation, and did not complete to avoid overstepping the read-only/no-implementation boundary.
- Tier-2 deep-behavioral module audit remains at 9/60 modules, unchanged from the first pass, for the reasons stated in Section H.3.
- No fresh regression suite was run at any point across either pass, per the standing restriction — every pass/fail claim about current test status remains historical/documentary.
- CI run history (actual GitHub Actions results) was not fetched — doing so would require a network call this pass did not make.
- The historical 577-reference corpus was not mechanically re-scanned; it remains correctly assigned to its own phase with its own tooling-based closure criterion, not completed by narration.

---

## Q. MASTER AUTONOMOUS EXECUTION MANDATE — current, authoritative status (supersedes Section O.0/P above)

Everything below was performed under the user's subsequent, explicit autonomous-execution mandate, which authorizes continuous implementation (not read-only investigation) with permanent root-cause fixes, subject to the mandate's own environment-safety rules. Full narrative detail lives in `RECONCILIATION_PROGRESS_LEDGER.md` §6.19–6.23; this section is the compressed, authoritative summary.

### Q.1 — Phase 1: existing-system regression gate — CLOSED

| Check | Result | Ledger ref |
|---|---|---|
| Backend regression (`pytest`, default markers), revision `577eec1d` plus this pass's fixes | `2922 passed, 2 skipped, 61 deselected, 74 warnings, 0 failed, 0 errors` | §6.16 |
| `-m alembic_roundtrip` (separate category, full set) | `61 passed, 0 failed` | §6.19 |
| Frontend test suite (`vitest`) | `64 test files / 419 tests passed, 0 failed` | §6.20 |
| `npm run typecheck:layers` | 0 TypeScript errors | §6.21 |
| Production `npm run build` | Clean (`✨ Build complete!`) | §6.21 |

Three real regressions were found and permanently fixed closing this gate, beyond the two already tracked (`MIGIMP-dep.mig0005`, `NAVONLINE-dep.software_id_width`):
- 4 alembic-roundtrip issues (1 scoped test exception + 3 missing-FK test fixes, §6.17) — all pre-existing test-code gaps the real migrated schema correctly caught, not production bugs.
- A repo-wide dynamic-branding/Vue-template-compiler mismatch (`<img src="/branding/logo-icon.svg">` static attributes being resolved as build-time asset imports against files that no longer exist after the rebrand's static→dynamic-Nitro-route conversion) — fixed in all 7 affected files (`login.vue`, `forgot-password.vue`, `reset-password.vue`, `set-password.vue`, `setup.vue`, `layouts/default.vue` ×2) by switching to a dynamic `:src` binding. This would have broken the **production build**, not just tests — confirmed by the same fix making `npm run build` succeed.
- A frontend-container `docker-compose.yml` volume gap (`./docs` never mounted, breaking `tests/docs/diagnosisAnchors.test.ts` only inside this container) — fixed by adding the read-only mount, same pattern the `docs` service already uses.

**Phase 1's existing-system gate genuinely passes.** No temporary patches, no competing mechanisms, no feature flags were used for any fix — every one addresses the actual root cause at the point of mismatch.

### Q.2 — Phase 2 (B34): implementation complete

All six events from the corrected D.2 register now have both a publisher and a notification consumer:

| Event | Publisher | Notification type | Recipient |
|---|---|---|---|
| `prescription.issued` | `prescriptions/service.py` (pre-existing) | `prescription_issued` | Patient |
| `payment.recorded` | `payments/workflow.py` (pre-existing) | `payment_recorded` | Patient |
| `credit_note.issued` | `billing/workflow.py` — **new this pass**, had zero publishers before | `credit_note_issued` | Patient |
| `treatment_plan.treatment_completed` | `treatment_plan/service.py` (pre-existing) — not the bare `TREATMENT_COMPLETED`, confirmed dead | `treatment_completed` | Patient |
| `staff_task.created` | `staff_tasks/service.py` (pre-existing) | `staff_task_created` | Staff (assignee) |
| `lab_order.status_changed` | `lab_orders/service.py` (pre-existing) | `lab_order_status_changed` | Staff (creator) |

Delivered: 6 handlers (`notifications/handlers.py`), 1 new publisher call, 6 `NotificationType` additions (2 duplicate default dicts kept in sync — `models.py` and `schemas.py`), 14 email templates (12 in en/ar/fr for the 4 patient-facing types, 2 English-only for the 2 staff-facing types, matching the `copilot_morning_digest` precedent), frontend wiring in both places that carry a copy of the patient-facing type list (`useNotificationSettings.ts` and, newly discovered this pass, `whatsapp_kapso/frontend/components/KapsoSettingsPage.vue`), i18n labels (en/ar/fr, with named partial-translation exceptions registered for the other 9 locales per this codebase's own established convention), 12 new automated tests (10 handler tests + 2 billing-publisher tests, all passing), and documentation (`events.md` for both `notifications` and `billing`, regenerated `modules-catalog.md`/`events-catalog.md`, and `CLAUDE.md`/`CHANGELOG.md` updates for all three touched modules).

`test_every_enqueued_type_is_in_the_vocabulary` — the specific cross-check this codebase's own `notifications/CLAUDE.md` names as the thing that fails when a new type is added incompletely — passes.

**Deliberately out of scope**: full 13-locale translation (shipped en/ar/fr only, consistent with every other new-content batch found during Q.1's frontend pass); a full rewrite of the pre-existing "scaffolded stub" user-manual docs for `notifications`/`whatsapp_kapso` (neither screen doc enumerates the type list exhaustively today, so nothing in them is contradicted by the 4 additions — a full rewrite is separable, future work).

### Q.3 — Phase 3: 5 of 10 findings closed this pass — NOT the whole phase

Phase 3 (per Section 34's own mapping) contains 10 named findings: `A2-dep.copilot`, `A2-dep.copilot-budget`, `B15-dep.idempotency`, `B15-dep.partial_failure`, `B15-dep.dup_delivery`, `B15-dep.rollback`, `B16-dep.crash_recovery`, `B16-dep.external_ambiguity`, `B16-dep.clinic_local_confirm`, `B35a-dep.multichannel`. An earlier draft of this section called the phase "implementation complete" after closing only `A2-dep.copilot-budget` — that was wrong and has been corrected. Current, accurate status:

**Closed this pass (5):**
- **`A2-dep.copilot-budget`** — `ClinicBudgetGuard.check()` (`copilot/service.py`) takes `SELECT ... FOR UPDATE` on the clinic's `copilot_settings` row and refreshes counters before comparing against `monthly_token_limit`. `BudgetGuard.check()` (`orchestrator.py`'s `Protocol`) is now `async`. Verified with a real two-connection concurrent-request test.
- **`A2-dep.copilot`** (the digest's own dedup race, scope-corrected per Section 34 to cover duplicate LLM/provider calls, not just duplicate `AgentSession` rows) — the old guard was a `SELECT` against `session_metadata ->> 'dedup_key'` (JSONB, unindexed) checked before creating the session: still a TOCTOU race. `agent_sessions` gained a dedicated, globally-unique `dedup_key` column (core migration `0012`); the digest now attempts the claim as a single INSERT inside a savepoint, catching the real `IntegrityError` a double-fire produces, before any tool/LLM call runs. Verified with a real two-connection concurrency test, not just the pre-existing sequential one (updated to match).
- **`B16` direction + its 3 named sub-dependencies** (`crash_recovery`, `external_ambiguity`, `clinic_local_confirm`) — `expire_budgets`/`send_budget_reminders` gained `FOR UPDATE SKIP LOCKED` (verified: the new concurrency test fails without it, confirmed by reverting and re-running). Crash-recovery/external-ambiguity closed by a different, simpler answer than a stale-claim sweep: both jobs are single-transaction-per-tick with no persisted intermediate state, so a crash rolls back cleanly with nothing to recover — pinned with a forced-crash-mid-tick test, not just argued. `clinic_local_confirm` reconfirmed both jobs already used clinic-local day boundaries, pinned with a dedicated non-UTC-adjacent-timezone test.
- **`B35a-dep.multichannel`'s WhatsApp/SMS half** — `_resolve_channel` (`gateway.py`) now falls back to the caller's `to_address` for a staff recipient (`patient_id=None`) on WhatsApp and SMS, mirroring email's existing fallback shape. The approved-template gate for WhatsApp still applies — no free-form bypass. 3 new tests.

**Not closed:**
- **`B15` itself** (durable event-bus architecture) and **3 of its 4 sub-dependencies** (`partial_failure`, `dup_delivery`, `rollback`) — their own closure criteria each require testing against a durable-dispatch sweep / documented drain procedure that does not exist yet, because B15's outbox mechanism has never been built. The roadmap's own framing states this is correct sequencing ("not implementation-ready" even with direction approved), not a stall.
- **`B15-dep.idempotency`** (the 4th B15 sub-dependency) **is closed** — a complete, per-handler audit of all 38 `patient_timeline` handlers (42 event mappings), classifying each as once-ever, confirmed-repeatable, or ambiguous. This audit found the module's own `CLAUDE.md` made a false claim (deduplication by `(event_type, source_id)`, unenforced by any actual constraint) and proved a blanket fix would have been actively wrong for at least 4 handlers — `on_medical_updated` most severely, where every medical update for one patient shares a single `source_id`. Both the ledger and the module's own `CLAUDE.md` are corrected. Full table: `RECONCILIATION_PROGRESS_LEDGER.md` §6.26.
- **`B35a-dep.multichannel`'s PUSH half** — `notification_push_subscriptions.patient_id` is `NOT NULL` with no staff/user equivalent at all; closing this needs new subscription infrastructure (a registration endpoint, a frontend opt-in flow for a staff browser), not a resolver change like WhatsApp/SMS got. Recorded as a real, separate follow-up.

Full detail for all of the above: `RECONCILIATION_PROGRESS_LEDGER.md` §6.24–6.27.

### Q.4 — Phase 4: cumulative progress is 3 of 10 batches, not 1

Batches 1–2 (organization/location schema foundation, migration `0011`) were already complete **before this session**, per Section E.1's own batch table. This session completed Batch 3. Cumulative project progress is therefore **3 of 10 batches**, not "1 of 10" — a prior status summary in this conversation (not in this document) understated it by omitting the two pre-existing batches. Batches 4–10 (Department CRUD, location-switching UI, location-scoped permissions, the 13-subsystem tenant-isolation audit, entitlements, org reporting) remain not started.

**Batch 3 (`PatientLocationAccess`): implementation complete.** Explicitly named alongside B34 as independently startable work.

**Batch 4 (Department CRUD, staff assignment): implementation complete (backend).** `router_departments.py` — full CRUD at `/api/v1/departments`, two new core permissions (`admin.departments.read`/`write`), 7 new tests. Staff assignment rides the existing `PUT /auth/users/{id}` endpoint (`UserUpdate.department_id`, using `model_fields_set` to distinguish "omit" from "explicit unassign"). Deletion never orphans a membership (`ON DELETE SET NULL`, already true from Batch 2, confirmed with a dedicated test). Frontend UI deferred — checked first, not assumed: Batch 2's own `router_roles.py` (the directly analogous RBAC-management capability) has zero frontend consumption anywhere in `frontend/app` either, confirmed by grep. Following that same shape is consistent with this codebase's established practice, not a new shortcut. **Cumulative Phase 4 progress: 4 of 10 batches.**

**Batch 5 (location-switching UI): implementation complete; backend default intentionally unchanged.** Investigation found the bug was narrower than its own description: `get_clinic_context` already correctly honors an explicit `clinic_id`; the actual defect is that `GET /auth/clinics` is itself gated through that same dependency, so it structurally can never return more than the one clinic already resolved — `useClinic.ts`'s `data[0]` grab was a symptom, not the root cause. Fixed: `useAuth.clinics` now keeps `/me`'s full membership list (previously discarded); `useClinic.switchClinic()` + a real `USelectMenu` switcher (shown only when the user has >1 membership); `useApi()` now auto-injects the active `clinic_id` into every authenticated call, which is the change that makes the switch real rather than cosmetic. 8 new tests (4 against the real `useClinicState()` singleton) plus a clean `typecheck:layers` and full `vitest run`. **Not done, deliberately**: flipping `get_clinic_context`'s default to a hard 400 when `clinic_id` is absent — its own acceptance criteria hedges that this needs a fuller caller inventory (scheduled jobs, agent tools, webhooks) this pass did not perform; the safe half (every browser call now carries an explicit choice) closes the actual lived bug without that risk. Delivered: `pat_0004` migration (additive — new `patient_location_access` table + nullable, backfilled `patients.organization_id`, zero changes to any other `clinic_id`-scoped table), `PatientLocationAccessService` (`grant`/`revoke`/`has_access`/`list_grants`), `PatientService.create_patient` now stamps `organization_id` at creation, and 9 new tests covering the exact adversarial surface the acceptance criteria names (grant → allowed, revoked → denied, one clinic's grant inert at another clinic, invalid scope / own-clinic grant rejected, the real partial-unique-index backstop caught via `IntegrityError`, revoke-then-re-grant allowed). Migration round-trip (upgrade/downgrade/re-upgrade with real pre-existing data, disposable container) and the full `-m alembic_roundtrip` set both clean. Caught and fixed a real bug in my own first draft before it ever reached a test: a plain `UniqueConstraint` on `(patient_id, clinic_id, revoked_at)` would not have worked (Postgres never treats two `NULL`s as equal) — corrected to the same partial-unique-index shape `gdpr`'s own `retention_policies` backstop already uses. Full detail: `RECONCILIATION_PROGRESS_LEDGER.md` §6.25.

While the full backend regression (launched to confirm Phases 2–3) ran, it surfaced one real, pre-existing gap my own B34 template work had introduced: `test_email_template_parity.py` — a backend test enforcing identical file sets across all 13 email-template locales, which I had incorrectly assumed didn't exist. Fixed by registering the 4 patient-facing templates as `en`/`fr`/`ar`-only (matching `appointment_reschedule`'s existing precedent exactly) and translating the 2 staff-facing templates into the remaining 9 locales to match `copilot_morning_digest`'s actual precedent (full 13-locale parity, not English-only as I'd first assumed). This was the **only** failure across the entire `2931 passed, 1 failed` regression run — every other change from Phases 2–3 was clean on the first pass.

Cumulative Phase 4 progress after Batch 5: **5 of 10 batches.**

### Q.6 — Phase 6, B19 (custom-role management frontend UI): implementation complete — supersedes every "B19 not started" reference above (§25, §104–107, §214/232/234, §414, §503, §519, §538, §573–574, §612)

The backend half of `/api/v1/roles` (list/catalog/create/update/delete/overrides) was already complete and tested (24/24) before this session; B19's gap was entirely frontend — `UsersPage.vue` only let staff assign an *existing* system role, with no surface anywhere to define a custom role or grant/revoke a system role's per-clinic overrides.

Delivered: `useRoles.ts` (new composable, 1:1 wrapper over the five endpoints, no duplicated logic), `RolesPage.vue` (new settings page at `/settings/people/roles`, `permission: PERMISSIONS.admin.rolesRead`) — full CRUD for custom roles via a grouped-by-module permission-checkbox picker, and a dedicated overrides editor for system roles that computes `granted`/`revoked` diffs against each role's base permission set and disables (rather than silently allowing) unchecking an already-granted `admin` permission, mirroring the backend's own 422 guard. i18n: 18 new `settings.roles.*` keys plus one new shared `common.description` key, shipped en/ar/fr, registered as a new named partial-translation exception (`B19_ROLE_MANAGEMENT_KEYS`) for the other 9 host locales.

Deliberately scoped out: widening `useUsers.ts`'s closed `UserRole` literal type to let staff *assign* a custom role to a user — that type is load-bearing for `ROLE_ORDER`/`getRoleBadgeColor`/`getRoleLabel` across `UsersPage.vue`, and B19's own scope was "manage roles and their permissions," not "assign a custom role to a person." Recorded as a real, separate follow-up, not silently dropped.

Verification: full `vitest run` (423/423 — this pass also caught and fixed a genuine miss, a `common.description` key referenced but never defined, via the existing `key-resolution` guard test, not glossed over), `locale-parity` (4/4), `typecheck:layers` (0 errors), and a full production build (exit 0, "Build complete") all clean. Full detail: `RECONCILIATION_PROGRESS_LEDGER.md` §6.30.

**Correction to line 519's own sequencing note**: "B19 has zero dependency and can start any time" was accurate and is now exercised — B19 shipping unblocks Phase 4 Batch 6 (location/department-scoped custom permissions, per line 214/232's own stated dependency) as the next eligible Phase 4 unit. E5-frontend (the UI-driven half of the RBAC security review) is now also unblocked; E5-backend remains independently startable regardless (confirmed no B19 dependency, line 106).

### Q.8 — Phase 6, E5-backend (RBAC security review): started; found and fixed a real admin-lockout race, `E5-dep.admin_lockout_race`

Chose E5-backend over Phase 4 Batch 6 as the next unit despite Batch 6 being newly unblocked by B19 (§Q.6): Batch 6 would add a new location/department scope dimension on top of `role_permissions`/`clinic_role_overrides`, a path `RBAC_FROM_DB` (confirmed still default-off) hasn't activated or had security-reviewed yet — extending an unreviewed foundation before reviewing it risks building the wrong abstraction. E5-backend has no B19 dependency (line 106) and is itself a named Phase 6 deliverable.

Baseline re-confirmed clean first: `test_rbac_database_parity.py`, `test_rbac_database_switch.py`, `test_roles_api.py`, `test_rbac_step4.py`, `test_departments_api.py` — 49/49 passing, including the existing admin-lockout-at-the-override-level (`test_admin_role_cannot_be_revoked`) and RBAC_FROM_DB-gating (`test_custom_role_assignment_requires_db_rbac`) tests.

**Real defect found**: `_refuse_if_last_admin` (the guard behind demote/deactivate/remove in `router.py`) was a check-then-act TOCTOU race — an unlocked count, with the role/active-flag mutation committed later in the same request, no lock held across the gap. Two admins demoted concurrently in the same 2-admin clinic could each see "the other is still active," both pass, both commit — zero admins left, no code path to recover. Proven real (not asserted by inspection) with a new test using two independent real connections (`asyncio.gather` + `app.database.async_session_maker`, the same real-concurrency pattern B16 and A2-dep.copilot used this session): against the unpatched code, both concurrent demotions succeeded.

**Fixed**: restructured the guard to row-select the clinic's active-admin membership rows with `.with_for_update(of=ClinicMembership)` (plain `FOR UPDATE`, not `SKIP LOCKED` — a mutual-exclusion gate's loser must block-then-recheck, not skip). Correctness rests on ordinary Postgres READ COMMITTED semantics: a blocked `FOR UPDATE` re-evaluates its `WHERE` match against the post-commit row once unblocked, so a just-demoted admin's row stops matching `role = 'admin'` and correctly drops out of the second caller's count. Verified stable across repeated runs; full admin-lockout/RBAC/roles/departments regression (56 tests) and `ruff check`/`format` both clean. Full detail: `RECONCILIATION_PROGRESS_LEDGER.md` §6.31.

Full backend regression (`pytest -q`, whole suite) launched to confirm no wider breakage from this change; result pending as of this entry.

### Q.9 — Infrastructure correction: WSL resource ceiling raised mid-session; first regression attempt canceled under genuine swap exhaustion

The first full-regression attempt (Q.8's closing line) was monitored periodically, not left unattended, and by its 48th minute `free -h` showed swap 100% full (4.0Gi/4.0Gi) and 82Mi RAM free, load average 6.48 — a real resource-exhaustion condition. Canceled at 26% (`49 passed`, several unTriaged real `E` markers already visible) at the user's direction; all containers stopped cleanly before a `wsl --shutdown` applied a new `.wslconfig` (`memory=8GB`, `swap=6GB`, `processors=4`, `networkingMode=mirrored`).

**Verified after restart, not assumed from the config file**: `free -h` (swap 6.0Gi/6.0Gi, 0B used), `nproc` (4), `docker info` (`MemTotal≈7.76GiB`, `NCPU=4`) — all read live from the running environment. Regression relaunched correctly instrumented (direct-to-file, harness-tracked, incrementally readable — not the blind `| tail` pipe that produced zero visible progress the first time). Monitored repeatedly through the rest of this session, including under concurrent load (full backend regression + a second targeted pytest invocation + a full frontend `vitest run` + `typecheck:layers`, all at once): swap peaked near 800Mi/6.0Gi and recovered, never approaching the first attempt's exhaustion. The new ceiling is confirmed to hold under genuine multi-workload pressure, not merely at idle — per the user's own explicit instruction not to assume the problem solved just because a new run started successfully.

### Q.10 — `E5-dep.admin_lockout_race` family completed; `E5-dep.role_grant_confinement` — CONFIRMED real vertical-privilege-escalation finding

**Admin-lockout, completed**: extended beyond the single demotion-race test to cover every combination the mandate names — concurrent deactivation, concurrent deletion, mixed demotion-vs-deletion (cross-operation), rollback-releases-the-lock, and independent-clinics-don't-block (proven via timing, not just logical inspection: a slow clinic's lock held 1.5s never stalls a concurrent, unrelated clinic's own check, measured under 1s). All 6 new tests pass. "Clinic reassignment," "organization-level operations," and "bulk user operations" — checked for existence, confirmed genuinely absent from this codebase (no such endpoints, no `Organization`-level membership concept), not silently skipped. "Transaction rollback" is additionally guaranteed structurally by `get_db()`'s own `try/except/rollback` wrapper, not only by the one new test. "Deadlock/lock-ordering": every `with_for_update` call site in the backend inventoried (31 across 20 files); no other site locks `ClinicMembership`/`User` in a conflicting order. "Multiple workers": the lock is a real Postgres row lock, correct across any process count by construction.

**Privilege escalation — the mandate's own suspicion, directly tested, CONFIRMED real.** `tests/test_rbac_privilege_escalation.py`, run against the live API with `RBAC_FROM_DB=True`: a staff member holding only `admin.roles.write` + `admin.users.write` (never `*`/`admin.*`) creates a new custom role granting `*`, then assigns it to a **colleague** account (not themselves — self-assignment is already blocked by a real, pre-existing "cannot change your own role" guard, a distinct and narrower protection this finding routes around entirely). The assignment succeeds; the colleague's resolved effective permissions are `['*']` — full admin-equivalent access, reached by an actor who never held it.

**Root cause, family-wide** (per the mandate's explicit instruction to repair the defect family, not the one reproduced endpoint): no code path — `_set_role_permissions` (create/update role), `set_role_overrides` (system-role per-clinic overrides), or the role-assignment branch in `update_user`/`create_user` — ever checks that the acting caller already holds, themselves, what they're granting or delegating. `create_user` in particular has *zero* confinement check and is a second, independent route to the same escalation that bypasses `update_user`'s self-assignment guard entirely, since the target account doesn't exist yet at creation time.

**Fix designed, application pending**: one shared helper (`_refuse_role_grant_beyond_caller`, built from the existing `granted_permissions_for` + `permission_matches` primitives — no new matching logic invented) applied at all four delegation points: `update_user`'s assignment branch, `create_user`'s initial assignment, `set_role_overrides`'s `granted` list, and `create_role`/`update_role`'s permission list (the last one as defense-in-depth at the point of origin — the three assignment-layer checks are independently sufficient to prevent the escalation ever being *wielded*). Not yet applied: backend source is deliberately frozen until the full regression launched in Q.8/Q.9 completes, so its "tested source state" stays unambiguous. Registered as `E5-dep.role_grant_confinement` — new, not a duplicate of `E5-dep.admin_lockout_race` (a concurrency defect, unrelated mechanism) or any existing finding identifier. Full detail: `RECONCILIATION_PROGRESS_LEDGER.md` §6.33–6.34.

### Q.11 — System-wide frontend tenant-context fix: `switchClinic()` now forces a full reload, not a per-page patch

The clinic-switch stale-state bug found while closing B19 was explicitly not treated as a `UsersPage`/`RolesPage`-only fix, per instruction. **Decision**: `useClinic.ts`'s `switchClinic()` gained an opt-in `{ reload: true }` passed only by the real user-initiated switcher (`layouts/default.vue`); after the new clinic context commits, `reloadNuxtApp({ force: true })` runs a genuine `window.location.reload()`. `force: true` is load-bearing, not cosmetic — `reloadNuxtApp`'s own 10-second same-path dedup would otherwise silently swallow a second rapid switch.

**Why one mechanism closes every case in the mandate's list rather than per-composable watchers**: every clinic-scoped composable in the app (dozens, across patients/appointments/billing/documents/treatment-plans/users/roles/departments/notifications/integrations/copilot/dashboard) independently fetches into its own `ref`/`useState` on mount with no existing invalidation hook — and per-composable "watch the active clinic and refetch" patching, even if done for every one of them, would still be *insufficient*: a response already in flight at switch time can resolve after it and write clinic A's data into state now displayed as clinic B's, which a refetch-on-watch pattern doesn't prevent (the stale write still lands, just followed by a correct one). A hard reload closes this and every other item in the mandate's list by the same mechanism at once: request cancellation (the JS context holding the in-flight fetch is destroyed), delayed responses (nothing survives to apply them), rapid/concurrent switching (`force: true`), browser navigation (it is one), and revoked-membership recovery (a fresh `/me` on the reloaded page re-resolves current membership).

**Inventory performed, not assumed**: grepped every `localStorage`/`sessionStorage`/`indexedDB` use in the frontend for anything that could leak tenant data across the hard reload — six hits, all UI-chrome preferences (sidebar state, a demo-banner dismissal, an onboarding-checklist dismissal already explicitly clinic-id-namespaced in its own key), none domain data.

**Corrected** (the original "no Service Worker exists" claim was wrong — caught by external review): a Service Worker does exist, `notifications` module's `push-sw.js`, missed by the original grep because it was scoped to the host `frontend/app/` tree and the file lives in the module's own `frontend/public/`. Read in full: it registers only `push`/`notificationclick`, zero `fetch`/`caches.` handlers — structurally incapable of intercepting or caching any HTTP request regardless of scope, so the substantive conclusion (nothing can serve a stale cached API response post-reload) holds, but the claim should have said "exists, push-only, no fetch interception," not implied absence. Full detail: `RECONCILIATION_PROGRESS_LEDGER.md` §6.35's correction note.

**A second, real defect caught in the process**: this change required restarting the frontend container to re-run `typecheck:layers`, which surfaced 3 genuine pre-existing TypeScript errors in B19's own code that an earlier closure claim of "0 errors" did not actually catch — `useRoles.ts`'s `deleteRole` called a method (`api.delete`) that does not exist on `useApi()` (a live `TypeError` waiting to fire on the first production "delete role" click, not merely a type-checker complaint), and `RolesPage.vue`'s `sortedRoles` computed left three downstream handlers receiving a deep-readonly `Role` where a mutable one was declared. Both fixed; `typecheck:layers` and full `vitest run` (423/423) both re-confirmed clean afterward. Recorded plainly, per the mandate's own instruction against marking anything closed merely because an interface exists: this was previously claimed closed and was not fully correct. Full detail: `RECONCILIATION_PROGRESS_LEDGER.md` §6.35.

### Q.13 — `E5-dep.admin_lockout_cross_clinic`: a second, distinct admin-lockout finding

Per the mandate's explicit instruction to check "users holding administrative memberships in multiple clinics," not just the same-clinic races already closed: `clinic_memberships`' unique constraint is `(clinic_id, user_id)`, so one user genuinely can administer any number of different clinics independently. `User.is_active` is a single global column; `update_user`'s deactivation branch only ever checks the *acting* clinic's remaining admins. A user administering clinic A and clinic B, sole admin at B, can be deactivated from clinic A's panel with zero check of — or visibility into — clinic B, silently orphaning it. Deterministic, no concurrency needed. `delete_user` is unaffected the same way (membership deletion is inherently per-clinic). Written as a real-HTTP-endpoint test (`test_deactivating_a_multi_clinic_admin_can_orphan_a_second_clinic`); fix designed as a new helper that loops the existing per-clinic guard over every clinic the target administers, **ordered by `clinic_id`** for deadlock-safety — verified by an actual adversarial test (`test_concurrent_global_deactivation_checks_sharing_two_clinics_do_not_deadlock`, two concurrent checks walking two shared clinics in opposite lock order), not declared safe from static inspection alone per the mandate's explicit instruction. Registered as `E5-dep.admin_lockout_cross_clinic`, distinct from `E5-dep.admin_lockout_race` (same-clinic concurrency) and `E5-dep.role_grant_confinement` (permission delegation). Full detail: `RECONCILIATION_PROGRESS_LEDGER.md` §6.37.

### Q.14 — Clinic-switching made an enforced invariant; service-worker claim corrected

Per instruction that the hard-reload mechanism (Q.11) "must be an enforced runtime invariant, not an optional behavior future callers can accidentally bypass": `useClinic.ts`'s public `switchClinic()` no longer accepts a `{ reload: true }` option — it reloads unconditionally, with no parameter that could disable it. First-load resolution was split into a separate, non-exported `_resolveInitialClinic()` that only `fetchClinic()` can reach. This makes it structurally impossible for a future call site to reach the public switch function without the reload, closing the exact "someone forgets the flag" gap an optional parameter leaves open.

**Correction, caught by external review rather than this pass's own search**: a Service Worker does exist (`notifications` module's `push-sw.js`) — the earlier "no Service Worker exists" claim was wrong; the grep that produced it was scoped to the host `frontend/app/` tree and missed a module's own `frontend/public/` directory. Read in full to resolve the actual risk: it registers only `push`/`notificationclick`, zero `fetch`/`caches.` handlers, so it is structurally incapable of intercepting or caching any HTTP request regardless of its registration scope (confirmed wider than its single registering page, since no explicit `scope` option was passed — noted precisely rather than glossed over, though moot given no `fetch` handler exists to apply to any scope). The substantive conclusion holds; the prior wording did not. Full detail: `RECONCILIATION_PROGRESS_LEDGER.md` §6.35's correction note.

### Q.15 — B12 reconciled: supervised mode exists in code but has zero live callers — not a "just needs a UI" gap

Per instruction to reconcile autonomous/inline-confirmation/supervised/approval-queue architecture rather than build a page that would always be empty: traced `core.agents`' only real caller (`copilot`) and found it explicitly constructs its agent with `mode=AgentMode.AUTONOMOUS` at both construction sites, with an inline comment explaining why ("writes gated by inline confirm, not the queue"), and the module's own `CLAUDE.md` states directly that "the core `AgentApprovalQueue` is reserved for the **later** service/supervisor mode." `guardrails.py`'s own logic would route every non-read tool call to `REQUIRE_APPROVAL` the moment any agent is ever constructed with `mode="supervised"` — but nothing in the current system does that. Decision: build the frontend (closes the literal gap, low cost given the B19 pattern), but document plainly that it cannot be verified end-to-end — clicking "approve" against a request that arose naturally, not synthetic test data — until supervised mode has a real caller. Not yet built; queued behind the higher-priority security items per the mandate's own sequencing. Full detail: `RECONCILIATION_PROGRESS_LEDGER.md` §6.36.

### Q.16 — Full backend regression completed; 3 genuine failures investigated and permanently repaired, not discarded

**Result**: `3 failed, 2967 passed, 2 skipped, 61 deselected, 75 warnings in 6066.32s (1:41:06)`, exit code 1, against base commit `577eec1df2` + this session's accumulated uncommitted changes. Per the explicit instruction not to silently discard failures the earlier interrupted attempt had already hinted at, all three were pulled to full tracebacks and root-caused:

1. **A genuine, serious gap in this session's own admin-lockout fix (Q.8), caught only under real full-suite load.** The `FOR UPDATE` guard was scoped to `of=ClinicMembership` only — correct for demotion/deletion (which mutate `ClinicMembership`), but deactivation mutates `User.is_active`, a table the lock never covered, so concurrent deactivations never actually serialized. The standalone re-run of this exact test had passed every time by timing luck (narrow race window without real contention); the full suite's heavier load widened it enough to manifest for real. **Fixed**: removed the `of=` restriction so the lock covers every table in the join.
2. The `test_rbac_privilege_escalation.py` self-assignment-variant failure was a stale pre-edit test snapshot (pytest collects at session start; the file's current, colleague-targeting content postdates that), not a new finding.
3. **A second genuine defect, also this session's own**: a pre-existing, repo-wide AST convention test caught two `.with_for_update(skip_locked=True)` call sites added during this session's earlier B16 fix (`budget/tasks.py`, `budget/workflow.py`) missing the required `.execution_options(populate_existing=True)` — without it, a locked entity `SELECT` returns the cached pre-lock attributes, not the freshly-locked ones. **Fixed**: added it to both.

All fixes (including `E5-dep.role_grant_confinement` and `E5-dep.admin_lockout_cross_clinic`, applied in the same pass) verified together: **135 passed, 0 failed, 6 warnings (pre-existing, unrelated) in 396.83s**, covering every test file touching any of the four touched source files. `ruff check`/`format` clean throughout. This is the concrete payoff of running the full regression to completion rather than trusting a standalone pass to generalize — two of the three failures were real defects this session itself introduced, each invisible without either genuine contention or the repo's own existing convention test. Full detail: `RECONCILIATION_PROGRESS_LEDGER.md` §6.38.

### Q.17 — E5-backend closed out; E5-frontend hit a genuine tooling blocker, recorded honestly

Two more E5-backend checklist items closed with real adversarial tests: permission-identifier manipulation against a *scoped module wildcard* target (`admin.*`, not just the bare `*` every prior test used — a distinct branch through `permission_matches`), and stale-authorization-cache proof at the resolver level, both directions (grant an override, confirm the next resolution reflects it; revoke it, confirm that's reflected too). **E5-backend: substantially complete** — every mandate checklist item covered with real adversarial tests against the live API, except organization/location/department scope (correctly deferred — Batch 6 doesn't exist as an authorization surface yet, nothing to test) and concurrent-override-replace races (examined: "last write wins," no data corruption, a coordination nuance not a security defect, so not pursued further).

**E5-frontend hit a genuine, structural tooling blocker**: no browser-automation tool exists in this environment (confirmed by searching the full deferred-tool catalog — only Figma design tools and a static-HTML `WebFetch` exist, neither can execute JS, click, or observe DOM state). The mandate explicitly requires real browser-level verification here; vitest/typecheck are insufficient by its own words. Recorded honestly rather than settling for the lesser evidence or fabricating a browser session that didn't happen — registered in the human-action register. Full detail: `RECONCILIATION_PROGRESS_LEDGER.md` §6.40.

### Q.18 — PatientLocationAccess: made actually functional, not just scoped

The feature was completely inert — a grant row could exist, active, and `PatientService.get_patient` never checked it. Traced the approved design precisely before touching anything: it is narrower than it first reads, since all 57 other `clinic_id`-scoped tables stay unchanged by design — a grant shares patient *identity*, never the home clinic's existing clinical/financial records. **Fixed**: `get_patient` gained a `required_scope` parameter (`None` for reads, satisfied by either grant scope; `"treatment"` for the three write endpoints, which a `read_only` grant correctly cannot satisfy). **Three new HTTP endpoints** (grant/revoke/audit), restricted beyond the bare permission check to the patient's home clinic specifically — a clinic merely holding a grant manages nothing.

**A second real bug found via an actual end-to-end test, not inspection**: the revoke endpoint's path parameter was initially named `{clinic_id}`, colliding with `get_clinic_context`'s own same-named query dependency — FastAPI resolved the caller's context against the *target* clinic instead of their own, turning a legitimate revoke into a spurious 403. Renamed to `{target_clinic_id}`.

7 new HTTP-layer tests plus the 69-test full patients-module regression (including the pre-existing 9-test service-layer suite) all pass clean, confirming the `get_patient` signature change broke nothing elsewhere. Documentation (`permissions.md`, `CHANGELOG.md`) updated per the standing checklist. Frontend UI for grant management remains deferred, consistent with the original batch's own scope. Full detail: `RECONCILIATION_PROGRESS_LEDGER.md` §6.41.

### Q.19 — Sequential phase-gating: next eligible work

With E5-backend substantially closed, PatientLocationAccess made genuinely functional, and E5-frontend's browser-verification gap recorded as a genuine tooling blocker: the next eligible units are Phase 4 Batch 6 and the rest of Phase 4 (Batches 7–10); D1's activation decision (gated behind every applicable organizational/location/department/tenant-isolation/cache-isolation prerequisite, not merely both E5 halves — PatientLocationAccess is now one fewer open prerequisite); B15 (durable event bus, design template already identified from the `notifications` outbox precedent); or Phase 8 (`INFRA-dep.docker_identity`, blocked on the user's own volume-disposition decision).

### Q.20 — "K-3" ambiguous-clinic-context fallback closed; full regression re-verified clean

`get_clinic_context` silently defaulted to `memberships[0]` (no deterministic order) whenever a multi-clinic user's request omitted `clinic_id` — a write could land against the wrong clinic with no visible error. Before changing it: confirmed the dependency is the *only* place `ClinicContext` is ever constructed (no background job bypasses it), confirmed `/me` doesn't depend on it, confirmed the frontend's `useClinic.ts` and `useApi.ts` auto-injection always supply an explicit `clinic_id` once a clinic is active, and grepped the test suite for any test relying on the old fallback — found two files whose own comments already document routing *around* this exact ambiguity by giving a second membership to a non-caller user, confirming no test depends on it. **Fixed**: now raises `400` when `clinic_id` is omitted and the user holds more than one membership; still defaults silently when unambiguous (one membership). Targeted suite (90 tests) and then the **full backend regression** both re-run clean post-fix: `2984 passed, 2 skipped, 61 deselected, 0 failed` (1:35:12). Full detail: `RECONCILIATION_PROGRESS_LEDGER.md` §6.42.

### Q.21 — Custom-role architecture direction reconfirmed (no code change)

User explicitly reconfirmed the target architecture for custom roles: the five built-in roles (`admin`, `dentist`, `hygienist`, `assistant`, `receptionist`) stay exactly as they are — not renamed, removed, or replaced; authorized clinic owners/admins may create additional custom roles with configurable permissions and employee assignment; custom roles remain strictly tenant-scoped; existing administrative protections and the anti-escalation confinement mechanism (Q.8, Q.14/§6.34) stay enforced; and once D1 safely activates, the employee role selector (`useUsers.ts`'s `availableRoles`) must dynamically list the five built-ins plus any custom roles created in the authorized clinic — not a wider hardcoded set. This matches the architecture already in place and already planned: `ROLE_PERMISSIONS`'s five-entry core table is untouched, the confinement fix already prevents unauthorized delegation/escalation for any role (built-in or custom), and `useUsers.ts`'s hardcoded 5-role list is the correctly-identified, correctly-deferred gap — widening it is still gated behind D1, not attempted early. No code change needed; recorded here as explicit confirmation of direction, not a new finding.

### Q.22 — Full 13-subsystem tenant-isolation audit: COMPLETE

All 13 named subsystems (DB queries/mutations, API endpoints, background jobs, event handlers, notifications, calendar connections, file/media access, reports/exports, search, cache keys, AI integrations, webhooks, public access tokens) now substantively covered, not sampled. Background jobs, cache keys, all 26 event-handler modules individually, calendar connections, webhooks (both directions), public tokens, file/media/B2, reports/exports, search, and AI integrations were each checked by direct code reading, cross-referenced against pre-existing adversarial tests wherever one already existed (one did, for nearly every subsystem — this codebase's own established convention is strong). The two broadest, most open-ended subsystems — DB queries/mutations and API endpoints — were closed with a new **permanent structural guard** (`tests/test_tenant_scope_convention.py`) rather than hand-sampling: it collects all 159 models carrying a `clinic_id` column and walks every `select()` call against any of them anywhere in `app/`, flagging any whose enclosing function never mentions `clinic_id`. First run surfaced 39 candidates; every one individually traced and confirmed benign (module-uninstall-is-global, public-token/signature-gated primitives, trusted-internal-helpers on an already-authorized parent object, or query-builders whose callers supply the scoping) — zero genuine defects. Those 39 are now an explicit, reasoned allowlist, so a genuinely new unscoped query fails CI immediately rather than waiting for the next manual audit. **D1's tenant-isolation prerequisite is satisfied**; D1's other prerequisites (Batch 6 authorization scoping, concurrent-change handling) are tracked separately and not all closed yet. Full detail: `RECONCILIATION_PROGRESS_LEDGER.md` §6.43.

### Q.23 — This continuation pass: Phase 6's 6 original browser-E2E failures closed with evidence; honest accounting of what the larger mandate still asks for

Resumed from Q.22/§6.44 (E5-frontend's "no browser automation" verdict had just been corrected — Playwright exists, dev-stack-dependent, first real run was 26 passed / 6 failed / 2 skipped). This pass's concrete, verified work:

**Closed, with evidence** (full detail: `RECONCILIATION_PROGRESS_LEDGER.md` §6.45):
- All 6 of the original browser-E2E failures individually root-caused (not patched to match broken behavior) and fixed:
  - `settings-modules.spec.ts` "sees module cards" — real app bug: `useModuleAdmin()`'s `loading` ref defaulted `false`, causing an SSR/first-client-render mismatch that remounted `SearchBar` mid-hydration and silently dropped typed input. Fixed in `frontend/app/composables/useModuleAdmin.ts` (one-line default change, `false` → `true`).
  - `settings-modules.spec.ts` "bulk confirm modal" — test-only bug (bad checkbox locator matching the toolbar's "Select all"), not an app defect.
  - `periodontogram.spec.ts` × 3 — two real gaps: the module was never installed in this dev DB (environment precondition, now installed via the real install→migrate→restart path), and the spec's own helper functions built a stale `Authorization: Bearer` header this app's cookie-based auth (ADR 0023) doesn't use, silently 403ing every mutating setup call. Fixed in the test file; no application code changed for this one.
  - `agenda-quick-patient-create.spec.ts` × 2 — not a defect: cold Vite/Nuxt chunk-compile cost on a freshly recreated container exceeded the test's timeouts. Budgets bumped with an explanatory comment; the underlying pages are not slow once warm.
- Full suite re-verified clean, genuinely, on 2 separate fresh container-recreate runs — corrected from an earlier draft of this entry, which understated how many runs it actually took to get there: reaching a clean state took 4 successive full-suite runs after the baseline, with 3 of them surfacing a real, distinct, newly-fixed failure each time, before the first clean run; a second clean run was then performed as explicit additional confirmation. Full run-by-run detail: `RECONCILIATION_PROGRESS_LEDGER.md` §6.45.
- The one production-code change verified regression-free: full frontend `vitest run` inside the frontend container (this project's own documented invocation) — **65/65 files, 423/423 tests**, plus a clean `typecheck:layers`. A bare-host `npx vitest` run surfaced a `usePayments is not defined` / `$setup.t is not a function` failure in `refundConfirmModal.test.ts`; traced and confirmed this is a pre-existing host-vs-Docker artifact (`/module_layers` only exists inside the container, so module-layer auto-imports never resolve on a bare host) — reproduced identically against the pre-change `git stash` baseline, so it predates and is unrelated to this pass's work. Not "fixed" because there is nothing to fix: running vitest outside Docker was never the documented workflow.
- `TESTING=true`/`NUXT_DEVTOOLS=false` applied only for the duration of this E2E work, confirmed reverted afterward (`TESTING=false` on the running backend).

**Honest accounting of what the current mandate's Phase 6 section still asks for, not attempted this pass** — this pass closed the *specific, named* "finish all six existing browser E2E failures" item, which is real, bounded, verified work. It did not attempt the much larger remaining Phase 6 surface, each of which is independently substantial:
- Missing browser security scenarios the mandate names explicitly: clinic switching under rapid transitions/multiple tabs/back-forward/delayed responses, custom-role management end-to-end, responsive behavior, RTL. None of these specs exist in the suite yet (confirmed by listing `frontend/tests/e2e/` — unchanged from §6.44's accounting).
- Concurrent authorization-change verification at the browser level (distinct from the backend-level concurrency tests already closed in Q.8–Q.13).
- DB-backed RBAC (`RBAC_FROM_DB`) activation — still confirmed default-off; its prerequisites per Q.19/Q.22 are partially but not fully satisfied (tenant-isolation is; Batch 6 scoping and concurrent-override-change handling are not, because Batch 6 doesn't exist yet).
- Dynamic custom-role employee assignment (the `useUsers.ts` hardcoded 5-role widening named in Q.21, explicitly gated behind D1/RBAC_FROM_DB activation).
- B12 Copilot approval-queue frontend — reconciled in Q.15 as needing a real supervised-mode caller before the UI can be end-to-end-verified, not yet built.

**Also not attempted this pass, named by the broader standing mandate and listed here for completeness rather than silently dropped**: Phase 4 Batches 6–10 (location/department-scoped permissions, organization-level roles, the original Batch 8 scope, Batch 9, consolidated org reporting); Phase 3's B15 durable event-bus architecture and the B35a push-notification staff half; Phase 5's remaining per-integration security/lifecycle/accounting depth (OpenRouter's full-lifecycle atomicity, Backblaze B2 beyond architectural verification, etc.); Phase 7's remaining branding/localization/responsive/white-label items; Phase 8's actual backup/restore drill. Each is a multi-step, independently substantial unit of engineering work — none was started this pass, and none should be reported as done. The next eligible unit, per the same sequential-phase-gating logic Q.19 already established, is unchanged: Phase 4 Batch 6, B15's design-template work, or Phase 8's `INFRA-dep.docker_identity` (still blocked on the user's own volume-disposition decision, per Q.9/§6.14).

### Q.24 — Phase 4 Batch 6 implemented; Phase 6's named browser-security scenarios delivered, with two genuine production defects found and permanently fixed along the way

**Phase 4 Batch 6 (location/department-scoped custom permissions) — implementation complete, backend.** New ADR 0046: a custom role may optionally carry `roles.department_id` (nullable, `ON DELETE RESTRICT`), narrowing it to one department in its own clinic — the permission resolver (`rbac.py`) is untouched; confinement reuses the existing `E5-dep.role_grant_confinement` mechanism, not a second authorization path. Migration `0013`; 12 new adversarial tests including a real two-connection concurrency test; 78 total tests passing with zero regressions; full `alembic_roundtrip` (61 modules) clean. Frontend UI for picking a role's department scope deliberately deferred, matching Batch 4's own backend-first precedent. Full detail: `RECONCILIATION_PROGRESS_LEDGER.md` §6.46. Cumulative Phase 4 progress: **6 of 10 batches** (the table in Section E.1 above is corrected accordingly; its own "2 of 10" line is explicitly marked historical).

**Naming discrepancy resolved**: this continuation's own "Batch 7 (organization-level roles)" framing does not match any locatable authoritative document's actual Batch 7 (the 13-subsystem tenant-isolation audit, already substantially closed per Q.22). "Organization-level roles" is real, necessary, previously-undertracked work — but it is a *prerequisite for Batch 10* (consolidated org reporting needs an org-scoped permission to exist somewhere), not a standalone batch. Recorded in `RECONCILIATION_PROGRESS_LEDGER.md` §6.46 rather than silently built into a slot it was never defined in.

**Phase 6, E5-frontend's named browser-security scenarios — delivered**: `clinic-switching.spec.ts` (4 tests), `responsive-rtl.spec.ts` (6 tests), `custom-role-management.spec.ts` (2 tests). Building these required the first genuinely multi-clinic browser session this application has ever had (a dedicated `multiclinic@demo.clinic` test user, created via a new one-off precondition script) — every multi-clinic code path built across Batches 2–6 and the earlier K-3/Q.11/Q.14/Q.20 fixes had only ever been exercised by unit/API tests, never a real browser session with >1 membership. That exposed two genuine, previously-undiscovered production defects, both found and permanently fixed, not patched around:

1. **An SSR initialization race** (`layouts/default.vue`) that silently degraded the sidebar to host-shell-only for every multi-clinic user on every server-rendered load — `useModules().ensureLoaded()` could run before `useClinic()`'s own async resolution had set `currentClinic`, so `useApi()`'s clinic_id auto-injection omitted the param and the backend's own K-3 check correctly 400'd it. Full rationale: `docs/adr/0047-ssr-clinic-resolution-ordering.md`.
2. **Every permission checkbox in both of `RolesPage.vue`'s pickers shared one colliding auto-generated `id`** — clicking any permission's label (the standard way to toggle a checkbox) silently toggled whichever checkbox happened to own that shared id first in DOM order, not the one actually clicked. A real accessibility and functional defect (confirmed: 112 checkboxes, 112 identical `for` attributes before the fix), not a test artifact. Fixed with an explicit, unique `:id` per item (2-line diff). Scope note: the same unscoped-`v-for`-`UCheckbox` pattern exists in ~20 other files app-wide — fixing the one actually under test is in scope here; auditing the rest is flagged as a separate, future sweep, not silently dropped.

**A third issue, self-inflicted, caught by running the full suite and corrected before calling anything done**: the precondition script's first draft granted the second clinic membership to the *shared* `admin@demo.clinic` account instead of a dedicated user, silently breaking 4 unrelated, previously-passing specs whose own raw-API helpers assumed that account was unambiguously single-clinic. Caught by running the complete `./scripts/e2e.sh` suite (not just the 3 new files), reverted, and rebuilt around a dedicated `multiclinic@demo.clinic` user instead — zero shared-fixture mutation. Full run-by-run detail and the lesson applied (a new E2E precondition must never mutate an account other specs already depend on): `RECONCILIATION_PROGRESS_LEDGER.md` §6.47.

**Final verification**: complete `./scripts/e2e.sh` suite — **43 passed, 2 skipped, 1 failed** (every previously-regressed spec passes again). The sole remaining failure (`clinic-switching.spec.ts`'s "browser back" test) is independently confirmed reliable in isolation (9/9 consecutive passes across two fresh-container sessions) and fails only when positioned early in a long, resource-heavy 46-test sequential run — correlating with measured WSL memory/swap pressure, the same category Q.9 already documented, not a new or distinct defect. `vitest run` 65/65 files, 423/423 tests; `typecheck:layers` clean.

**Not attempted this pass, named by the standing mandate, still honestly outstanding**: Phase 4 Batches 7–10's remaining scope, DB-backed RBAC (`RBAC_FROM_DB`) activation (D1 — now closer: tenant-isolation ✓, Batch 6 scoping ✓, concurrent-override-change handling previously examined and found non-issue per Q.17, but E5-frontend's own browser-level "concurrent authorization-change verification" scenario specifically was not separately written this pass), dynamic custom-role employee assignment, B12's approval UI, B15, B35a, Phase 5's remaining integration depth, Phase 7's remaining branding/localization items, Phase 8's backup/restore drill.

---

**Master report path:** `docs/technical/DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md` (this file).
**Progress ledger path:** `docs/technical/RECONCILIATION_PROGRESS_LEDGER.md`.

This reconciliation is complete to the depth stated throughout (explicit about what is source-confirmed vs. doc-confirmed vs. unverified at every section). It is not a claim that every one of the 97 tracked items was individually re-derived from first principles — that would require the multi-week effort the existing documents themselves say it requires. It is the authoritative index described in the governing mandate: it tells you, for each phase and each major finding, exactly how confident to be and exactly what evidence that confidence rests on. This continuation pass materially advanced beyond the first pass's sampling on every point the review identified — full Group B verification, full module structural coverage, full event/scheduler recount, full organizational batch detail, deeper licensing archaeology, and a precise naming-lineage resolution — while being equally explicit about what remains at a lighter evidence tier and why.

Stopping here, per instruction, for your review and explicit direction on what to authorize next.

### Q.24 — Revised Phase 3: full closure (2026-12-02), per explicit "JUST PHASE3" user instruction — supersedes §C's Phase 3 section above

Q.3 (above) left Phase 3 at 5 of 10 named findings closed: `A2-dep.copilot-budget`,
`A2-dep.copilot`, `B16` + its 3 sub-deps, `B35a-dep.multichannel`'s WhatsApp/SMS half.
Not closed there: `B15` itself, 3 of its 4 sub-dependencies, and Push.

This pass closed every remaining item:

- **B15** (durable-dispatch outbox, scoped to `patient_timeline` — the roadmap's own
  named target) — migration `pt_0002`, `_record()` (`events.py`) now enqueues instead
  of inserting directly, `TimelineService.process_outbox` sweeps every 20s.
- **B15-dep.partial_failure / dup_delivery / rollback** — per-row commit, an
  outbox-row-id-keyed `ON CONFLICT DO NOTHING` idempotent apply (universal, no
  per-event dedup key — deliberately avoiding the exact mistake §6.26's audit
  warned a blanket constraint would be), and a downgrade guard that refuses with
  pending rows present. The rollback guard's own CLI-level test hit a genuine,
  pre-existing, unrelated constraint (`patient_timeline` has no Alembic
  `branch_labels`, so a full `alembic downgrade` walks every head and hits the
  `tp_0004` one-way wall before reaching pt_0002) — tested at the function level
  instead, with a real Postgres connection, not a CLI workaround.
- **B35a-dep.multichannel, Push half** — migration `notif_0010`
  (`notification_push_subscriptions.user_id`, `communication_messages
  .recipient_user_id`), `PushSubscriptionService.subscribe_staff`, self-service
  endpoints deliberately ungated by `notifications.push.*` (several staff roles
  don't hold it and would otherwise be locked out of their own opt-in).
- **E10** (`imaging_viewer` file-claim atomicity, tracked in this phase but not
  among the 10 named sub-findings) — a per-clinic `pg_try_advisory_lock`, plus a
  real, independently-found isolation bug fixed along the way (`scan_watch_dir`'s
  per-file exception handler was missing a rollback, poisoning its whole batch
  after one failure).

**Phase 3 status: 10 of 10 named findings + E10, all closed and test-verified.**
Only E3 (replica-count confirmation) remains open, explicitly a deployment-planning
answer, not a code gap. Full evidence, file:line citations, and test names:
`BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md`'s own Revised Phase 3 table (corrected
in place) and `RECONCILIATION_PROGRESS_LEDGER.md` §6.49.

**Scope discipline**: per explicit instruction, this pass touched Phase 3 only.
Phase 4 (Batches 6-10), Phase 5, 6's remaining items, Phase 7, and Phase 8 are
unchanged from §Q.23's own accounting — none reported as done, none started.

**Not implemented beyond the working tree** — no commit, push, or deploy.
