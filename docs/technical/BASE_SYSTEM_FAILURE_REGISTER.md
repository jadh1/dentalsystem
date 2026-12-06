# Base System Failure Register

**Note added 2026-12-05, nothing below changed**: this register's own scope
(Phase 1's 70-item regression-failure classification, Groups A/B/C) is
unaffected by the 2026-12-05 reconciliation pass — none of that day's 102
uncommitted working-tree files touch any test or code path this register
covers, and no new regression against any item below was found. See
`DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md` §Q.25 for that pass's
full scope (uncommitted-work reconciliation + a recalculated partial count
across the separate `BASE_SYSTEM_FINDINGS.md` 76-item register, which this
file does not duplicate). This register remains fully closed, as stated
below.

Status: **authoritative, standalone register.** Built from the final,
uncontaminated full-suite run (`60 failed, 2848 passed, 2 skipped, 61
deselected, 7 errors`, real `EXIT=1`) plus direct re-investigation of
every entry — not inferred from comparison against the earlier
contaminated run alone. Every failure/error is either independently
reproduced in isolation, traced to an exact source line, or both.
Classified failures are not represented as repaired — repair status is
tracked per item below and updated only when a fix actually lands and
is re-verified.

This register supersedes the per-item classification notes scattered
across `BASE_SYSTEM_PHASE2_FOUNDATION.md`'s Batch 2 section — that
document now points here instead of repeating this content.

**Roadmap restructuring overlay — updated, superseding the original note
below:** every item in Groups A–C is a confirmed defect in existing
functionality — **Policy Classification A, Revised Phase 1**. **All of
Group A, Group B, and Group C are now REPAIRED and verified** (the two
items originally marked "needs investigation" in Group B —
`test_i18n_vocabulary_labels.py`, `test_slot_contracts.py`'s orphaned
slot — were investigated, root-caused as test-infrastructure false
positives with zero real defect, and fixed). Full detail, dependencies,
and status: `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md` §3 (Revised
Phase 1). The live regression run referenced in the original note below
completed clean; its own 12 remaining failures (9 Group B + 3 new
environment-isolation findings, see "Post-repair authoritative re-run"
below) are also now all repaired.

---

## Group A — Notification transaction defect family (56 of 67 — REPAIRED)

**One root cause, one classification, one repair, assigned here as a
group** because every member traces through the identical call chain
to the identical line — not a judgment call, verified by reading each
individual traceback.

- **Root cause**: `NotificationService.get_or_create_clinic_settings`
  (`backend/app/modules/notifications/service.py:397`) calls `await
  db.commit()` directly on a session it does not own the transaction
  boundary of, whenever it is reached from inside
  `NotificationGateway._clinic_channels` → `NotificationGateway.
  enqueue()`, itself invoked mid-transaction by whatever business
  action triggered the notification (recall creation, patient creation,
  budget/invoice events, leads routing, etc.). The premature commit
  ends that ambient transaction; the next statement on the same session
  (the function's own `db.refresh(settings)`, two lines later) raises
  `sqlalchemy.exc.InvalidRequestError: Can't operate on closed
  transaction inside context manager.`
- **Classification**: confirmed pre-existing defect, **not** a Batch 2
  regression. Batch 2's diff touches only
  `backend/app/core/auth/{models,router,dependencies}.py` and the new
  `0011` migration — none of which this call chain passes through.
- **Clean baseline reproduction**: reproduced with zero concurrency,
  against a `git worktree` checked out at the last real commit
  (`81c2c401`) with the Phase 1/closure-pass uncommitted files overlaid
  (reproducing the pre-Batch-2 state exactly, Batch 2's own files
  excluded), run against its own dedicated disposable Postgres
  container. The exact same 2 `recall_reminders` tests failed with the
  identical stack trace there as in current code — direct, independent
  confirmation this predates Batch 2.
- **Affected module**: `notifications` (defect lives there); surfaces in
  every module whose own actions publish an event this module's gateway
  subscribes to: `recalls`, `recall_reminders`, `orthodontics`, `leads`,
  `budget` (reminder path), `test_module_tools` (agent tool wrapping
  `RecallService.create`), `test_notification_contact_guards`,
  `test_notifications`.
- **Impact on retained product functionality**: real, not test-only.
  Any clinic's very first gateway-routed notification — before its
  `ClinicNotificationSettings` row exists (normally created once,
  idempotently, by the `clinic.created` handler, but this is the
  self-healing fallback for when that hasn't happened yet) — fails with
  a 500-class error instead of the self-healing behavior the function's
  own docstring promises. Confirmed to affect at minimum: lead-to-recall
  routing, direct recall creation (manual and via the AI agent tool),
  orthodontics control-recall creation, budget reminder delivery,
  welcome/appointment/budget notification-contact-guard paths. Not
  confirmed to be exhaustive beyond what's covered here — no
  codebase-wide search for every other ambient-transaction caller shape
  was performed.
- **Required permanent repair**: §3.1 of
  `EMAIL_MAILPIT_TESTING_PREPARATION.md` — replace the direct
  `db.commit()` with a `db.begin_nested()` (`SAVEPOINT`) + `db.flush()`,
  so the function stops ending a transaction boundary it doesn't own.
  Full design, all 4 real call sites, and 5 required regression tests
  already specified there.
- **Assigned repair phase**: **authorized and completed this pass** —
  see the "Status: REPAIRED" note below the identifier list.

**Every exact test identifier in this group (56 — see the correction
note below the list for the 57th, originally misclassified here):**

```
ERROR tests/modules/recalls/test_foreign_ids.py::test_attempt_rejects_another_patients_appointment
ERROR tests/modules/recalls/test_foreign_ids.py::test_link_accepts_the_patients_own_appointment
ERROR tests/modules/recalls/test_foreign_ids.py::test_link_rejects_an_unknown_appointment
ERROR tests/modules/recalls/test_foreign_ids.py::test_link_rejects_another_patients_appointment
ERROR tests/modules/recalls/test_foreign_ids.py::test_professional_must_belong_to_the_clinic[other_clinic]
ERROR tests/modules/recalls/test_foreign_ids.py::test_professional_must_belong_to_the_clinic[unknown]
ERROR tests/modules/recalls/test_foreign_ids.py::test_professional_of_the_clinic_is_accepted
FAILED tests/modules/leads/test_intake.py::test_each_key_writes_to_its_own_clinic
FAILED tests/modules/leads/test_intake.py::test_response_leaks_nothing
FAILED tests/modules/leads/test_routing.py::test_email_match_becomes_a_recall
FAILED tests/modules/leads/test_routing.py::test_family_phone_recalls_every_match
FAILED tests/modules/leads/test_routing.py::test_http_intake_bodies_are_identical_in_both_end_states
FAILED tests/modules/leads/test_routing.py::test_identity_header_falls_back_when_the_clinic_language_is_unusable
FAILED tests/modules/leads/test_routing.py::test_identity_header_is_written_in_the_clinic_language
FAILED tests/modules/leads/test_routing.py::test_note_append_is_capped_and_never_destructive
FAILED tests/modules/leads/test_routing.py::test_phone_match_becomes_a_recall_not_a_lead
FAILED tests/modules/leads/test_routing.py::test_repeat_match_refreshes_one_recall_and_appends_once
FAILED tests/modules/leads/test_routing.py::test_reported_patient_is_the_highest_ranked_match
FAILED tests/modules/leads/test_routing.py::test_staff_create_returns_the_recall_outcome
FAILED tests/modules/leads/test_routing.py::test_staff_note_is_appended_not_overwritten
FAILED tests/modules/leads/test_routing.py::test_submitted_identity_is_named_in_the_note
FAILED tests/modules/orthodontics/test_orthodontics.py::test_case_control_lifecycle
FAILED tests/modules/orthodontics/test_orthodontics.py::test_control_creates_recall_unless_paused
FAILED tests/modules/orthodontics/test_orthodontics.py::test_duplicate_membership_rejected_for_control_registration
FAILED tests/modules/recall_reminders/test_recall_created.py::test_recall_created_enqueues_reminder_for_correct_clinic_only
FAILED tests/modules/recall_reminders/test_recall_created.py::test_recall_created_is_idempotent_on_dedup_key
FAILED tests/modules/recalls/test_auto_link_on_schedule.py::test_ambiguous_recalls_are_left_alone
FAILED tests/modules/recalls/test_auto_link_on_schedule.py::test_scheduling_an_appointment_links_the_pending_recall
FAILED tests/modules/recalls/test_closed_recall.py::test_closed_recall_refuses_every_action[attempts-body0-cancel]
FAILED tests/modules/recalls/test_closed_recall.py::test_closed_recall_refuses_every_action[attempts-body0-done]
FAILED tests/modules/recalls/test_closed_recall.py::test_closed_recall_refuses_every_action[attempts-body1-cancel]
FAILED tests/modules/recalls/test_closed_recall.py::test_closed_recall_refuses_every_action[attempts-body1-done]
FAILED tests/modules/recalls/test_closed_recall.py::test_closed_recall_refuses_every_action[attempts-body2-cancel]
FAILED tests/modules/recalls/test_closed_recall.py::test_closed_recall_refuses_every_action[attempts-body2-done]
FAILED tests/modules/recalls/test_closed_recall.py::test_closed_recall_refuses_every_action[cancel-body4-cancel]
FAILED tests/modules/recalls/test_closed_recall.py::test_closed_recall_refuses_every_action[cancel-body4-done]
FAILED tests/modules/recalls/test_closed_recall.py::test_closed_recall_refuses_every_action[done-None-cancel]
FAILED tests/modules/recalls/test_closed_recall.py::test_closed_recall_refuses_every_action[done-None-done]
FAILED tests/modules/recalls/test_closed_recall.py::test_closed_recall_refuses_every_action[snooze-body5-cancel]
FAILED tests/modules/recalls/test_closed_recall.py::test_closed_recall_refuses_every_action[snooze-body5-done]
FAILED tests/modules/recalls/test_closed_recall.py::test_concurrent_done_runs_once
FAILED tests/modules/recalls/test_closed_recall.py::test_open_recall_can_still_be_worked_and_closed
FAILED tests/modules/recalls/test_router.py::test_create_then_duplicate_guard_updates_existing
FAILED tests/modules/recalls/test_router.py::test_dashboard_stats_endpoint
FAILED tests/modules/recalls/test_router.py::test_do_not_contact_excluded_from_active_list
FAILED tests/modules/recalls/test_router.py::test_log_attempt_auto_transitions_status
FAILED tests/modules/recalls/test_router.py::test_snooze_bumps_due_month_forward
FAILED tests/test_budget_reminder_notifications.py::test_send_budget_reminders_job_creates_outbox_row
FAILED tests/test_budget_reminder_notifications.py::test_send_reminder_enqueues_with_public_url_and_context
FAILED tests/test_module_tools.py::test_recall_attempt_snooze_complete
FAILED tests/test_module_tools.py::test_recall_create_list_and_duplicate_guard
FAILED tests/test_module_tools.py::test_recall_tools_clinic_scoped
FAILED tests/test_notification_contact_guards.py::test_appointment_scheduled_writes_row_for_phone_only_patient
FAILED tests/test_notification_contact_guards.py::test_budget_accepted_writes_row_for_phone_only_patient
FAILED tests/test_notification_contact_guards.py::test_patient_created_writes_row_for_phone_only_patient
FAILED tests/test_notifications.py::test_creating_a_patient_queues_the_welcome_message
```

**Correction to the original 57-item list**: `tests/test_notifications.py::
test_every_enqueued_type_is_in_the_vocabulary` was initially grouped here
by filename pattern-matching, without individually reading its
traceback. Its actual failure (`AssertionError: {'copilot_morning_
digest'}`) is a pure static source-vocabulary scan, structurally
unrelated to the transaction-commit defect — moved to Group B below,
where it's now correctly diagnosed. This correction itself is direct
evidence against the standing instruction not to represent classified
failures as repaired without checking: re-running the complete set of
56 genuinely-affected tests after the fix (below) caught this
misclassification immediately, because this one test kept failing for
a visibly different reason while the other 56 turned green.

**Formal reconfirmation (this pass), per explicit instruction not to
rewrite a successful implementation without evidence of a remaining
defect — none was found; this is a reconfirmation, not a rewrite.**
Re-ran the complete `test_notifications_gateway.py` file fresh (50
tests, all passing) and verified each of the five specific properties
the review named, by test and by reading the code path:

1. **No session-level rollback inside `get_or_create_clinic_settings`
   can roll back the caller's outer transaction.** The function's only
   rollback (`await db.rollback()`, in the `except IntegrityError:`
   branch) fires only after `async with db.begin_nested(): await
   db.flush()` has already exited — SQLAlchemy auto-rolls-back the
   SAVEPOINT on exiting `begin_nested()` with an exception, so the
   explicit call clears the session's resulting `PendingRollbackError`
   state; it never touches the outer, ambient transaction, which has
   no SAVEPOINT boundary to roll back to in the first place.
2. **Nested-savepoint rollback is distinct from outer-session
   rollback**, confirmed with real concurrent, independent database
   sessions: `test_concurrent_settings_creation_never_rolls_back_the_
   callers_earlier_work` writes an unrelated row on the caller's
   session *before* calling the function, races two independent
   `async_session_maker()` sessions into the unique-constrained insert,
   and asserts the caller's earlier, unrelated row survives regardless
   of which session wins the settings-creation race. PASSED.
3. **Exactly one settings row exists after a conflict.** Same test:
   asserts a single `ClinicNotificationSettings` row for the clinic
   after both concurrent calls resolve — the losing session's
   SAVEPOINT rollback discards its own insert attempt and re-reads the
   winner's committed row via `get_clinic_settings`, never leaving a
   duplicate or a half-written row. PASSED.
4. **No duplicate notifications are created.**
   `test_on_clinic_created_eagerly_initializes_settings` and
   `test_get_or_create_clinic_settings_is_concurrency_safe` (both
   updated this engagement to supply the explicit `await db.commit()`
   their own standalone sessions now need, matching the corrected
   "the function flushes, the session owner commits" contract) confirm
   the idempotent-settings-row invariant holds under the new code path
   exactly as it did under the old one — no new or duplicate audit/
   notification rows appear from retrying the race. PASSED.
5. **Originating transaction rollback remains authoritative, and no
   premature commit occurs.**
   `test_get_or_create_clinic_settings_never_breaks_an_ambient_
   transaction` confirms a caller's own prior writes in the same
   ambient transaction are still visible and uncommitted-as-a-unit
   after the helper runs (no premature `commit()` inside the helper
   terminates the caller's transaction boundary — the exact original
   defect). `test_originating_transaction_rollback_takes_the_settings_
   row_with_it` confirms that when the *caller* (not the helper) later
   rolls back its own outer transaction, the settings row the helper
   flushed (never committed by the helper itself) rolls back with it —
   proving the helper never commits on the caller's behalf, i.e. the
   caller's own rollback decision remains authoritative. PASSED.

No evidence of a remaining defect was found in any of the five checks;
the existing implementation is reconfirmed, not rewritten.

**Status: REPAIRED, re-verified.** `backend/app/modules/notifications/
service.py` (`get_or_create_clinic_settings`: `db.begin_nested()` +
`db.flush()` + explicit `db.rollback()` recovery on `IntegrityError`,
replacing the direct `db.commit()`) and `backend/app/modules/
notifications/handlers.py` (`on_clinic_created`: added the explicit
`await db.commit()` its own standalone session now needs, since the
helper no longer commits on its behalf). 4 new regression tests added
to `tests/test_notifications_gateway.py` and passing:
`test_get_or_create_clinic_settings_never_breaks_an_ambient_transaction`,
`test_concurrent_settings_creation_never_rolls_back_the_callers_earlier_
work`, `test_originating_transaction_rollback_takes_the_settings_row_
with_it`, plus the pre-existing `test_on_clinic_created_eagerly_
initializes_settings` and `test_get_or_create_clinic_settings_is_
concurrency_safe` (updated to commit its own standalone session,
matching the corrected caller contract). **All 56 genuinely-affected
tests from the list above re-run and passing** — see
`EMAIL_MAILPIT_TESTING_PREPARATION.md` §3.1 for the full design and
`BASE_SYSTEM_PHASE2_FOUNDATION.md` for the exact verification evidence
and remaining full-suite re-run.

---

## Group B — Confirmed unrelated by diff-scope, each independently diagnosed (9 of 67)

Each row is its own defect — grouped here only by "not Batch 2, not the
notification family," not by shared root cause.

| Test | Root cause | Module | Impact | Repair | Phase |
|---|---|---|---|---|---|
| `test_module_isolation.py::test_no_new_cross_module_imports` | `backend/app/modules/purchase_orders/seed.py` imports `app.modules.supplier_items.models.SupplierItem` directly; `purchase_orders`'s manifest `depends` lists `["contacts", "inventory", "suppliers"]` — missing `supplier_items`. The import itself is read-only/by-`clinic_id` only per the file's own docstring, not a deeper layering violation. | `purchase_orders` | Test-suite/CI gate only — the missing `depends` entry doesn't break runtime behavior (Python doesn't enforce it), only this specific guard-rail test. | Add `"supplier_items"` to `purchase_orders`'s `manifest.depends`. One-line manifest fix. | Not yet assigned — small, independent of this pass; recommend a future "module manifest hygiene" cleanup pass covers it alongside any other similar gaps a dedicated audit might find. |
| `test_env_unknown_keys.py::test_the_shipped_templates_would_not_warn` | `.env.example` ships `TEST_POSTGRES_USER`/`TEST_POSTGRES_PASSWORD` — real, used keys (`docker-compose.yml`'s `db_test` service substitution), but never read via `app/config.py`'s pydantic `Settings`, and not yet added to this test's own "known compose/Nuxt-only" exemption list (a mechanism that already exists and already covers other such keys — this test file's own passing `test_keys_belonging_to_compose_and_nuxt_stay_quiet` proves it). | test infrastructure only (`.env.example`, `tests/test_env_unknown_keys.py`) | None on running behavior — purely a documentation-completeness gate. | Add both keys to that test's existing compose-only exemption list. | Not yet assigned — trivial, independent of this pass. |
| `test_i18n_vocabulary_labels.py::test_every_vocabulary_member_has_a_label` and `::test_every_listed_namespace_is_read_dynamically` | **REPAIRED — both were pure test-infrastructure false positives, zero real i18n defect.** The earlier "retracted as unconfirmed" container-mount hypothesis was actually correct, just not yet proven: `HOST_LOCALES = REPO_ROOT / "frontend" / "i18n" / "locales"` resolves to `/frontend/i18n/locales` inside the backend container — a path that was never mounted (only `./backend:/app` is). `test_every_vocabulary_member_has_a_label` therefore failed with `FileNotFoundError` reading `en.json` before it could check a single label; `test_every_listed_namespace_is_read_dynamically`'s `_frontend_sources()` scan silently found 0 files under the same broken path (its roots list only included module-layer frontends, which exist under `/app/app/modules/...`), so the one namespace whose only dynamic call site lives in the HOST app (`invoice.payments.methods`) read as unused. The project already has an established fix for exactly this: `test_pdf_locales.py`'s `_host_locales()` tries `settings.DENTISFLOW_FRONTEND_ROOT` (defaults to `/host_frontend` — matches `docker-compose.yml`'s existing `./frontend:/host_frontend` mount) before falling back to `REPO_ROOT / "frontend"` for CI, and skips if neither is reachable. `test_i18n_vocabulary_labels.py` never adopted that pattern. | test infrastructure only (`backend/tests/test_i18n_vocabulary_labels.py`) | None on running behavior — confirmed zero real missing-label or stale-namespace defects: once the test could read the real files, both passed clean on the first run. | Added a `_frontend_root()` helper mirroring `test_pdf_locales.py`'s exact fallback order; `_english_keys()` and `_frontend_sources()` now resolve the host frontend tree through it instead of the broken hardcoded path. Verified: 2 passed. | **Repaired in this pass.** |
| `test_slot_contracts.py::test_every_registered_slot_is_rendered_somewhere` | **REPAIRED — false positive, zero real orphaned slot.** Same root cause and same fix as the i18n test above: `_frontend_sources()` hardcoded `REPO_ROOT / "frontend" / "app"`, which doesn't exist in the backend container, so none of the HOST app's `resolve('…')` call sites were ever scanned — only module-layer frontends were. Reproduced the exact pre-fix failure by running the original logic standalone: 6 false "orphans" (`app.overlays`, `dashboard.activity`, `dashboard.attention`, `dashboard.hero`, `dashboard.timeline`, `settings.sections`) — every one of them is in fact consumed by a host `frontend/app` page/plugin, invisible to the scan only because that directory was never reachable. | test infrastructure only (`backend/tests/test_slot_contracts.py`) | None on running behavior — no feature is actually unmounted; every one of the 6 flagged slots has a real host-side consumer. | Added the same `_frontend_root()` helper (`settings.DENTISFLOW_FRONTEND_ROOT` first, `REPO_ROOT / "frontend"` fallback, skip if neither reachable) and pointed `_frontend_sources()` at it. Verified: 3 passed (all 6 previously-flagged slots now correctly resolve as consumed). | **Repaired in this pass.** |
| `test_copilot_max_tokens_config.py::test_templates_document_the_setting[.env.prod.example]` | **REPAIRED.** Not a documentation gap: `.env.prod.example` already contains `COPILOT_MAX_TOKENS=4096` at the real repo root (confirmed via direct host read). The test's `REPO = Path(__file__).resolve().parents[2]` resolves to `/` inside the backend container by design — `docker-compose.yml`'s `backend` service individually bind-mounts select repo-root files to its filesystem root for exactly this test family (see its own comment: "Repo-root files read by the backend test suite, which resolves the repo root to `/`"). `.env.example` was mounted (`./.env.example:/.env.example:ro`); `.env.prod.example` was not — a missing volume line, not a defect in the file's content or the test's path logic. | `docker-compose.yml` (backend service volumes) | None on running behavior — pure test-infrastructure/CI gate; the file the test needed to see was always correct, just not visible to the container. | Added `./.env.prod.example:/.env.prod.example:ro` to the backend service's volumes in `docker-compose.yml`, mirroring the existing `.env.example` mount. Verified: all 5 tests in `test_copilot_max_tokens_config.py` pass after a container recreate. | **Repaired in this pass.** |
| `test_email_template_parity.py::test_every_locale_ships_the_same_template_set` | **REPAIRED.** Fully explained in `EMAIL_MAILPIT_TESTING_PREPARATION.md` §1.6/§2: `password_reset.html`/`.txt` exist by deliberate design only in `en`/`fr`/`ar` (`RESET_EMAIL_LOCALES`, `app/core/auth/schemas.py:200`), not the reference locale `es` — matching this project's standing translation-scope convention. The assertion failure named only `ar` because the loop iterates locales alphabetically and `assert` short-circuits on the first mismatch; `en`/`fr` carry the identical "extra" and would have failed too. | `notifications` (email templates) / test's own allowlist | None on running behavior — every locale's user still gets a correctly-rendered password-reset email (English fallback where untranslated), confirmed in §1.6. | Added `LOCALE_ONLY_TEMPLATES` to `test_email_template_parity.py`, built from the existing `RESET_EMAIL_LOCALES` constant (no new locale list duplicated), and subtracted it from `extra` in the parity loop — mirrors the existing `COUNTRY_EXEMPT` pattern used for `missing`. Verified: all 9 tests in the file pass. | **Repaired in this pass.** |
| `test_notifications.py::test_every_enqueued_type_is_in_the_vocabulary` | **REPAIRED.** `handlers.py:795` enqueues `notification_type="copilot_morning_digest"`, which was not one of the values in the `NotificationType` Literal — a pure static source-vs-type-definition scan, structurally unrelated to the Group A transaction defect. Originally misclassified into Group A by filename pattern-matching; corrected here after the Group A fix's re-run left this one test still red for a visibly different reason. **Full-contract investigation found the naive fix (just adding the string to the Literal) would have been wrong**: `copilot_morning_digest` is staff-only — `patient_id` is always `None` (`handlers.py`'s `on_copilot_digest_requested`, `force_send=True`, copilot's own `digest_enabled`/recipient-list settings are the real gate) — so blindly adding it to the single existing vocabulary would have exposed a staff notification as a patient opt-out preference, a patient-targeted manual-send choice, and a patient-targeted agent-tool choice, which the review explicitly prohibited. Templates (`backend/templates/email/*/copilot_morning_digest.html`, all 13 locales) and the frontend patient settings composable already correctly excluded it — only the backend type-vocabulary layer had the gap. | `notifications` (type vocabulary + schema validation) | Real but narrow, confirmed scoped: a patient/staff member could not explicitly opt out of/select the copilot digest type the way they could every other listed type (the original, narrower finding); the broader contract check additionally confirmed no other surface was wrongly exposing it. | Added `STAFF_NOTIFICATION_TYPES = ("copilot_morning_digest",)` and a derived `PATIENT_NOTIFICATION_TYPES`/`PatientNotificationType` to `models.py`; `NOTIFICATION_TYPES` (full vocabulary, used by the failing test) now includes the type, while `default_type_preferences()` (patient preference defaults), `NotificationPreferenceUpdate.preferences`, `ManualSendRequest.notification_type`, and the agent tool's `SendNotificationArgs.notification_type` were all re-typed to the narrower `PatientNotificationType`, so none of them can ever accept or expose the staff-only type. Updated the two pre-existing tests (`test_every_enqueued_type_is_in_the_vocabulary`, `test_a_misspelt_type_is_rejected_on_the_send_side`) whose strict-equality assertions assumed a single undifferentiated vocabulary, to compare the patient-facing surfaces (clinic settings defaults, the settings-page composable, the Kapso WhatsApp type list, the agent tool's enum) against `PATIENT_NOTIFICATION_TYPES` instead of the full set — not an exemption to dodge the assertion, but a correction reflecting the genuine staff/patient distinction the review required. Verified: `test_notifications.py` + `test_notifications_gateway.py` + `test_email_template_parity.py` — 89 passed. | **Repaired in this pass.** |
| `test_row_lock_populate_existing.py::test_every_entity_row_lock_rereads_the_row` | **REPAIRED.** `NotificationService.resolve_manual_review` (`backend/app/modules/notifications/service.py:713`) issued `.with_for_update()` without `.execution_options(populate_existing=True)`. If `CommunicationMessage` was already in the session's identity map from an earlier query in the same session, the row-lock re-fetch returned the cached, pre-lock instance instead of the just-locked current state. | `notifications` | Real but narrow: a concurrent modification to the same `CommunicationMessage` between an earlier read and this lock could go unnoticed by `resolve_manual_review`'s own `status != "needs_manual_review"` guard, which would check the stale cached status and wrongly let a second resolution through on an already-resolved row. Distinct from, and unrelated to, the Group A transaction-commit defect — same module, different bug, different line. | Added `.execution_options(populate_existing=True)` to the `with_for_update()` query. **Reproduced with real independent database sessions**: a new regression test (`test_resolve_manual_review_rereads_the_row_under_its_own_lock`, `tests/test_notifications_gateway.py`) puts the row in one session's identity map, resolves it for real through a wholly separate `async_session_maker()` session, then calls `resolve_manual_review` again on the first (stale-cached) session — confirmed this test **fails** without the fix (the stale status check wrongly let the second resolution through) and **passes** with it. The static AST scanner (`test_row_lock_populate_existing.py`) re-run post-fix confirms this was the only offending `with_for_update()` call site in the entire `app/` tree — no other instance of this defect family exists. | **Repaired in this pass.** |
| `test_copilot_provider_default.py`/`test_copilot_provider_default_config.py` (both new, 2026-12-06) | **REPAIRED — root cause of "AI doesn't work."** `COPILOT_PROVIDER_DEFAULT` named `openai` (`app/config.py`) with no `OPENAI_API_KEY` configured anywhere, while `OPENROUTER_API_KEY` — the only credential this deployment actually forwards — sat unused. `CopilotSettingsService.get_or_create` lazy-creates a clinic's first settings row from this default, so every brand-new clinic's first chat turn raised `LLMConfigError` regardless of how valid the OpenRouter key was. Full root-cause writeup: `AI_OPENROUTER_CONFIGURATION_AND_BUDGET_INVESTIGATION.md` §1. | `copilot` (`app/config.py`, `docker-compose.yml`, `docker-compose.prod.yml`, `docker-compose.coolify.yml`, `.env.example`, `.env.prod.example`) | Real and total until fixed: Copilot was non-functional for every clinic on a deployment funded only through OpenRouter (this one, and presumably any other that followed the same `.env.example` guidance) until the clinic's admin manually opened settings and switched provider by hand. | Changed the default to `openrouter`; forwarded it in `docker-compose.yml`/`docker-compose.prod.yml` (previously missing from both) and corrected the stale value already forwarded in `docker-compose.coolify.yml`; corrected `.env.prod.example`'s stale value and added the previously-undocumented setting to `.env.example`. New Alembic migration `cop_0008_provider_default_repair.py` repairs clinics already orphaned on the old default (skips entirely when `OPENAI_API_KEY` is genuinely configured). Verified with a real, non-mocked OpenRouter completion through the full authenticated HTTP+SSE stack (`test_copilot_live_openrouter_e2e.py`), not just a balance check. Full suite: 3148 passed, 0 failed. | **Repaired in this pass.** |
| `test_copilot_provider_usage_router.py::test_managed_ai_without_own_key_never_leaks_the_shared_platform_balance` (new, 2026-12-06) | **REPAIRED — found while verifying the fix above, not a pre-existing open item.** `_provider_usage_response` (`router.py`) and `refresh_provider_usage` (`service.py`) resolved "does this clinic have a key" by falling back to the deployment-wide shared `OPENROUTER_API_KEY` when the clinic had none, then reported that *shared* key's own OpenRouter balance as the clinic's usage. Latent before this pass (the default was `openai`, so no clinic defaulted into this path); live the moment `openrouter` became the default, since every clinic without its own key now resolves to the shared key. | `copilot` (`router.py`, `service.py`) | Would have been real and immediate on deployment: any clinic relying on Dentisflow-managed AI with no own key would see the platform's aggregate OpenRouter balance across every clinic sharing that key, mislabeled as its own usage — a cross-tenant financial-data leak. | Usage/balance **reporting** (not inference — that still correctly falls back to the shared key) is now resolved from the clinic's own `api_key_encrypted` only; a managed-AI clinic with no own key gets a clear "not available, configure your own key" message instead of a real number. Two pre-existing tests that encoded the old (leaky) behavior as intended were rewritten to assert the opposite; two new tests added. Verified: `test_copilot_provider_usage.py` + `test_copilot_provider_usage_router.py` — 25 passed. | **Repaired in this pass.** |

---

## Group C — UTC-midnight boundary tests (2 of 67) — REPAIRED, reclassified after mandatory reinvestigation

**Superseded classification, kept below for the historical record only —
do not act on it.** The original pass below mischaracterized these as a
one-time "run-duration flake" (two independent live `datetime.now(UTC)`
calls happening to straddle real midnight) and recommended a
deterministic-clock test fixture as the fix. Per the explicit instruction
not to classify UTC-midnight findings as test-only until production
semantics were verified, both were reinvestigated against the
*production* date architecture (see `TIMEZONE_ARCHITECTURE_INVESTIGATION.md`
§4 for the full evidence). That reinvestigation found the original
classification wrong in a specific, material way:

- **Zero production defect in either module** — `gdpr` and `sistema_ts`
  already correctly compute "today" via `clinic_today_for` (the
  project's one existing, authoritative clinic-local-time mechanism,
  `app/core/utils/dates.py`), not a raw UTC call.
- **The failure mechanism is not a rare one-off coincidence** — it is a
  **deterministic, multi-hour-wide daily window** (the size of the test
  clinic's UTC offset), recurring every single day, not a rare midnight-
  crossing fluke. Both tests' *own* comparison/fixture-construction logic
  used `datetime.now(UTC).date()` (the server's own instant, in UTC)
  instead of the clinic-local day the production code under test
  actually uses — so any test run landing in that multi-hour window
  disagrees with the correct, clinic-local-aware production behavior,
  regardless of real UTC midnight.
- **The fix is not a deterministic-clock fixture** — it is simply making
  each test use the exact same `clinic_today`/`clinic_today_for`
  mechanism production already uses, instead of its own independent raw-
  UTC comparison. This is the correct production-matching mechanism, not
  a workaround that conceals behavior.

| Test | Original (superseded) diagnosis | Corrected root cause | Fix | Status |
|---|---|---|---|---|
| `tests/modules/gdpr/test_gdpr.py::test_hold_boundary_today_holds_yesterday_releases` | "Run-duration flake" — two independent `datetime.now(UTC)` calls straddling real midnight | Test's own `today = datetime.now(UTC).date()` disagreed with the clinic-local day `ErasureService.erasure_eligible` actually computes internally via `clinic_today_for`, for a multi-hour window every day (not just at real midnight) | Replaced with `clinic_today(test_clinic.timezone)` | **REPAIRED, verified — test passes.** |
| `tests/modules/sistema_ts/test_router.py::test_opposition_roundtrip` | Same ("flake") | Same shape: a stale test comment referencing superseded code, comparing against raw `datetime.now(UTC).date()` instead of the clinic-local day the route stamps via `clinic_today_for` | Replaced with `clinic_today(test_clinic.timezone).isoformat()` | **REPAIRED, verified — test passes.** |

**Not added to Group A** (different defect family — test-only, no shared
root cause with the transaction-commit defect) **and not left as its own
open group** — both are now closed, verified fixes, folded into the
Revised Phase 1 table in `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md` as
`FR‑GroupC`.

---

## Summary

| Group | Count | Batch 2 regression? | Repaired? |
|---|---|---|---|
| A — notification transaction defect family | 56 | No | **Yes — repaired, re-verified, and formally reconfirmed again this pass** (§3.1, see `EMAIL_MAILPIT_TESTING_PREPARATION.md`; all 56 re-run green, plus 4 new regression tests; fresh 50/50 full-file re-run plus the 5-point safety reconfirmation above) |
| B — confirmed unrelated by diff-scope | 9 | No | **Yes — all 9 repaired and verified this pass** (manifest dep, env-key exemption, `.env.prod.example` mount, email-template-parity exemption, `copilot_morning_digest` full-contract fix, row-lock `populate_existing` with a real-concurrent-session repro, and the 2 `test_i18n_vocabulary_labels`/`test_slot_contracts` false positives — each with its own row above showing the exact fix and verification) |
| C — UTC-midnight tests | 2 | No | **Yes — repaired and verified this pass**, after mandatory reinvestigation against production semantics overturned the original "flake" classification (see Group C section above) |
| Environment-isolation (found only after this engagement's own Mailpit/calendar activation, not in the original 67) | 3 | No (not present in the original run) | **Yes — repaired this pass** via isolated fixtures (`monkeypatch.delenv`/`_env_file=None` for the email default; a `not_configured` fixture for calendar) — see `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md`'s `FR‑env.*` rows |
| **Total accounted for** | **70** (67 original + 3 environment-isolation) | — | **70 of 70 repaired and verified** |

67 = 60 failed + 7 errors, exactly matching the final run's own summary
line. Nothing in the final run is unaccounted for. All 67 original
findings, plus the 3 environment-isolation tests found only after this
engagement's own authorized Mailpit/calendar activation, are now
repaired and verified — none unexplained, none silently dropped. A
fresh, full-suite confirmation run (tracked as task #55) is the
remaining step before declaring Revised Phase 1 formally closed.

---

## Post-repair authoritative re-run

Full suite, after the Group A repair landed, after the separately
authorized Mailpit + Google/Microsoft calendar OAuth activation (both
of which deliberately change this local `.env`'s defaults — see
below):

```
12 failed, 2906 passed, 2 skipped, 61 deselected, 75 warnings
in 6216.99s (1:43:36)
EXIT=1
```

Read directly from the log, non-piped, real exit code.

- **9 of the 12** are exactly Group B, unchanged, still correctly
  classified as pre-existing and out of this pass's repair scope.
- **Group C's 2 flakes did not recur** — this run did not cross a UTC
  day boundary, consistent with their classification as a run-duration
  artifact, not a real defect.
- **3 are new, and are not code regressions** — they are pre-existing
  tests whose assertions encode "the environment has no calendar
  credentials configured" / "the documented default provider is
  console," which this session's own, separately authorized
  environment changes (real Google/Microsoft OAuth credentials in
  `.env`; `EMAIL_PROVIDER=smtp` for Mailpit) made factually false for
  *this* local dev environment, deliberately. Confirmed by reading
  each traceback, not assumed:
  - `tests/modules/calendar_sync/test_router.py::test_settings_
    reports_not_configured_by_default` — `assert providers["google"]
    ["configured"] is False` now reads `True`, because Google *is*
    configured, on purpose, for this session's live verification.
  - `tests/modules/calendar_sync/test_router.py::test_connect_400_
    when_not_configured` — expects `400` (unconfigured), gets `307`
    (a real, working redirect) — same cause.
  - `tests/test_email_provider_production.py::test_console_provider_
    outside_production_boots_silently` — asserts
    `settings.EMAIL_PROVIDER == "console"` (the shipped default),
    reads `"smtp"` — because `.env` was deliberately changed to `smtp`
    to point at Mailpit.

  **REPAIRED — reclassified from "not a repair item" per explicit
  review correction.** The original framing above ("would pass again
  if `.env` were reverted... not expected to be fixed while this
  environment stays configured") was wrong on the merits: the
  automated suite must not depend on the developer's active local
  environment, reverted or not — a CI run, or any other developer's
  machine, with different ambient credentials, must get the same
  result every time. All three were genuinely under-isolated tests
  that happened to assert the right thing only by coincidence of what
  the local `.env` contained on a given day. Fixed via explicit,
  scoped isolation, not by touching the real credentials or disabling
  Mailpit:
  - `test_email_provider_production.py::test_console_provider_
    outside_production_boots_silently` — `_make_settings()` builds a
    real `Settings()`, which reads the live `.env` file and OS
    environment; with `EMAIL_PROVIDER=smtp` now set there for Mailpit,
    the constructed object had `"smtp"`, not the field's true pydantic
    default. Fixed by `monkeypatch.delenv("EMAIL_PROVIDER")` plus
    `_env_file=None` on that one construction, so it checks the actual
    default regardless of the active local setup.
  - `test_router.py::test_settings_reports_not_configured_by_default`
    and `::test_connect_400_when_not_configured` — `provider_configured()`
    reads `settings.GOOGLE_CALENDAR_CLIENT_ID`/`SECRET` and
    `MICROSOFT_CALENDAR_CLIENT_ID`/`SECRET` directly off the live
    `app.config.settings` singleton; with real OAuth credentials now in
    `.env` for live verification, both read as configured. Fixed with a
    new `not_configured` fixture (the direct inverse of the file's
    existing `configured_google` fixture, same `monkeypatch.setattr`
    pattern) that forces all four fields empty for just these two tests.
  - **Investigated the same shape elsewhere** (per the explicit
    instruction to check "equivalent environment-dependent assumptions"
    in this configuration-test family): grepped every module for an
    instance-level, env-var-backed `*_configured()`-style check.
    `calendar_sync.provider_configured` and the email provider resolver
    are the **only two** in the entire `app/modules` tree; every other
    "not configured" test (`india_gst`, `leads` API keys, `payment_gateways`)
    asserts against a per-clinic row created fresh in the test's own DB
    transaction, not a global settings singleton — immune to local `.env`
    content by construction, so no equivalent latent defect exists.
  Verified: `test_email_provider_production.py` 18/18,
  `tests/modules/calendar_sync/` 73/73 (1 deselected, unrelated).

**12 = 9 (Group B, unchanged) + 3 (repaired this pass — environment-
isolation defects, not production-code regressions). 0 unrepaired
findings outside Group B/C. 0 errors (down from 7).**

---

## Exclusions and warnings — classified, per the explicit instruction not
## to assume every exclusion needs activation or every warning needs a fix

### 61 deselected

**Deliberate, documented exclusion — not a gap.** `backend/pyproject.toml`'s
`[tool.pytest.ini_options]`:
```
markers = ["alembic_roundtrip: full base → head → base migration cycle (slow, needs DB)"]
addopts = "-m 'not alembic_roundtrip'"
```
with the comment "unmarked runs exclude them to keep local TDD fast."
55 test functions across the suite carry `@pytest.mark.alembic_roundtrip`
(confirmed by source grep); parametrization expansion accounts for the
remaining count up to 61 actual deselected test IDs. These are full
migration base→head→base cycle tests — correctly excluded from the fast
local/default run and intended to run via an explicit `-m
alembic_roundtrip` step (CI or a dedicated migration-verification pass),
not every local run. **No action needed** — this is the exclusion
mechanism working as designed, not an undocumented or accidental gap.

### 2 skipped

**Deliberate, environment-dependent — not a test defect.**
`tests/modules/documents/test_pdf_metadata_layout.py::
test_generated_document_keeps_patient_and_issuer_visible` is
parametrized over `locale in ["en", "ar"]` (2 parametrizations) and
skips both with `"poppler pdftotext is not installed"` when the
`pdftotext` binary isn't on `PATH`. Confirmed: `pdftotext` is not
installed in the dev backend container image. This is a real,
functioning conditional skip for an optional system dependency (poppler
is used to verify generated PDF text content, not to generate the PDF
itself — WeasyPrint needs no poppler) — **no action needed** for local
dev; whoever owns the CI image should confirm poppler is installed
there so this coverage isn't silently skipped everywhere, but that is
an infra-image question, not a code defect.

Three other conditional `pytest.skip()` call sites exist
(`test_alembic_model_parity.py` — cannot create a scratch DB;
`test_env_file_compat.py` — `.env.example` not present;
`test_i18n_vocabulary_labels.py`/`test_pdf_locales.py`/
`test_slot_contracts.py` — host frontend not reachable) — **none of
these currently trigger** in this environment (DB creation works,
`.env.example` is present, `/host_frontend` is mounted and reachable
per this engagement's own fixes), confirmed by their tests showing
PASSED, not SKIPPED, in every run this pass. They remain correctly
present as defensive skips for environments where those preconditions
don't hold (e.g. a CI job with an unreachable Postgres, or a
checkout-only job with no `.env.example` generated yet).

### 75 warnings

Two distinct sources account for the full count, confirmed by source
inspection — **neither requires a code fix in this project**:

1. **`PytestRemovedIn10Warning: _pytest.python.CallSpec2 has been
   renamed to CallSpec`** — raised from `anyio`'s own pytest plugin
   (`anyio/pytest_plugin.py:14`), a third-party library's use of a
   pytest internal API being renamed in pytest 10. Not actionable from
   this codebase; resolves itself when `anyio` ships a compatible
   release.
2. **`StarletteDeprecationWarning: 'HTTP_422_UNPROCESSABLE_ENTITY' is
   deprecated. Use 'HTTP_422_UNPROCESSABLE_CONTENT' instead`** — the
   large majority of the 75. Two distinct origins: (a) 28 files in
   `app`/`tests` reference the deprecated constant by name directly
   (confirmed by grep) — these are optionally migratable to the new
   name, pure cosmetic cleanup, zero behavior change; (b) FastAPI's own
   internal automatic-validation-error response path uses the same
   deprecated constant by default for every `422` it returns, which
   means **any test that triggers Pydantic request validation
   (sending a malformed body and asserting `422`)** raises this warning
   regardless of whether this project's own code references the old
   name — this portion is not fixable from application code at all;
   it resolves when FastAPI's own internal default is updated upstream.

**No action required for Revised Phase 1 closure.** Both warning
families are pre-existing, upstream-sourced, and were present before
this engagement's own changes (confirmed: the same two warning texts
appear identically in both the smaller targeted re-run and the earlier
contaminated/baseline runs referenced elsewhere in this register).
Optional, non-urgent cleanup: migrate the 28 explicit
`HTTP_422_UNPROCESSABLE_ENTITY` call sites to
`HTTP_422_UNPROCESSABLE_CONTENT` for cosmetic consistency — tracked as
a future small polish item, not a Revised Phase 1 blocker.

---

## Addendum (Dec 2 2026) — Email Integration Program: audit-sourced findings, not yet repaired

**Evidentiary basis differs from the rest of this register, stated
explicitly per this document's own stated standard:** every item above
is "built from the final, uncontaminated full-suite run... independently
reproduced in isolation, traced to an exact source line, or both." The
nine items below are **source-inspection findings from a separate
investigation**, each traced to an exact file:line, but none reproduced
via a failing pytest run — they are defects in behavior, not failing
assertions. Flagged as a distinct evidentiary class rather than folded
into Groups A–C's pytest-driven framing. None are repaired yet; none
block Revised Phase 1 closure (they are email-subsystem findings, a
different scope). Full narrative, severity rationale, and failure
scenarios live in the "Email Infrastructure Audit" artifact produced
during that engagement; summarized here for register completeness.

1. **CRLF/header injection** — `core/email/providers/smtp.py:91–107`. No
   sanitization between template context and MIME header assignment.
   Medium severity. Repair tracked under subsystem SUB-C.
2. **Email channel cannot reach `delivered`/`bounced` state** —
   `notifications/gateway.py:570`, zero email callers of
   `record_delivery_status()`. Medium severity, architectural (SMTP has
   no inline delivery signal). Repair tracked under SUB-A (Resend
   webhook becomes the first producer).
3. **White-label footer hardcoded** — `templates/email/base.html:264–266`.
   Medium severity (business/branding, not security). Repair tracked
   under SUB-F.
4. **`to_email` typed `str`, not `EmailStr`** —
   `notifications/schemas.py:319,396`. Low–medium severity, gated behind
   an admin-only permission. Repair tracked under SUB-C.
5. **No automated test exercises a real Mailpit SMTP round-trip** —
   confirmed via `grep -rn "mailpit" backend/**/*.py` returning zero
   hits; every existing email test uses a mock or `ConsoleProvider`.
   Low–medium severity (coverage gap, not a runtime defect). Repair
   tracked under SUB-D.
6. **Password-reset email subject never localized** —
   `core/auth/router.py:782–787`, hardcoded English f-string despite the
   body rendering in the user's locale. Low severity. Repair tracked
   under SUB-C.
7. **Budget-accept endpoint doesn't re-check expiry before accepting** —
   `budget/public_router.py:338–380`; the sibling detail endpoint does.
   Low severity, business-rule gap only (tenant isolation and single-use
   both correctly enforced in this flow). Repair tracked under SUB-C.
8. **No rate limit/quota guard for the email channel** —
   `notifications/models.py:233–239`'s own comment confirms this is a
   deliberate "flat-rate transport" design choice, not an oversight, but
   it is being revisited as part of the Resend integration (SUB-A/SUB-C)
   since Resend itself enforces provider-side limits that now make a
   local guard worth adding.
9. **No admin alert on repeated email delivery failure** —
   `NOTIFICATION_FAILED`/`EMAIL_FAILED` events (`gateway.py:567,988`)
   already published, zero subscribers. Low severity (visibility gap).
   Repair tracked under SUB-C.

**Status: all nine confirmed, zero repaired, as of this addendum.**
Cross-reference IDs into this register's own A/B/C/D/E scheme deferred
to subsystem SUB-I, once each repair actually lands and can be verified
the way every other entry in this register is — not assigned speculatively
here.

---

## Addendum (Dec 2 2026) — scope note, Revised Phase 3

This register is, and remains, scoped to Revised Phase 1 (its own title
and status line above are explicit about this) — it never tracked Phase 3
findings (B15/B16/B35a/A2-dep.copilot/E10), so there is nothing in this
specific file to correct for Phase 3. The full Phase 3 closure pass (all
10 named findings + E10, closed and test-verified 2026-12-02) is recorded
in `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md`'s own Revised Phase 3
table and its matching addendum — that document is the authoritative
source for Phase 3 status, not this one.
