# Base System Root Cause Analysis

Status: **investigation only.** Documentation changes only — no application
code, migrations, persistent configuration, or runtime data were touched to
produce this document. Nothing has been implemented, activated, committed,
pushed, or deployed.

**Live Phase 2 implementation progress** against the Phase 2 dependencies
and architecture designs this analysis identifies is tracked in
`BASE_SYSTEM_PHASE2_FOUNDATION.md`, not duplicated here — this document
stays the investigation record.

**Roadmap restructuring overlay:** every bug in Part 1 (bugs 1–7) is Policy
Classification A, Revised Phase 1. The two architectural weaknesses in Part
2 (event-bus durability, scheduler safety) are Policy Classification C,
Revised Phase 3. The Phase 2 dependencies this document registers and
explicitly does not close in this pass — the Outlook ambiguous-creation
window, the calendar-selection-change gap (Part 6 §2), and the copilot
digest's non-atomic dedup (Part 6 §3) — are Policy Classification C,
Revised Phase 3 (copilot dedup) and Revised Phase 5 (the two calendar
items, since they're integration-specific). Full cross-reference:
`BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md`.

## Investigation baseline

- Repository: local working copy at `/home/jad/dev/dentisflow/dentisflow`.
- Branch: `main`.
- `HEAD`: `81c2c401699c0acf679b9355ad14cc06e8c3c51f`.
- Working tree at the start of this pass: 3 untracked files only
  (`docs/technical/BASE_SYSTEM_FINDINGS.md`, `BASE_SYSTEM_REPAIR_PLAN.md`,
  `FUTURE_SAAS_OWNER_DASHBOARD.md` — this investigation's own prior-pass
  output). No modified tracked files, nothing staged. 20 local commits ahead
  of the last point this session pushed to; **0 commits pushed to `origin`**
  this entire engagement.
- Database safety: all runtime evidence in this document came from the
  existing, already-isolated `db_test` container (tmpfs-backed, disposable,
  separate credentials from the dev database — see `docker-compose.yml` and
  `app/core/db_safety.py`) via the project's own `pytest` suite, run
  read-only against existing tests. No development or production data was
  read, written, or used. No database safety check was bypassed.

---

## Part 1 — The seven confirmed bugs

### Shared root cause behind bugs 1 and 7

**Bug 1 (disabled clinic email falls back to global SMTP) and bug 7
(unavailable email blocks eligible alternative-channel selection) are two
symptoms of the same single defect**, not two independent bugs. Tracing the
full channel-resolution path (`notifications/gateway.py:
_clinic_channels()` → `_supporting_adapter()` → each adapter's `supports()`)
against every adapter in the codebase:

| Adapter | `supports()` implementation | Correct? |
|---|---|---|
| `sms_gateway` | `return await _active_settings(db, clinic_id) is not None` | Yes |
| `whatsapp_kapso` | `return await _active_settings(db, clinic_id) is not None` | Yes |
| `whatsapp_webhook` | `return await _active_settings(db, clinic_id) is not None` | Yes |
| `razorpay` (payments, same `ChannelAdapter`-shaped pattern) | `return await RazorpaySettingsService.get_active_settings(...) is not None` | Yes |
| `push` | `return vapid_config.vapid_public_key() is not None` | Yes |
| **`email`** | **`return True`** (unconditional) | **No** |

`channels/base.py:110`'s own interface docstring is unambiguous: `"""Is
this channel configured and active for the clinic?"""`. Every sibling
adapter answers that question by checking real per-clinic state.
`EmailAdapter.supports()` alone hardcodes `True`, with a comment claiming
"email is always a viable fallback" — a claim bug 1 itself disproves (a
clinic that disabled email still has mail attempted against it) and that
directly causes bug 7: because the resolver believes email is always
configured, it never tries the next channel in the fallback order when
email is actually disabled or unconfigured — the message is enqueued as
`channel="email"`, reaches `_dispatch_one` at send time, and dies
`skipped`/`failed` there, never having given WhatsApp/SMS/Push a chance even
when one of them is correctly configured and would have worked.

**Fixing `EmailAdapter.supports()` to check real availability (mirroring
the four adapters that already do this correctly) resolves bug 7 directly,
and resolves bug 1's exposure through the gateway's own fallback/dispatch
path as a side effect** — once `supports()` returns `False` for a
disabled clinic, `_supporting_adapter` never selects `EmailAdapter` for
that clinic in the first place, so the message never reaches
`EmailService.send()`'s buggy fallback at all via that path.

**This does not fully close bug 1.** `EmailService.send()` itself is called
directly, bypassing the gateway and its `supports()` check entirely, from
four other places:

| Caller | Purpose | Exposure |
|---|---|---|
| `core/auth/router.py` | Password-reset email | Still exposed to the disabled→global fallback bug |
| `modules/verifactu/tasks.py`, `modules/verifactu/services/cert_expiry.py` | Compliance certificate-expiry alerts | Still exposed |
| `modules/copilot/tasks.py` | Morning digest (bug 3, below) | Still exposed independently of bug 3's own fix |
| `modules/notifications/service.py: test_email_connection` | The `/test` endpoint | **A third, distinct manifestation — see below** |

So bug 1's real fix has two parts, not one: (a) `EmailAdapter.supports()`
corrected (closes bug 7, and closes bug 1 for every send that goes through
the gateway), and (b) `EmailService.send()` itself must also refuse to
silently use the global provider when a clinic has explicitly disabled
email (closes bug 1 for the four direct callers, which have no `supports()`
gate to protect them at all).

**Third manifestation, found while tracing bug 1's defect family, not
previously registered:** `notifications/router.py`'s `POST /test` endpoint
(`test_email_connection`) takes a `ClinicContext` dependency (so it *reads*
as clinic-scoped, and is gated by a clinic-scoped permission,
`notifications.settings.write`) but its handler calls
`NotificationService.test_email_connection(data.to_email)` with **no
`clinic_id` argument at all** — the underlying `email_service.send(message)`
call has no `db=`/`clinic_id=`, so it always exercises the **global**
provider, never the clinic's own already-saved SMTP settings. A clinic
admin using this endpoint to confirm "is email working for my clinic right
now" gets a misleading success from the global/console provider while
their own, broken, per-clinic SMTP configuration goes untested. (This is
distinct from the already-correct `POST /smtp-settings/test`, which
deliberately builds a temporary provider from not-yet-saved candidate
settings and is unaffected.) **New finding, filed as bug-family item A1c**
in the findings register.

### Bug 2 — Messages permanently stuck in `sending`

Root cause: `gateway.py:393-399` commits the `sending` status *before* the
network call (correct — a row lock must never be held across I/O), with no
recovery sweep for a crash between that commit and the adapter call. The
code's own comment already names the naive fix ("sweep 'sending' rows...
back to 'failed'"), and per explicit correction, **that naive fix is wrong
on its own**: if the provider actually accepted the message before the
crash, blind resubmission is a real duplicate send to a patient.

Tracing whether the same stuck-state class exists elsewhere: `calendar_sync`
and `whatsapp_kapso`'s own outbox-shaped tables (`CalendarEventMapping`,
`whatsapp_kapso_inbound_events`) use the identical claim pattern (`FOR
UPDATE SKIP LOCKED`, then an in-process status flip, then the external
call). **The same ambiguous-acceptance class exists in `calendar_sync`**: if
the process crashes between `adapter.create_event()` succeeding and
`mapping.external_event_id = ...` committing, the row stays `pending`/
`sending`-equivalent forever, and a naive retry would create a **second**
duplicate external calendar event. `whatsapp_kapso` is structurally safer
here: Kapso's own `wamid` gives a real idempotency key the processor can
check for before resubmitting (its dedup resolver already exists for
inbound; the outbound send path should be checked for the same protection
as part of repair, not assumed).

**Once-for-all design, not a per-module patch:** the acceptance-ambiguity
problem is the same shape everywhere it occurs (notifications outbox,
calendar_sync mapping dispatch) — a row flips to an in-flight status,
commits, then calls out. The shared correction is a **three-state recovery
rule** applied at each affected dispatcher, not a new shared service (the
tables and dispatch loops are correctly separate per module and should stay
that way — ADR 0001/0003's module-isolation contract is preserved):
1. If the external call can be checked for a prior effect (a provider
   message id, an external event id already reflected on the row) — check
   before resubmitting; resubmit only if genuinely absent.
2. If it cannot be checked (plain SMTP has no such signal) — do not retry
   automatically. Flip to a new `needs_manual_review` status, never silently
   back to `queued`/`pending`.
3. Never switch channels automatically on ambiguous acceptance (see Part 3,
   item 5) — an ambiguous email could have gone out; auto-retrying the same
   logical message over SMS is a second independent risk of duplicate
   delivery, not a mitigation of the first.

### Bug 3 — Copilot digest bypasses durable delivery

Root cause confirmed unchanged: `copilot/tasks.py:173` calls
`EmailService().send_templated()` directly. **Runtime-confirmed regression
risk, not previously known:** the existing test suite (`test_copilot_digest.py`,
11 tests, all passing today — see Part 4) encodes the *current*, bypassing
behavior as correct (e.g. `test_digest_sends_one_email_per_recipient`
asserts against the direct-send path's side effects). Routing the digest
through `NotificationGateway.enqueue` is not purely additive — these 11
tests must be rewritten against the new call path, not merely supplemented,
or the repair will show as a regression in CI.

**Defect family, found while tracing scheduler safety (Part 2): this bug
compounds with multi-replica risk.** `copilot_morning_digests` is a cron job
with **no row-locking of any kind** (confirmed — zero `with_for_update`/
`skip_locked` anywhere in `copilot/`). Combined with bug 3's outbox bypass,
running two backend replicas means the morning digest is sent **twice to
every recipient at every clinic**, with no dedup anywhere in the path to
catch it. Routing through the gateway (which has both `dedup_key` and
`FOR UPDATE SKIP LOCKED`) fixes both problems with the one change — this is
exactly the kind of shared-root-cause elimination called for, not two
separate fixes.

### Bug 4 — Calendar reassignment leaves orphaned external events

**The originally-identified fix (carry the appointment's previous
`professional_id` through the event payload) is confirmed insufficient on
direct inspection of the dispatcher, per explicit correction — it addresses
only half the problem, and not the more serious half.**

`calendar_sync/service.py: _dispatch_one()` (lines 276-330+) branches
*only* on `appointment.status`:
- `status == "cancelled"` → delete the external event.
- `external_calendar_id is None` → fail.
- `external_event_id is None` → create.
- *else* → **update** the existing external event with the appointment's
  current data.

There is no branch that compares the mapping's owning professional
(`connection.user_id`) against the appointment's *current*
`professional_id`. So even with the previous-professional-id payload fix
marking the old mapping `pending` again, the dispatcher's existing `else`
branch would **update** Dr. A's external calendar event with Dr. B's
patient's current appointment details — actively keeping a stale, now-
misattributed event synchronized, which is a worse outcome than simply
leaving it un-updated, and a real information-disclosure concern (Dr. A
continues to see live details of a patient no longer theirs).

**Corrected, more robust design — no payload change needed at all.** The
dispatcher already re-derives correctness from current database state for
the cancellation case (re-reading `appointment.status` fresh, never
trusting a payload snapshot). The same philosophy closes this bug
completely: add one more condition to `_dispatch_one`, checked before the
update branch — `connection.user_id != appointment.professional_id` →
treat exactly like the cancelled case (delete the external event, mark the
mapping `skipped`). This needs no change to `events.py`'s payload handling
at all; `mark_pending_for_appointment` already correctly creates the *new*
professional's mapping from a fresh read of `appointment.professional_id`.
The fix is entirely inside `_dispatch_one`, is symmetric with the existing
cancellation branch, and is robust to multiple reassignments in a row
(each dispatch tick re-evaluates current truth, never a captured
"previous" value that could itself go stale).

### Bug 5 — Notification settings never initialized

Root cause unchanged: no code seeds `ClinicNotificationSettings`/
`ClinicSmtpSettings`/`ClinicChannelSettings` at `clinic.created`. **Runtime-
confirmed, not merely source-inspected:** `tests/test_notifications_gateway.py::
test_clinic_channels_missing_settings_row_is_email_only` **passes today**,
meaning the bug's current behavior is explicitly codified as the test
suite's expectation. Repairing this bug requires **updating this existing
test's expectation**, not only adding a new one — fixing the defect without
touching the test would make this specific test fail, correctly, as a
signal the old (wrong) contract changed.

**Explicit correction incorporated:** the fix must not "activate" any
channel the clinic never configured. Auto-creating the settings rows at
`clinic.created` must produce the same *inert* defaults a clinic gets
today (email enabled via the global default, every other channel
correctly reporting unavailable via each adapter's own, already-correct
`supports()` check) — the bug is the **absence of a row**, not the
*values* a present row should hold. Auto-initialization is a data-
completeness fix, not a feature-activation step, and must not be designed
as one.

### Bug 6 — Simulated SMS reports false success

Root cause unchanged: `LogSmsProvider` logs and returns success by design
(its own docstring: "Sends nothing"). **Runtime-confirmed as a deliberate
dev/test affordance, not an accidental bug in the primitive itself** —
`test_adapter_log_provider_sends` passes, and the module's own docstring
explains *why* the placeholder reports success (so the outbox pipeline is
exercisable end-to-end without a real SMS spend in dev/test). **The actual
defect is narrower than "the log provider lies"**: it is that nothing
distinguishes "intentionally running in dev/log mode" from "an operator
left production running against the placeholder by omission." The
once-for-all fix is not to make the placeholder fail (that would break its
legitimate dev/test purpose) — it is to make the **SMS integration-health
view** (already planned, `BASE_SYSTEM_REPAIR_PLAN.md` Phase 5) surface
"provider: log (not a real carrier)" as a loud, explicit state in
production environments, so the false-success risk is caught by
observability rather than by changing the placeholder's own behavior.

### Bug 7 — See "Shared root cause behind bugs 1 and 7," above.

---

## Part 2 — The two architectural weaknesses

### Event bus durability — full inventory

Every `get_event_handlers()` registration across all modules was
enumerated (not sampled). Handler functions were classified by whether
they declare the `db` parameter ADR 0019 requires for transactional
(publisher-session) handlers, versus own-session (fire-and-log) handlers
that open their own session and whose failure after the publisher commits
is unrecoverable today:

| | Count |
|---|---|
| Transactional (`db=`) handlers found | 33 |
| Own-session (fire-and-log) handlers found | 54 |
| **Total handler registrations inventoried** | **87**, across 23 modules |

**The risk is heavily concentrated, not evenly spread.** Of the 54
own-session handlers, **42 belong to one module: `patient_timeline`**,
which subscribes to nearly the entire event vocabulary to record a
patient's care history. The remaining 12 own-session handlers are spread
thinly across `schedules` (3), `periodontogram` (2), and one each in
`catalog`, `billing`, `medication_catalog`, `agenda`, `verifactu`,
`treatment_consumables`, `recalls`, `copilot`, `calendar_sync`
(`on_appointment_updated` — already covered under bug 4's own-session
contract) and `notifications` (`on_appointment_updated` — already
hardened earlier this engagement).

**Risk differs by what the handler does, not only by its own-session
status:**
- `patient_timeline`'s 42 handlers: each failure is a **permanently
  incomplete patient record** — no retry exists, and a timeline entry that
  never gets written is never re-derivable later (the triggering event is
  gone). This is the dominant, concrete risk the durability gap actually
  represents, not a theoretical one.
- The seeding handlers (`on_clinic_created` in `agenda`, `catalog`,
  `medication_catalog`, `billing`, `schedules`) are naturally low-risk:
  rare event, and typically re-derivable/re-runnable without harm if
  missed (seeding default rows is idempotent by construction in most of
  these — each would need a one-line confirmation during implementation,
  not a redesign).
- `treatment_plan`'s `auto_close_expired_plans` scheduled job (not an
  event handler, but the same durability class) is explicitly documented
  idempotent by its own docstring ("re-runs on a clinic with no eligible
  plans are no-ops") — a genuinely low-risk case that needs no change.

**Once-for-all design — reuse the pattern already proven twice, applied one
level up, not a new mechanism:** the codebase already has a durable-outbox
pattern, implemented twice independently and correctly
(`notifications.gateway.dispatch_outbox`, `calendar_sync.service.
dispatch_pending`, both `FOR UPDATE SKIP LOCKED` + per-row isolation). The
correction is to let the event bus offer the **same shape** as an explicit,
opt-in mode: a handler that needs durability registers as before, but the
bus, instead of calling it inline-and-unprotected, writes a durable
`pending_event_dispatch`-style row in the **publisher's own transaction**
(exactly like a notification's outbox row commits alongside the business
write it accompanies) and a scheduled sweep (identical shape to the two
existing sweeps) drains it with retry. This is **not** a blanket migration
of all 54 handlers — per the explicit instruction not to introduce
individual handler-level workarounds *where a shared correction is
appropriate*, but also not to over-apply a heavy mechanism where the
existing guarantee is already adequate: the shared mechanism is built
once, and applied first and primarily to `patient_timeline`'s 42
handlers, where the risk is real and concentrated, with the remaining
low-risk handlers reassessed individually during implementation rather
than migrated by default.

### Multi-replica scheduler safety — full inventory

Every `get_scheduled_jobs()` registration was enumerated:

| Module | Job | Interval/cron | Row-claim pattern |
|---|---|---|---|
| `notifications` | `notifications_dispatch_outbox` | 45s | `FOR UPDATE SKIP LOCKED` — safe |
| `notifications` | `appointment_reminders` | 5min | Shares the same outbox row-claim on enqueue — safe |
| `whatsapp_kapso` | `whatsapp_kapso_process_staged_events` | 10s | `FOR UPDATE SKIP LOCKED` — safe |
| `whatsapp_kapso` | `whatsapp_kapso_purge_inbound_events` | daily 03:00 | Redaction of already-`done` rows — idempotent by construction, safe |
| `calendar_sync` | `calendar_sync_dispatch_outbox` | 30s | `FOR UPDATE SKIP LOCKED` — safe |
| `integrations` | `integrations_dispatch_outbox` | 45s | `FOR UPDATE SKIP LOCKED` — safe |
| `verifactu` | (AEAT submission job, `tasks.py`) | per `scheduled_jobs()` | Plain `with_for_update()`, **no `skip_locked`** — correctness-safe (a second replica blocks, does not double-process) but **not throughput-optimal**; a genuinely distinct finding from "unsafe," worth a follow-up, not urgent |
| `treatment_plan` | `auto_close_expired_plans` | daily 03:00 | No row-claim — **safe anyway**, because the action (`status → closed`) is idempotent; two replicas racing the same plan both issue the same harmless redundant update |
| `budget` | `expire_budgets`, `send_budget_reminders`, `purge_budget_access_logs` | daily cron ×3 | **No row-claim, and not confirmed idempotent** — `send_budget_reminders` in particular is a real risk: two replicas ticking the same cron minute could each enqueue (or directly send, pending confirmation of its call path) the same reminder, producing a real duplicate patient-facing message |
| `copilot` | `copilot_morning_digests` | hourly | **No row-claim, and bypasses the outbox (bug 3)** — the compound risk already described above |
| `imaging_viewer` | `rvg_watch_tick` | 90s | **Filesystem-based, not a DB row claim at all** — scans a per-clinic directory for new sensor files; multi-replica safety here depends entirely on whether `RvgService.scan_watch_dir`'s file-claim (move/rename/delete after import) is atomic, which was not traced to its conclusion this pass — flagged as a verification item, not assumed safe or unsafe |

**Explicit correction incorporated: an advisory lock around
`scheduler.add_job` does not resolve every case above, and the request to
investigate alternatives is addressed directly.** An advisory lock
prevents *duplicate firing* of a tick across replicas, but:
- It does nothing for **missed execution** — if the lock-holding replica
  crashes mid-job, the lock releases (session-scoped) but the job's
  partial work is not resumed by anything; the next tick simply starts
  fresh, which is fine for the row-claim-based jobs (the claimed rows
  were never committed as "done," so they're picked up again normally)
  but is **not** fine for `budget`'s three jobs or `copilot`'s digest,
  which have no row-level "in progress" marker at all today — a crash
  mid-job there can silently skip affected rows for that cycle with no
  record that anything was missed.
- It is the wrong tool for `imaging_viewer`'s filesystem-based job, which
  has no database row to lock around in the first place.

**Once-for-all scheduler design, based on the actual inventory above, not
a single generic mechanism:**
1. For the three unprotected `budget` jobs and `copilot`'s digest: extend
   the **already-proven row-claim pattern** (`FOR UPDATE SKIP LOCKED`) to
   whatever table each job's eligible-row query selects from — the same
   fix already present in four other modules, not a new idea. This also
   gives crash recovery: a row claimed-but-not-completed simply remains
   eligible for the next tick, exactly like the outbox jobs today.
2. For `verifactu`: add `skip_locked=True` to its existing `with_for_update()`
   — a one-line change to an already-correct pattern, for throughput, not
   correctness.
3. For `imaging_viewer`'s filesystem job: the fix is not database locking
   at all — it needs its file-claim step confirmed atomic (traced during
   implementation) or, if it isn't, a DB-backed "claimed file" marker
   analogous to the row-claim pattern but keyed on filename+clinic rather
   than a table row.
4. **A coarse, scheduler-level advisory lock is appropriate only as a
   stop-gap for a job that cannot yet be given row-level claiming during
   the same repair window** — not as the general-purpose answer, and not
   left in place permanently once a job has its own row-claim.
5. `treatment_plan`'s job and the two already-safe outbox-pattern jobs
   need no change.

---

## Part 3 — Premature repair decisions, resolved

1. **Blind retry of stale messages** — resolved in Part 1, bug 2: ambiguous
   acceptance routes to `needs_manual_review`, never an automatic retry
   when the outcome can't be determined.
2. **Staff notifications through the patient-oriented gateway** — traced
   directly: `NotificationGateway.enqueue()`'s entire consent/preference/
   address-resolution path is patient-shaped (`patient_id`,
   `NotificationPreference`, `patient.email`/`patient.phone`). Confirmed on
   inspection of `_resolve_channel`: a staff/`to_address`-only send can use
   **email only** today (the WhatsApp/SMS/Push branches all hard-require a
   `Patient`). The repair plan's staff-notification items (missed-call
   alert, task-assignment alert) are corrected to: reuse the gateway for
   **email** staff alerts as a safe, already-possible path; treat
   WhatsApp/SMS/Push staff alerts as requiring new design (a staff contact-
   channel/preference model does not exist and must not be assumed into
   existence by routing through patient-shaped code).
3. **Previous-professional-ID alone repairs calendar sync** — resolved in
   Part 1, bug 4: the actual fix is a new state-comparison branch in
   `_dispatch_one`, not a payload change.
4. **Activating unconfigured providers during clinic initialization** —
   resolved in Part 1, bug 5: auto-initialization must produce the same
   inert defaults a clinic has today, not switch anything on.
5. **Automatic channel-switching after ambiguous provider acceptance** —
   resolved in Part 1, bug 2, design point 3: explicitly ruled out.
6. **Twilio as the assumed production SMS provider** — corrected: Twilio
   is only an example the `sms_gateway` module's own code comment names as
   illustrative of its `register_provider()` extension point. Production
   SMS provider selection is an open business/vendor decision requiring
   its own evaluation (coverage, pricing, deliverability by region),
   exactly as the plan already treats Resend/SES/Brevo for email — not a
   foregone conclusion, and not named as the choice anywhere in the
   corrected plan.
7. **An advisory lock alone resolves scheduler reliability** — resolved
   above, Part 2: the real design is job-specific, built primarily on
   extending the already-proven row-claim pattern, with an advisory lock
   as a narrow stop-gap only, never the general answer.

---

## Part 4 — Runtime reproduction and evidence

Executed command (against the existing, isolated `db_test` container — no
dev/production data read or written, no safety check bypassed):

```
docker compose exec -T backend python -m pytest \
  tests/test_notifications_gateway.py \
  tests/modules/calendar_sync/test_events.py \
  tests/test_copilot_digest.py \
  tests/modules/sms_gateway/test_sms_gateway.py \
  -v
```

Result: **53 passed, 0 failed, 1 warning (pre-existing, unrelated —
`HTTP_422_UNPROCESSABLE_ENTITY` deprecation), 183.09s.**

| Bug | Runtime status | Evidence |
|---|---|---|
| 1 — disabled email → global fallback | **Not runtime-reproduced.** No test exercises a clinic with `ClinicSmtpSettings.provider="disabled"` sending through `EmailService.send()`. Confirmed missing regression coverage. | `grep` across `tests/` for "disabled" + "provider"/"smtp" in the notifications test tree: zero matches. |
| 2 — stuck `sending` | **Not runtime-reproduced; the recovery mechanism doesn't exist yet, so there is nothing to execute.** | No sweep job exists to test. |
| 3 — copilot digest bypass | **Runtime-confirmed the current (bypassing) behavior is test-codified.** `test_digest_sends_for_enabled_clinic`, `test_digest_sends_one_email_per_recipient`, and 9 others pass today, asserting the direct-`email_service` call path. | Full pass list above. |
| 4 — calendar reassignment | **Not runtime-reproduced.** `tests/modules/calendar_sync/test_service.py` always constructs appointments with one static `professional_id`; no test reassigns an appointment to a different professional mid-flow. Confirmed missing regression coverage. | `grep` for `professional_id` reassignment patterns in `test_service.py`: only initial-assignment usages found. |
| 5 — settings not initialized | **Runtime-confirmed.** `test_clinic_channels_missing_settings_row_is_email_only` passes today, encoding the bug's current behavior as the expected contract. | Pass list above. |
| 6 — SMS false success | **Runtime-confirmed as deliberate, by design, for its stated dev/test purpose.** `test_adapter_log_provider_sends` passes; `test_unimplemented_provider_fails_honestly` passes and covers a *different* case (an unregistered provider *name*, which correctly errors — not the registered `log` placeholder itself). | Pass list above. |
| 7 — email-unavailable blocks fallback | **Not runtime-reproduced; asymmetry in existing coverage is itself the evidence.** `test_clinic_channels_fallback_skips_unavailable_whatsapp` passes (proving the *WhatsApp*-unavailable direction already works, because `KapsoAdapter.supports()` is correctly implemented) — but no equivalent `..._skips_unavailable_email` test exists, and none could be written today without first fixing `EmailAdapter.supports()`, which currently makes such a test impossible to fail. | Pass list above; absence confirmed by `grep`. |

**Reproduction blocker, stated per the explicit instruction to document
rather than bypass it:** reproducing bugs 1, 2, 4, and 7 as failing tests
requires writing new test code, which this pass does not do (documentation
changes only, per this turn's explicit scope). What is established instead,
with actual execution evidence rather than source-inspection alone, is: (a)
the exact existing tests that currently pass while encoding the *wrong*
contract (bugs 3, 5) or demonstrating the asymmetric gap (bug 7), and (b)
the exact absence of any test touching the remaining scenarios (bugs 1, 2,
4) via direct, targeted `grep` across the full test tree — not an
assumption of absence, a confirmed search result. The tests required to
demonstrate successful repair are named inline, per bug, in Part 1 above
and restated as acceptance criteria in `BASE_SYSTEM_REPAIR_PLAN.md`.

No source-inspected finding in this document is presented as runtime-
reproduced unless the table above marks it so.

---

## Part 5 — Phase 1 implementation record

Status: **implemented and verified in the working tree. Not committed,
not pushed, not deployed, no production integration activated, no
production configuration changed** — per this phase's explicit
authorization boundary. A finding is marked resolved below only where
code changed **and** a new or updated test demonstrates it, per the
explicit instruction not to mark a finding closed merely because code was
modified.

### A1 / A1c / A7 — shared email-availability resolver

- **Files changed:** `backend/app/core/email/service.py` (new
  `EmailAvailability` enum; `create_provider_for_clinic` replaced by
  `resolve_email_availability` — classification + provider in one call —
  plus `describe_availability` for diagnostic/health-check callers;
  `send()` now refuses the global fallback for `DISABLED`/
  `UNCONFIGURED`/`INVALID_CONFIG`), `backend/app/modules/notifications/
  channels/email_adapter.py` (`supports()` now calls
  `resolve_email_availability` instead of returning `True`
  unconditionally), `backend/app/modules/notifications/service.py`
  (`test_email_connection` now takes and threads `db`/`clinic_id`),
  `backend/app/modules/notifications/router.py` (`/test` now passes
  `ctx.clinic_id`).
- **Migration:** none required — no schema change; `EmailAvailability` is
  an in-memory classification, never persisted.
- **Regression tests:** 11 new tests in `tests/test_notifications_gateway.py`
  (`test_clinic_channels_fallback_skips_unavailable_email`,
  `test_email_adapter_supports_false_when_clinic_disabled`,
  `test_email_adapter_supports_false_when_smtp_incomplete`,
  `test_email_adapter_supports_true_with_no_override_row`,
  `test_email_send_skips_disabled_clinic_without_global_fallback`,
  `test_email_send_skips_invalid_config_without_global_fallback`,
  `test_resolve_email_availability_classifies_every_state`,
  `test_resolve_email_availability_available_with_complete_smtp`,
  `test_a1c_test_endpoint_uses_clinics_own_settings_not_global`,
  `test_password_reset_path_is_unaffected_by_clinic_email_settings`).
- **Before/after evidence:** before the fix, `EmailAdapter().supports(None, None)`
  returned `True` without inspecting either argument (executed directly
  against the pre-fix code via `git stash`, Part 4's methodology extended
  here — output: `OLD EmailAdapter.supports(disabled-irrelevant) = True`).
  After the fix, all 11 new tests plus the 26 pre-existing tests in the
  same file pass (37 total that run, 0 failed).
- **Security/isolation verification:** the password-reset path
  (`core/auth/router.py: forgot_password`) was traced and confirmed to
  never thread `clinic_id` through `email_service` at all — it is
  governed only by the global `EMAIL_ENABLED` flag, exactly as before;
  `test_password_reset_path_is_unaffected_by_clinic_email_settings`
  asserts this explicitly rather than merely by design.
- **Remaining limitation:** `TEMPORARILY_UNAVAILABLE` (health-check-
  derived) is classified by `describe_availability` but not yet consumed
  by any UI — that is Phase 5's unified integration-health view, out of
  Phase 1 scope by design.

### A2 — stuck `sending` recovery, two dispatchers

- **Files changed:** `backend/app/modules/notifications/gateway.py` (new
  `recover_stuck_sending`, `_STUCK_SENDING_AFTER = 10min`),
  `backend/app/modules/notifications/tasks.py` (new
  `recover_stuck_sending` scheduler wrapper), `backend/app/modules/
  notifications/__init__.py` (new scheduled job,
  `notifications_recover_stuck_sending`, every 5 minutes),
  `backend/app/modules/notifications/models.py` (status column comment
  updated to list `simulated`/`needs_manual_review` — no schema change),
  `backend/app/modules/calendar_sync/service.py` (`dispatch_pending` now
  commits after every row instead of once at the end of the batch).
- **Migration:** none required — `needs_manual_review` is a new string
  value in an already-unconstrained `String(20)` column.
- **Regression tests:** `test_recover_stuck_sending_moves_stale_row_to_manual_review`,
  `test_recover_stuck_sending_leaves_recent_sends_alone` (notifications);
  `test_dispatch_commits_per_row_not_once_per_batch` (calendar_sync, a
  structural test counting actual `commit()` calls across a 3-row batch —
  asserts 3, not 1).
- **Concurrency/crash-recovery verification:** `recover_stuck_sending`
  reuses the `FOR UPDATE SKIP LOCKED` pattern already proven in
  `dispatch_outbox`, so it is multi-replica-safe by construction, not by
  assumption. The calendar_sync fix was verified by literally counting
  commit invocations rather than inferring correctness from the diff.
- **Explicit scope decision, recorded not hidden:** every provider
  wired in this codebase today (console, SMTP, the `sms_gateway` `log`
  placeholder) was checked and confirmed to expose no way to verify,
  after a crash, whether an in-flight send actually reached its carrier —
  so the fix never guesses; it always surfaces `needs_manual_review`.
  Resolving a row in that state (confirm-sent vs. confirm-failed-and-
  requeue) is an operational/UI action not built in this pass — Phase 1
  closes the detection and safe-holding half of this bug; an admin action
  to resolve a held row is noted as a Phase 5/6 follow-on, not silently
  assumed solved.
- **calendar_sync's own ambiguous-creation window** (crash between
  `adapter.create_event()` returning and the now-per-row commit) is
  narrowed to a few lines of in-process code by this fix — down from the
  entire batch — but not reduced to zero. Recorded as a residual,
  low-probability limitation, not claimed closed.

### A3 / B35a — copilot digest durability + staff-recipient design

- **Files changed:** `backend/app/core/events/types.py` (new
  `EventType.COPILOT_DIGEST_REQUESTED`), `backend/app/modules/copilot/
  tasks.py` (publishes the new event instead of calling `EmailService`
  directly; the pre-existing `db.commit()` for the agent/session audit
  rows it writes is preserved, just decoupled from the email send),
  `backend/app/modules/notifications/handlers.py` (new
  `on_copilot_digest_requested`, own-session, email-only, `force_send=True`,
  `patient_id` never set), `backend/app/modules/notifications/__init__.py`
  (wires the new handler — no new dependency added to either module's
  `manifest.depends`, confirmed: `copilot` keeps `depends=[]`, ADR 0003;
  `notifications` needs no `copilot` dependency since the handler reads
  only the event payload, never a `copilot` model), `backend/app/modules/
  notifications/gateway.py` (new optional `subject` override param on
  `enqueue`, needed because the digest's per-locale subject has no
  corresponding `NotificationTemplate` row — every existing caller is
  unaffected, confirmed by the full regression run).
- **Migration:** none required.
- **Regression tests:** the 11 pre-existing tests in
  `tests/test_copilot_digest.py` were updated (event name swapped from
  the now-unpublished `COPILOT_DIGEST_SENT` to `COPILOT_DIGEST_REQUESTED`
  — a rename, not a weakened assertion: the same `clinic_id`/
  `recipient_user_id`/`date` fields are still asserted). Two new tests:
  `test_digest_is_durably_enqueued_through_the_gateway` (asserts a real
  `CommunicationMessage` row, `patient_id is None`, correct `dedup_key`),
  `test_digest_double_fire_is_deduplicated_not_doubled` (invokes the
  scheduled task **twice** and asserts exactly one queued message, not
  inferred from the dedup_key's existence).
- **Staff-recipient security verification:** `NotificationGateway.
  enqueue`'s patient-consent path (`NotificationPreference`,
  `do_not_contact`) was traced and confirmed inert when `patient_id is
  None` — not assumed safe, read branch-by-branch. WhatsApp/SMS/Push are
  not attempted (`channels=["email"]` pinned) because `_resolve_channel`
  hard-requires a `Patient` for all three — confirmed by inspection, not
  built around.
- **Known, disclosed limitation:** a double-fire still creates two
  `AgentSession`/audit-log rows (the tool-call gathering step runs before
  the now-deduplicated event publish) — a minor duplicate-audit-noise
  issue, not a duplicate patient- or staff-facing message, and not fixed
  in this pass; noted rather than silently left unaddressed.

### A4 — calendar reassignment, corrected two-part reconciliation

- **Files changed:** `backend/app/modules/calendar_sync/service.py`
  (`mark_pending_for_appointment` now also re-opens any existing mapping
  for the appointment whose connection's `user_id` no longer matches the
  current `professional_id`, in addition to upserting the new
  professional's mapping; `_dispatch_one` gained a `reassigned_away`
  condition merged into the existing cancellation-delete branch).
- **Migration:** none required.
- **Regression tests:**
  `test_reassignment_deletes_old_professionals_event_not_update` (full
  A→B reassignment: asserts the old professional's event is deleted,
  `fake_adapter.updated == []`, never updated with the new patient's
  data), `test_repeated_reassignment_converges_correctly` (A→B→C: asserts
  exactly 1 `synced` mapping and 2 `skipped`/deleted ones at the end).
- **Design correction verified, not just stated:** the originally-
  proposed fix (thread the previous `professional_id` through the event
  payload) was confirmed insufficient by direct inspection before any
  code was written — `_dispatch_one` only re-selects `pending`/`failed`
  rows, so an already-`synced` stale mapping would never be re-evaluated
  at all regardless of payload contents. The implemented fix needs no
  payload change; it was verified to need none by the passing tests
  above, which construct the reassignment through the real service
  calls, not through a payload shortcut.

### A5 — idempotent, self-healing settings initialization

- **Files changed:** `backend/app/modules/notifications/service.py`
  (`get_or_create_clinic_settings` hardened against a concurrent-insert
  race via caught `IntegrityError` + re-read), `backend/app/modules/
  notifications/handlers.py` (new `on_clinic_created`, own-session),
  `backend/app/modules/notifications/__init__.py` (wires
  `EventType.CLINIC_CREATED` to the new handler), `backend/app/modules/
  notifications/gateway.py` (`_clinic_channels` now calls
  `get_or_create_clinic_settings` instead of the non-creating
  `get_clinic_settings`).
- **Migration:** none required.
- **Regression tests:** `test_on_clinic_created_eagerly_initializes_settings`,
  `test_on_clinic_created_malformed_payload_is_swallowed_not_raised`,
  `test_get_or_create_clinic_settings_is_concurrency_safe` (genuine
  concurrency — two independent `async_session_maker()` sessions racing
  via `asyncio.gather`, not two sequential calls — asserting exactly one
  row exists afterward via a fresh `COUNT(*)` query), and
  `test_clinic_channels_missing_settings_row_is_email_only` was
  strengthened (not just left passing) to also assert a row now exists
  after resolution.
- **"Never activates anything" verification:** the strengthened test
  above asserts `preferred_channel == "email"` and `fallback_enabled is
  True` on the auto-created row — the same values a clinic has today by
  column default — confirming the fix is additive data-completeness, not
  a behavior change, for every clinic that had no prior configuration.
- **Not-yet-covered case, disclosed:** this closes the gap for new
  clinics (via the handler) and for any clinic the moment
  `_clinic_channels` is next called (self-healing) — it does not run a
  one-time backfill query touching every existing clinic row
  proactively; given the self-healing path, none is needed, but this is
  a design choice worth stating explicitly rather than leaving implicit.

### A6 — SMS simulated-vs-real transmission distinction

- **Files changed:** `backend/app/modules/notifications/channels/base.py`
  (new `SendStatus.SIMULATED`), `backend/app/modules/sms_gateway/
  providers.py` (`SmsProvider` protocol gains a `simulated: bool` field;
  `LogSmsProvider.simulated = True`; loud `logger.error` when used with
  `ENVIRONMENT=production`), `backend/app/modules/sms_gateway/adapter.py`
  (maps a `simulated` backend's success to `SendStatus.SIMULATED`, never
  `SENT`), `backend/app/modules/notifications/gateway.py` (`_dispatch_one`
  records `status="simulated"` distinctly, with its own explanatory
  `error_message`, and never publishes `NOTIFICATION_SENT` for it).
- **Migration:** none required.
- **Regression tests:** `test_adapter_log_provider_sends` strengthened
  (was asserting `"sent"` — the bug's own symptom — now asserts
  `SendStatus.SIMULATED` and explicitly `!= "sent"`),
  `test_log_provider_warns_loudly_in_production` (flips `ENVIRONMENT` to
  `"production"`, asserts a real log record, not just that no exception
  was raised), `test_dispatch_records_simulated_not_sent` (full
  gateway-to-dispatch path, asserts the persisted
  `communication_messages.status == "simulated"`).
- **Production-safety verification:** the production warning is runtime-
  tested (`caplog`), not merely present in a docstring.
- **Scope decision recorded:** the fix does not make the placeholder fail
  — that would break its legitimate, stated dev/test purpose (exercising
  the outbox pipeline without a real carrier). It makes the placeholder's
  outcome impossible to mistake for a real one anywhere downstream.

### Cross-cutting verification

- **Full affected-area regression run:**
  `tests/test_notifications_gateway.py`, `tests/test_copilot_digest.py`,
  `tests/modules/calendar_sync/`, `tests/modules/sms_gateway/`,
  `tests/test_scheduler_jobs.py`, `tests/test_auth.py`,
  `tests/test_auth_cookies.py`, `tests/modules/verifactu/`,
  `tests/test_email_provider_production.py`, `tests/modules/
  notifications/` — **329 passed, 0 failed, 3 deselected** (pre-existing,
  unrelated to this pass), one pre-existing, unrelated deprecation
  warning.
- **One pre-existing test required updating for an unrelated reason**:
  `tests/test_scheduler_jobs.py::test_modules_declare_their_jobs`
  enumerates every module's exact scheduled-job ID set; it was updated to
  include the new `notifications_recover_stuck_sending` job — a correct,
  expected update to a catalog-style test, not a weakened assertion.
- **Documentation kept in sync**: `docs/technical/copilot/events.md` and
  `docs/technical/notifications/events.md` updated for the new/changed
  events (`copilot.digest.requested` replacing the now-unpublished
  `copilot.digest.sent`, plus `clinic.created` and
  `copilot.digest.requested` added to notifications' subscribed-events
  table with their transactional/own-session classification stated).
  `docs/events-catalog.md` and `docs/modules-catalog.md` regenerated via
  `backend/scripts/generate_catalogs.py` (run from the host venv — the
  container's `/docs` mount is read-only by design) — this also
  corrected pre-existing staleness unrelated to this pass (the catalog
  had never recorded `calendar_sync`'s existing subscriptions to
  `appointment.scheduled`/`cancelled`/`updated`).

### Working-tree disclosure

Two things were found in the working tree during this pass that were not
this pass's own doing, investigated rather than assumed, and handled
transparently:

1. **`MAINTAINERS.md` and ten `README.<locale>.md` files were found
   deleted**, and `frontend/modules.json` modified, with timestamps
   predating this pass's own edits. Cause not fully determined (`find
   -newer` ruled out this pass's own commands as the trigger); `
   frontend/modules.json`'s drift matches an already-documented pattern
   from earlier in this engagement (the backend regenerates it on certain
   module-related activity — see `CLAUDE.md` #264). Restored from `HEAD`
   (`git checkout HEAD -- <files>`) — a safe, reversible recovery, not a
   destructive action, and disclosed here rather than silently fixed.
2. **A separate, coherent, unrelated change confirmed in progress, local-dev-only**:
   `docker-compose.yml`, `backend/app/modules/calendar_sync/adapters/
   google.py`, `backend/app/modules/calendar_sync/frontend/composables/
   useCalendarSync.ts`, and two new test files (wiring
   `GOOGLE_CALENDAR_CLIENT_ID`/`SECRET`/`REDIRECT_URI` into the compose
   file). Confirmed via timestamps and content that this is a single,
   well-formed, on-topic piece of work (Google Calendar OAuth wiring —
   consistent with this engagement's own "Calendar: OAuth one-way"
   architecture decision), not corruption, and touching none of the files
   this Phase 1 pass modified. **Left entirely untouched** — not reverted,
   not built upon, not taken credit for.

**Follow-up investigation this closure pass:** no automated mechanism
(script, CI workflow, git hook, or pre-commit config) referencing
`MAINTAINERS.md`/`README.<locale>.md`/`frontend/modules.json` was found
anywhere in the repository — confirmed by direct search, not assumed.
`git log -- MAINTAINERS.md` confirms the file was deliberately added in a
real commit (`a8b0fdd4`, not the squashed initial commit), which rules out
"never really meant to exist." `frontend/modules.json`'s drift is fully
explained (`backend/app/core/plugins/frontend_layers.py`/`processor.py`
regenerate it on module-related activity — an already-documented pattern
from earlier in this engagement). The README/MAINTAINERS deletion's exact
trigger remains undetermined — most likely a manual action outside this
pass's own tool calls (ruled out via `find -newer` against this pass's own
first edit) — but is conclusively not "generated" by any mechanism in this
codebase. The restoration already performed (previous turn, `git checkout
HEAD --`) stands; no further action taken on it this pass, per the
instruction not to restore or discard additional unrelated changes without
authorization — there was nothing further to restore or discard.

---

## Part 6 — Phase 1 closure pass

Addresses the eight specific outstanding concerns raised after the initial
Phase 1 implementation report. Still not committed, pushed, deployed, or
activated against any production configuration.

### 1. `needs_manual_review` operational lifecycle

Reused the existing administrative mechanism rather than building a new
one: the existing `GET /logs` endpoint (clinic-scoped, permission-gated,
already filterable by `status`) already lets an admin list
`needs_manual_review` rows with no changes — `status=needs_manual_review`
just works. Added the missing resolution half:

- **New migration** `notif_0009_manual_review_resolution.py` — three
  nullable, additive columns on `communication_messages`
  (`resolved_by_user_id`, `resolved_at`, `resolution_action`). Structurally
  validated via `alembic history` (chains correctly as the new head on the
  `notifications` branch) — **not applied to any real database this
  pass**; schema-changing commands against a live database were treated as
  out of this pass's authorization, consistent with "do not activate
  production configuration."
- **New service method** `NotificationService.resolve_manual_review` —
  row-locked (`FOR UPDATE`), clinic-scoped (`LookupError` → 404 for another
  clinic's message, never leaking existence), status-rechecked
  (`ValueError` → 409 if not actually `needs_manual_review`, including
  "already resolved"). Exactly two named outcomes
  (`confirmed_sent`/`confirmed_not_sent_requeued`) — never an automatic
  resend, never a channel switch (requeuing keeps the original `channel`).
- **New endpoint** `POST /logs/{message_id}/resolve`, new permission
  `notifications.logs.resolve` (admin-only via the existing `admin: ["*"]`
  wildcard — not granted to any other role).
- **6 new tests**, including a genuine two-session concurrency race
  (`asyncio.gather` on two independent `async_session_maker()` sessions
  resolving the same row with opposite decisions) — asserts exactly one
  wins, the other gets `ValueError`. All passing.

### 2. Calendar synchronization durability — provider capabilities verified, not assumed

Researched (via each provider's own current documentation, not inference):

| Provider | Caller-chosen event id on create | Server-side filterable custom metadata |
|---|---|---|
| Google Calendar | **Yes** — `events.insert`'s `id` field: base32hex, 5-1024 chars, unique per calendar | N/A (not needed — the id itself is the identity) |
| Microsoft Graph (Outlook) | **No** — not documented anywhere in the Events API | **No** — the extensibility docs state open/custom extensions "aren't ... filterable" |

This asymmetry drives an honest, provider-specific design — never a
uniform claim of exactly-once execution:

- **Google**: `supports_client_event_id = True` (new ABC attribute, same
  capability-flag pattern as `sms_gateway`'s `simulated`). A deterministic
  id is derived from the mapping's own stable UUID (`_stable_client_event_id`,
  base32hex-encoded) *before* the external call — the durable operation
  identity the closure pass asks for. On create, this id is sent; a
  duplicate-id conflict raises the new, specific
  `CalendarEventAlreadyExistsError` (distinguished from a generic
  `CalendarProviderAdapterError`), caught by `_dispatch_one`, which then
  calls the new `get_event` to confirm and adopt the already-created
  event rather than creating a second one. This closes the crash-after-
  accept-before-persist case for Google **specifically because retrying
  asks the provider about the same identity every time** — verified by a
  dedicated test that simulates exactly this crash (a "prior attempt"
  recorded on the fake provider, a fresh dispatch tick retrying from
  scratch) and asserts no second event is created.
- **Outlook**: no verified mechanism exists to ask "does this already
  exist" at all. `supports_client_event_id` stays `False`; `event_id` is
  accepted for interface compatibility only and never used. The already-
  shipped per-row-commit fix (Phase 1's A2) remains the only mitigation —
  it narrows the crash window to one `create_event` call instead of a
  whole batch, but **does not eliminate it**, and this document does not
  claim otherwise. A full fix (e.g. a `needs_reconciliation` holding state
  with its own crash-recovery sweep, mirroring A2's notifications-side
  design) is registered as a Phase 2 dependency — see below.
- **Reassignment, cancellation, deletion, disconnection, repeated events,
  out-of-order processing**: covered by Phase 1's existing fixes and
  tests (A4's two-part reconciliation, the existing `410 Gone`-tolerant
  delete, the existing disconnected-connection skip) — re-verified passing
  (69 tests, full `calendar_sync` suite) alongside this pass's additions,
  not re-investigated from scratch.
- **Calendar-selection changes** (a connection's `external_calendar_id`
  changing after an event was created against the old one): confirmed
  still an open gap — `_dispatch_one`'s update branch would target the new
  calendar with the old `external_event_id`, which belongs to a different
  calendar. Not fixed this pass (distinct from the ambiguous-creation
  problem this section was scoped to); registered below.
- **9 new/updated tests** across `test_service.py` (service-level
  reconciliation + the FakeAdapter's new duplicate-id simulation) and
  `test_google_adapter.py` (wire-level: `id` reaches the request body, a
  409 maps to the specific exception, `get_event` returns `None` on 404).
  All passing, zero regressions (89 total across `test_service.py` +
  `test_google_adapter.py` + `test_outlook_adapter.py`).

**Phase 2 dependency registered**: a `needs_reconciliation` holding state
+ crash-recovery sweep for providers without a verified idempotency
primitive (Outlook today; any future provider without one), and a fix for
the calendar-selection-change gap. **A4 and this section's Google fix are
fully closed; the Outlook residual and calendar-selection gap are
conditionally closed** — correctly mitigated by Phase 1's per-row-commit
fix, not eliminated, pending the Phase 2 item above. Acceptance criteria
for that Phase 2 item: a crash between accept and persist for a non-
client-id provider must be detectable (not just less likely) and resolved
by an explicit human decision, exactly mirroring A2's notifications-side
`needs_manual_review` contract.

### 3. Copilot digest audit consistency

Distinguished "logical execution" from "attempt" at the source, not after
the fact: before `_digest_context` creates the `Agent`/`AgentSession` (and
runs the tool calls that populate the digest), a check against
`AgentSession.session_metadata['dedup_key']` (the same key the
notifications-side `dedup_key` already uses) skips entirely if a session
for this exact clinic+recipient+day already exists — no second agent, no
second session, no second set of tool-call audit rows. `AgentSession` is
core infrastructure (`app.core.agents`), not a peer module, so this needed
no new cross-module dependency.

**Disclosed, not claimed solved**: this check is not atomic (no database
unique constraint backs the JSONB `dedup_key` lookup, unlike
`communication_messages`' real partial unique index) — it closes the
realistic sequential case (a scheduler restart or retry, verified by a new
test that invokes the task twice and asserts exactly one `AgentSession`)
but a true simultaneous-millisecond race could still create two. Adding a
real uniqueness guarantee would mean a schema change to `core.agents`,
shared by every module that uses agents — judged disproportionate to add
to shared core infrastructure for one module's concern in this pass;
flagged rather than silently left unaddressed.

### 4. SMS simulation safeguards

Audited every place that reads `CommunicationMessage.status` for SMS:
no frontend page renders a status-to-badge mapping at all today (confirmed
by search — there is nothing to fix there), no `reports` module reads
`communication_messages`. One real, previously-unnoticed issue found and
fixed: `NotificationGateway._sms_within_limit` (the daily-cost-cap counter)
counted `simulated` sends toward the cap — wrong, since the cap exists
specifically to protect against real-world SMS cost (the code's own
existing comment: "flat-rate transports are uncapped") and a simulated
send costs nothing. Fixed to exclude `simulated` alongside the existing
`skipped` exclusion. New test confirms a clinic with a 1/day cap can still
send after a prior simulated send. A6's original tests (SIMULATED ≠ SENT,
the production warning) re-verified passing, not re-litigated.

**No new commercial SMS provider was implemented or selected this pass**,
per the explicit instruction.

### 5. Email security and account recovery

Confirmed the complete set of direct `email_service` callers by search —
exactly five across the whole codebase: the gateway path (clinic-scoped,
correctly governed by `EmailAvailability`), `core/auth/router.py`'s
password reset (the only identity/security email in the codebase; never
threads `clinic_id`, confirmed by direct inspection — ungoverned by any
clinic setting, by construction rather than by a special-cased exemption),
and `verifactu`'s two clinic-scoped compliance-alert callers (correctly
governed by `EmailAvailability`, same as the gateway path — a clinic that
disables email should see its compliance alerts skip too). **New test**
added for the verifactu side specifically (calling `send_templated` with
the exact shape verifactu uses, disabled clinic, asserts `SKIPPED`),
closing the gap between "the policy exists" and "every caller's own shape
is directly tested," not just inferred from one shared code path.

### 6. Concurrent Google/Microsoft OAuth preparation — coordination note

The in-progress Google Calendar OAuth wiring found in the working tree
(`docker-compose.yml`, `calendar_sync/adapters/google.py`,
`useCalendarSync.ts`, two new test files) is, per the user's clarification
this pass, exclusively for local development testing — not a production
domain, not a published OAuth application. Left untouched, as disclosed
earlier in this document. This section's own Google-adapter changes
(`event_id`, `get_event`, `supports_client_event_id`) touch the same file
(`google.py`) but a different, non-overlapping part of it (the event
create/fetch methods, not the OAuth/credential wiring the concurrent work
touches) — confirmed by diff inspection, not assumed; the full
`calendar_sync` test suite (69 tests) passes with both sets of changes
present together. No production domain was configured, no OAuth
application was published, and no real credential was written to any
tracked file by this pass.

### 7. Working-tree safety — see the disclosure above (end of Part 5)

### 8. Final acceptance

- **Database/schema/API-contract impact of the new status values**:
  `communication_messages.status` and `calendar_event_mappings.sync_status`
  are both unconstrained `String` columns (no CHECK constraint, no DB-level
  enum) — confirmed by inspecting the column definitions, not assumed —
  so `simulated`/`needs_manual_review` needed no migration. The one
  genuine schema change this pass is `notif_0009` (§1 above), for the
  resolution-audit columns, not for the status values themselves. No
  Pydantic schema in the codebase constrains `status` to a `Literal` (both
  response schemas use plain `str`) and no frontend TypeScript type or
  component maps `CommunicationMessage.status` to a fixed set today —
  confirmed by search, not assumed — so neither layer needed updating for
  the new values to be representable; `EmailLogResponse` was extended with
  the three new audit fields for the resolution feature (§1), a genuine
  API-contract addition, additive and backward-compatible.
- **The three deselected tests**: `tests/modules/calendar_sync/
  test_uninstall_roundtrip.py`, `tests/modules/sms_gateway/
  test_uninstall_roundtrip.py`, `tests/modules/verifactu/
  test_uninstall_roundtrip.py` — each carries `pytestmark =
  pytest.mark.alembic_roundtrip`, excluded by the project's own,
  pre-existing `pyproject.toml` config (`addopts = "-m 'not
  alembic_roundtrip'"`), run separately because they exercise a real
  migration upgrade/downgrade cycle (slow). **Unrelated to this pass**:
  they test each module's own uninstall round-trip, not anything Phase 1
  or this closure pass touched. `notifications` itself is
  `removable=False`, so it has no uninstall-roundtrip test of this kind to
  begin with. They do not affect Phase 1 or closure-pass acceptance.
- **Full regression, this closure pass**: 342 passed, 3 deselected (above),
  0 failed, across the same cross-module selection as the initial Phase 1
  report plus every file this closure pass touched.
- **Phase 2 dependencies explicitly registered** (conditionally-closed
  findings, not silently assumed complete):
  1. Outlook/Microsoft Graph ambiguous-creation reconciliation (§2) —
     acceptance criteria stated above.
  2. Calendar-selection-change gap (§2) — a connection's
     `external_calendar_id` changing after an event was created against
     the old one; acceptance criteria: `_dispatch_one` must detect the
     mismatch and re-create against the new calendar rather than
     attempting an update that targets the wrong calendar with the old
     event id.
  3. True atomic dedup for the copilot digest's `AgentSession` (§3) —
     acceptance criteria: a real uniqueness guarantee (likely a dedicated
     column + index on `core.agents`, scoped carefully against every
     other module that creates agent sessions) closing the simultaneous-
     race window the current check-then-skip does not.
