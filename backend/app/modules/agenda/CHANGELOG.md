# Changelog — agenda module

## Unreleased

- feat(GitHub #58): accidental check-in correction. `VALID_TRANSITIONS["checked_in"]` gains
  `"confirmed"` — a receptionist's mis-click, or a mis-scanned QR/NFC/kiosk tap, can now be
  corrected through the existing generic `/transitions` endpoint (`AppointmentService
  .transition`, no new endpoint or permission) instead of being a dead end (previously only
  `in_treatment`/`cancelled` were reachable from `checked_in`). Nothing is deleted or reset —
  the correction is a normal new `AppointmentStatusEvent` row, and the appointment remains
  fully usable afterward (a genuine later arrival can check in again). Frontend:
  `useAppointmentStatus.ts`'s mirrored `VALID_TRANSITIONS`/`NEXT_TRANSITIONS` updated in
  lockstep (parity enforced by `tests/test_state_machine_parity.py`) with a new, non-destructive
  "Undo check-in" quick action.

- feat(GitHub #59): frontend arrival toast. `useAppointments.ts`'s `fetchAppointments` now diffs
  the previous vs. newly-fetched appointment list and toasts anyone viewing an agenda view the
  instant a poll (the existing 30s `AppointmentKanbanView.vue` cycle) notices a transition into
  `checked_in` — relevant to the assigned professional always, or to any receptionist/admin
  regardless of whose patient it is. Pure diff/relevance logic lives in `arrivalAlerts.ts`
  (`detectNewArrivals`/`isArrivalRelevantTo`, unit-tested independently of the composable stack,
  same pattern as `countAppointmentOverlaps.ts`). Deliberately scoped to `fetchAppointments`
  only, not a generic `watch` on the shared `appointments` ref — `transition()`'s own optimistic
  + confirmed updates also reassign that ref, and the actor who just clicked "mark as arrived"
  must not get a redundant toast for their own action; a poll never runs from `transition()`, so
  this is naturally excluded without extra bookkeeping. This is the "smallest compatible
  solution" stopgap, not real push — see `notifications/CHANGELOG.md`'s matching #59 entry for
  why native OS push (the architecturally "real" answer) is backend-ready but not wired to any
  frontend subscribe flow yet, anywhere in this app.

  **Superseded by the staff-push-infra follow-up (same ticket series)**: a staff push-subscribe
  flow now exists (`useStaffPush.ts`, host layer) — `_toastNewArrivals` checks
  `useStaffPush().isSubscribed` and suppresses the toast when this browser has an active
  subscription, since the OS-level push notification already represents the same arrival
  (avoiding the exact "unnecessary duplicate alert for the same event" the ticket calls out).
  The toast remains the fallback for every browser/staff member that hasn't enabled push (most,
  by default — push requires an explicit opt-in).

  Verification found the live waiting-room queue itself
  (`AppointmentKanbanView.vue`'s "waiting" column — longest-wait-first sort, live avg-wait
  counter, 30s polling) already existed and needed no new work; this correction mechanism was
  the one genuine gap in the GitHub #58 finding. See `tests/test_appointment_transitions.py
  ::test_checkin_correction_preserves_history_and_allows_re_arrival`.

- fix(QA-60 agenda): three sites in `service.py` (`create_appointment`, `update_appointment`,
  `assign_cabinet`) caught a slot-conflict `IntegrityError` from `db.flush()` and recovered with
  a plain `await db.rollback()` — a bug of the same class CLAUDE.md's "Optimistic insert-or-
  recover via `begin_nested()`" precedent already fixed in payments/notifications.
  `Session.rollback()` always rolls back the *topmost* transaction, not just the failed flush;
  `assign_cabinet`/`update_appointment`'s own setattr loop are reachable from inside one PUT
  request alongside other field updates, so a bare rollback there discarded that earlier,
  already-flushed work too, not just the rejected change. Each site is now `async with
  db.begin_nested(): <the add()/setattr that's expected to possibly conflict> ; await
  db.flush()` — per that same precedent's own rule, the mutation must happen *inside* the
  block, not before it, or the pre-savepoint autoflush can consume the conflict before any
  SAVEPOINT exists to scope the rollback to (confirmed directly: wrapping only the flush raised
  `PendingRollbackError` instead of the intended `IntegrityError`).

  Found while verifying the QA-60 required-proof scenario ("concurrent booking and failed
  reschedule preserve original slot") had no existing test — it didn't; every prior conflict
  test covered *creation*, never a reschedule into a conflicting slot. New
  `test_failed_reschedule_preserves_the_original_slot`
  (`tests/test_appointment_conflict_constraints.py`) covers it end-to-end over the real HTTP
  path, and incidentally caught this bug via this module's own test fixture (one session shared
  across a test's requests, same shape the production bug's blast radius needs — a `rollback()`
  that only ever sees its own request's fresh transaction in production looks safe until
  something earlier in that same transaction exists to lose). Full regression: 121 agenda tests
  passing.

- fix(GitHub #133, DF-129): `useContrastText.ts` was an independent,
  hand-rolled copy of the host's `readableTextColor` relative-luminance
  math, but picked "whichever of white/the dark token wins" rather than
  "whichever actually clears 4.5:1" — with no further fallback once
  neither did. For a purple professional colour (`#8b5cf6`), both white
  (~4.23:1) and the dark token (~4.46:1) undershoot 4.5:1, so the old
  code returned the dark token anyway — confirmed live on the Schedule
  page's professional-initials avatar (axe-core measured 4.45:1). Fixed
  by delegating to the host's `readableTextColor`, which already closed
  this exact bug class for a different call site (GitHub #136,
  QA-LIVE-4) by falling through to pure black in the band where neither
  white nor the near-black token clears 4.5:1. Regression:
  `frontend/tests/agenda/useContrastText.test.ts`.

- feat(GitHub #88/#89 · logic-defect resolution program, Phase P4): new `Appointment.revision`
  column (migration `ag_0008`), incremented exactly once per genuine reschedule (a real
  `start_time` change) in `update_appointment` — never for a field-only edit. The one shared
  identity `notifications` needs for both the reminder `dedup_key` (closes GitHub #88) and the
  ICS `SEQUENCE` on calendar invites (closes GitHub #89) — see that module's own CHANGELOG for
  the full writeup; this module's own change is purely the counter and where it increments.

- fix(GitHub #82, DF-81): `update_appointment`'s generic-edit `appointment.updated` payload now
  carries `changed_by` — it never did before, so a subscriber attributing an audit entry
  (`activity_journal`) had no actor to record. Paired with GitHub #70 (DF-69), which made this
  event's one publish site always pass `db=db`.

- fix(GitHub #68, DF-67): `update_appointment` now rejects a `patient_id` change on an
  appointment that still has planned-item links when `planned_item_ids` was not explicitly
  provided in the same request — previously the links silently survived onto the new patient.
  Atomic: the rejection happens before any mutation.

- fix(GitHub #70, DF-69): `appointment.updated`/`appointment.status_changed` now publish with
  `db=db` — a field change (e.g. a professional reassignment) is flushed but not committed when
  published; an own-session subscriber raced the eventual commit and could read the PREVIOUS
  value. See `calendar_sync/CHANGELOG.md` for the full mechanism and `activity_journal`'s matching
  subscription fix (GitHub #82, DF-81) this unblocked.

- fix(security): `checkin.py`'s QR check-in token encode/decode moved from
  `python-jose` to `PyJWT` — part of closing ADR 0053 (CVE-2026-85394/
  PYSEC-2026-4298 + the transitive `ecdsa`/PYSEC-2026-1325 finding)
  by removing the vulnerable dependency outright rather than carrying
  the exception. Identical `jwt.encode`/`jwt.decode(algorithms=[...])`
  call shape; no behavior change.
- fix: UInput form-row consumers across this module now carry `class="w-full"`, closing the UInput width defect family (Stage A of the core-system-stabilization roadmap — same root cause as the already-fixed USelect/USelectMenu bug; see root `CLAUDE.md`'s "Form input/dropdown width convention" and master ledger §Q.41/§Q.46).

- fix: `AppointmentModal.vue`'s cabinet `USelect` was missing `class="w-full"` — the one genuinely-remaining site from the dropdown-width defect family (see root `CLAUDE.md`'s "Form dropdown width convention").

- feat: `update_appointment` now diffs `start_time` before and after a
  plain field edit. When it actually changed, `appointment.updated`'s
  payload carries `rescheduled: true` plus `old_start_time`/
  `new_start_time` (ISO), so `notifications` can tell a real reschedule
  apart from any other field-only edit (e.g. `treatment_type`) and send
  the new `appointment_reschedule` notification only for the former.

- fix: the only booking-conflict guard, `idx_appointment_slot` (unique on `clinic_id, cabinet_id, professional_id, start_time`), had three gaps: (1) it only matched identical `start_time`, so 09:00-10:00 and 09:30-10:30 for the same professional/cabinet never collided; (2) Postgres treats `NULL <> NULL`, so it never fired once `cabinet_id` is NULL — the common case, since cabinet assignment is deferred by design (#51); (3) it keyed on `clinic_id`, so a professional who belongs to two clinics could be double-booked at the same instant in both. Replaced it with two `EXCLUDE USING gist` constraints (migration `ag_0007`, needs `btree_gist`): `excl_appointment_professional_overlap` is deliberately **global** (no `clinic_id` in its key — closes both #1 and #3 in one constraint; see ADR 0043), `excl_appointment_cabinet_overlap` stays per-clinic (`WHERE cabinet_id IS NOT NULL` — rooms *are* clinic-specific; NULL-cabinet appointments are the professional constraint's job, not this one's). Both exempt terminal statuses (`cancelled`/`completed`/`no_show`), same as the index they replace. `idx_appointment_slot` is dropped — fully redundant now. Also added `ck_appointment_end_after_start` (`end_time > start_time`) plus a matching Pydantic validator on `AppointmentCreate`/`AppointmentUpdate`, closing a fourth gap: nothing previously rejected a zero- or negative-duration appointment. `router.py`'s existing `except IntegrityError` 409 handling already covers the new exclusion-violation errors (asyncpg maps `ExclusionViolationError` to the same `IntegrityError` base as the old unique-violation), and now also distinguishes the check-constraint case to answer 400 "end_time must be after start_time" instead of a misleading 409.

- fix(ui): the appointment modal's date field now uses the shared `DatePicker` calendar component instead of the native browser date input, matching the rest of the picker-audit migration.

- fix: picking treatments in the appointment modal set the duration to 30 min per treatment that had a price, ignoring the catalog's `default_duration_minutes`. It now sums the catalog durations (from the item or its treatment's catalog link).
- fix: moving an unassigned appointment over another unassigned one warned about a "same cabinet" overlap, because `null === null` counted as a match. An appointment with no cabinet now shares no cabinet; the warning about the same professional is unchanged. Found while checking #786.
- fix(#774): `AppointmentService.transition` locks the appointment row and re-reads its status before the state-machine check. Two check-ins (kiosk and reception) or a double-clicked no-show at the same moment both passed the check on their unlocked copy and wrote two status events and two bus events. The second now gets 409 "already in status"; a concurrent second cancel stays a no-op.

- fix(#750): deleting a cabinet whose appointments were all cancelled
  answered 500. The guard only counted non-cancelled appointments, while
  cancelled ones and the cabinet audit trail still reference the row. A
  cabinet with any history now answers 409 and asks to deactivate it.
- fix(#743): removing the last linked plan treatment from an appointment
  in the edit modal did nothing -- the modal dropped `planned_item_ids`
  when the selection was empty, and an omitted key means "keep the
  links". It now sends `[]` when the appointment being edited had links. Backend
  behaviour is unchanged; a test now pins that `[]` clears and an
  omitted key keeps.
- fix(#738): the patient summary's next-appointment card counted elapsed milliseconds (`ceil(diff / 1 day)`), so an appointment later today read "Mañana" and the card never turned green, and it fetched the patient's whole history oldest first, so a long history pushed the next appointment off the page. It now asks for `start_date=now&order=asc` and labels days with `clinicDayOffset` on the clinic wall-clock; the last-visit card and the kanban "next in cabinet" hour read the clinic wall-clock too.

- fix(#723): the paginated list query now ends its `order_by` on the primary key. Rows that tied on the sort column (same date, name or timestamp) were cut from different orderings on each page, so some appeared twice and others on no page.

- docs(#707): the router docstring still said cabinets gate on
  `admin.clinic.write` "until Etapa B.2 chunk 3" — they have gated on
  `agenda.cabinets.{read,write}` since that chunk landed. The permissions
  doc gets the five cabinet endpoints, and the one route that gates
  outside this namespace on purpose (`PATCH /appointment-treatments/{id}`
  → `clinical_notes.notes.write`, issue #60) is now written down.
- fix(#701): `AppointmentUpdate.status` is capped at the column length
  (`VARCHAR(20)`); an over-long value was a 500 from the INSERT instead
  of a 422. The status vocabulary itself is still `str` — that is #679.
- fix(#695): the appointment badge in the patient file's **Citas** list
  showed `appointments.checked_in` / `appointments.in_treatment` instead
  of a label. `AppointmentsMode.vue` read the flat `appointments.<status>`
  namespace — a stale duplicate of `appointments.status.*` that never grew
  the two waiting-room statuses — while its own colour helper already
  handled them. It now uses `useAppointmentStatus().statusLabel`, the
  canonical source every other view already shares, and the duplicate is
  gone from the host locales (the cancel toast reads
  `appointments.status.cancelled`, the same string in all 12).

- feat(#480, ADR 0037): `source` claim on check-in tokens. Counter QRs
  (`source=counter`, the staff mint default) auto-submit; mailed reminder
  links (`source=reminder`, minted by the notification sweep with a
  clinic-day TTL) require a press, so mail-scanner pre-fetches can no
  longer check patients in. Missing/unknown sources fail safe to
  `reminder`. Check-in is only accepted inside the start_time window
  (two hours before start until one hour after end; 422 `too_early` /
  `window_closed` with the local start), closing the #464 date-guard
  follow-up. Public check-ins now note `kiosk-checkin`. ar/hi/ta/te
  page strings fall back to English (noted).
- fix(#538): `AGENDA_PUBLIC_SECRET_KEY` is hard-required in production
  (missing, blank, padded, or short values refuse to boot via the shared
  `Settings` validator, alongside `BUDGET_PUBLIC_SECRET_KEY`); the
  dev-only fallback is unchanged.
- feat(i18n): Hindi (`hi`) locale: Hindi default cabinet name (`कक्ष 1`) for clinics created in `hi`.
- chore(#557): slot/settings permission gates now reference PERMISSIONS constants (no behavior change).

- fix(#590): `validate_professional_access` tolerates duplicated
  membership rows (`.limit(1)` existence read, same fix as #598 for
  orthodontics). `clinic_memberships` has no unique `(clinic_id, user_id)`
  constraint, so a duplicate used to 500 with `MultipleResultsFound`.
- feat(i18n): Telugu (`te`) default cabinet name for new clinics.
- fix(#522): `useCalendarBounds` asked the availability endpoint for the
  previous day's open hours for clinics east of UTC — the calendar hands it
  local midnights and it rendered them with `toISOString()`. Now uses
  `toISODate`.

- Follow-up: QR check-in moved from its own hover button into the
  Quick-actions dropdown (one icon per card again); the dropdown also
  renders when QR is the only action (`hasActions || canCheckin`, so
  transition-less scheduled/confirmed cards keep their QR entry).
- feat: QR check-in - signed 15-minute tokens mint a QR (or link) that
  lets patients check themselves in with no account (`POST
  /appointments/{id}/check-in-token`, `GET .../check-in-qr`,
  unauthenticated rate-limited `POST /public/check-in/{token}`, public
  `/p/check-in/<token>` page with `layout: public`). The mint endpoint
  returns the patient-facing URL built server-side from
  `ALLOWED_ORIGINS`, so the copied link and the QR can never diverge.
  Dedicated `AGENDA_PUBLIC_SECRET_KEY` (falls back to `SECRET_KEY`
  outside production); `note="qr-checkin"` attribution; lean resolve
  in `AppointmentService.public_checkin`; per-IP + per-token limits.
  Consumes through the canonical status machine.

- refactor(#337): `AppointmentTreatment` moved to treatment_plan — agenda no longer declares the model or constructs link rows; booking, eager loading and the visit-note lookup go through the planned-work provider, and the last cross-module FK allowlist entry is drained.

- feat(i18n): the frontend layer's directional spacing, borders, text alignment and inset positioning now resolve against the document direction (physical→logical CSS utilities, Arabic RTL support).


- fix(#101): the module's frontend adopts the useApi error contract — 400/409/422 failures the UI used to swallow now toast the backend's message; calls whose surrounding code already presents the error pass `errorToast: false` (single toast), and hand-built error reads use the shared `errorMessage`/`errorDetail` helpers.

- refactor(#309): booking no longer imports treatment_plan — planned-item eager loading, validation and catalog snapshotting go through the new `PlannedWorkProvider` registry (`planned_work.py`); the import-allowlist entry is drained. The `planned_treatment_item_id` FK stays documented cycle-bound debt.

- feat(#287): the appointment modal's email-only confirmation checkbox and mail dropdown are replaced by channel-aware controls driven by the clinic's manual channels (confirmation/reminder/cancellation per receivable channel).

- fix(#101): a failed appointments fetch renders an error banner with Retry instead of a blank calendar that reads as a free week; the appointment modal's footer cancel now asks for confirmation.

- feat(#207): the appointments page forwards `?plan_id=` to the create modal (`initialPlanId`), which preselects that plan's pending treatments in the treatment selector.

- fix(#108): `validate_planned_items` accepts items from `pending` plans (plan confirmed, quote not yet accepted). It only ever allowed `active`+`draft`, so once the appointment selector started offering `pending` plans the booking failed on save with `Treatment item ... belongs to pending plan`. Terminal plans (`completed`/`closed`) stay rejected, and completion is still gated on `active` — booking ahead of the acceptance is allowed, invoicing against it is not. First test coverage for this gate (`tests/test_appointment_planned_items.py`).

- feat(#129): `GET /agenda/appointments/{id}.ics` — export one appointment as an RFC 5545 iCalendar file (UTC timestamps, CRLF + 75-octet folding, escaped text values, stable `UID` of `<appointment-uuid>@dentisflow.com`, `text/calendar` attachment). Hand-rolled builder in `ics.py`, no new dependency. Registered before the plain `/{id}` route so the `.ics` suffix isn't swallowed by the UUID param.

- fix(#203): the kanban card menu trigger carried `aria-label="Marcar llegada"` in every column; now the neutral `appointments.actionsMenu` ("Acciones de la cita"), added to all five locales.

- feat: `GET /agenda/appointments` accepts `order=asc|desc` (by `start_time`, default `asc`). `LastVisitCard` now fetches the most recent completed visit with a single `order=desc&page_size=1` request instead of paging to the tail (PR #251 follow-up).

- feat(#182): `LastVisitCard` on `patient.summary.cards` (order 21, next to the next-appointment card) — shows the patient's most recent completed appointment (date/time/professional/treatment) with an explicit "Sin visitas previas" empty state, so reception can tell a first-timer from a regular on the Resumen tab. Click opens the appointment on the agenda, or the agenda with the patient pre-selected when there is none.

- fix(#184): type-check clean. `useAppointments`/`useHomeAgenda` expose their lists with `shallowReadonly` (the deep `readonly()` view forced `DeepReadonly<Appointment>` through every child prop); the mobile day summary/timeline called `t()` with a 3-arg (key, fallback, params) form vue-i18n does not have — the keys exist in every locale, so params only; `getCabinetColor` accepts the nullable cabinet; the modal no longer sends a `media` field `PlannedTreatmentItem` does not have.
- fix(#183): appointment events are published with `db=` so recalls, treatment_plan and notifications react inside the request's transaction (ADR 0019).
- feat(onboarding): subscribe to `clinic.created` — create one default cabinet for a new clinic.

- fix(timezones): the mobile day view (free-slot engine, timeline,
  week-strip counts), kanban card labels, home tiles, next-appointment
  card and list view formatted appointment hours with `new Date()`
  — i.e. in the *device's* timezone — while the desktop grid renders
  clinic wall-clock. On a phone in a different zone than the clinic
  the same appointment showed a different hour (12:00 vs 13:00) and
  tapping a free slot booked it at the shifted hour. All hour/day
  rendering now goes through `parseWallClock()` / `clinicNow()`
  (`frontend/app/utils/wallClock.ts`); instant math is unchanged.

- fix(timezones): appointment times entered as naive clinic-local
  wall-clock were persisted unconverted as UTC, so the dashboard
  (which parses instants with `new Date()`) showed them shifted by
  the clinic's UTC offset — e.g. 11:00 → 06:00 in America/Lima
  (issue #161). Naive datetimes (create/update payloads, list
  filters, `get_day_overview` bounds) are now interpreted in
  `clinics.timezone` and stored as UTC; API responses serialize
  `start_time`/`end_time` with the clinic offset so both wall-clock
  consumers (calendar string slicing) and instant consumers agree.
  Kanban day windows are computed in the clinic timezone too. Data
  migration `ag_0006` reinterprets existing rows per clinic.

- style(lint): first ESLint pass over this module's frontend layer —
  module layers were outside the linter's base path until now, so
  CI had never checked them. Mostly auto-fixed formatting; see the
  PR for the handful of manual fixes.

- fix(ui): surface the API error instead of a generic toast in the appointment modal and the kanban board (transition, cabinet assign) plus the unconfirmed panel.
  `catch {}` discarded the server's message, so any failure read as
  "Error" with no way to tell what went wrong. Now via
  `errorMessage()` / `errorDetail()`.

- fix(professionals): the professionals listing (kanban) and
  `validate_professional_access` now check
  `ClinicMembership.is_professional` instead of `role IN (dentist,
  hygienist)`, so an admin who also practises can hold appointments
  (core migration 0006; Telegram report, 2026-07-31).

- feat(agents): two new copilot tools — `reschedule_appointment` (WRITE,
  wraps `AppointmentService.update_appointment`, surfaces `slot_conflict`
  as a structured error) and `update_appointment_status` (WRITE, wraps
  `transition`; invalid transitions return the allowed next states;
  `cancelled` stays exclusive to the DESTRUCTIVE `cancel_appointment`).

- fix(agenda): the appointments page now refetches its active window when
  the shared client data bus signals an `agenda` change (e.g. a copilot
  booking/cancellation), so externally created appointments appear without a
  manual reload. Deduped the post-save/cancel reload into `reloadActiveView`.

- fix(modal): show the correct duration when editing an appointment. The
  `selectedTreatments` watcher recomputed `formData.duration` from a
  treatment-count heuristic and clobbered the value derived from the
  appointment's start/end times during initial edit-mode population. Gated
  the watcher behind `initialDataLoaded` so only user-driven treatment
  changes adjust the duration.
- feat(agents): expose `tools.py` for the copilot agentic layer —
  `get_day_overview` (READ), `book_appointment` (WRITE),
  `cancel_appointment` (DESTRUCTIVE). Thin wrappers over
  `AppointmentService`; clinic-scoped; RBAC via existing
  `agenda.appointments.*`. `find_free_slots` deferred to `schedules`.
  Issue #81 Layer B.
- feat(agents): add `get_appointment` (READ) and `list_cabinets` (READ)
  tools. Issue #81 P0 batch.
- feat(agents): add `list_professionals` (READ) — resolves a
  professional name → id (reuses `kanban_service._fetch_professionals`).
  Staff names returned under `professional_name` (outside the redactor
  PII set) so name resolution works. Issue #81 P1 batch.

- fix(modal): suppress spurious "Se detectaron solapamientos" toast
  after creating an appointment. ``useAppointments.createAppointment``
  mutates the shared ``appointments`` array (same reactive instance the
  parent passes as ``existingAppointments``), so the just-created entry
  briefly self-overlapped with ``formData`` before the modal closed and
  the overlap watcher fired against it. Fix flips
  ``initialDataLoaded`` off at the top of ``handleSave`` — the same
  flag the modal already uses when closing — so the watcher stays quiet
  until the modal reopens.
- fix(modal-tz): "Este slot está fuera del horario" no longer fires
  for in-hours slots when the browser timezone differs from the clinic
  timezone (e.g. Madrid receptionist on an NY clinic). The pre-save
  availability check compared instants — naive form strings interpreted
  as browser-local against ``r.start``/``r.end`` carrying the clinic
  offset — which shifted the slot by the browser↔clinic gap. Now
  compares wall-clock minutes via ``parseIsoParts`` /
  ``isoPartsToDateKey``, mirroring ``useCalendarBounds`` /
  ``useBlockedSegments``.
- feat(notes)!: appointment notes promoted to the polymorphic
  ``clinical_notes`` store. The legacy free-text
  ``appointments.notes`` column is **dropped** (``ag_0005``); the
  ``Notes`` section of ``AppointmentModal`` becomes an
  ``appointment.detail.notes`` slot that ``clinical_notes`` fills with
  ``AppointmentNotesPanel`` (Clínica + Administrativa buttons +
  cronological feed). Patient-facing email templates stop carrying
  the free-text ``notes`` context key (it was internal-only by intent).
  Migration is pre-prod: no data backfill — reset dev with
  ``./scripts/reset-db.sh && ./scripts/seed-demo.sh``.
- feat(ux): `AppointmentModal` header now exposes an "Abrir ficha"
  link next to the selected patient's name. Closes the modal and
  navigates to `/patients/{id}` so receptionists/dentists can jump
  to the clinical record without first cancelling the modal and
  searching the patients list. Gated by `patients.read`; hidden
  when no patient is selected yet.
- fix(calendar-tz): ``useCalendarBounds`` and ``useBlockedSegments``
  now parse the wall-clock hour from the availability ISO string
  verbatim instead of routing it through ``new Date().getHours()``,
  which silently re-interpreted the timestamp in the browser timezone.
  Symptom: a clinic configured for ``9–14, 16–20`` in NY served to a
  Madrid browser rendered as a single ``15–20`` block (morning shift
  shifted into the afternoon, afternoon shift crossed midnight and was
  clipped). Hours are now always clinic-local regardless of browser TZ.
- fix(filters): the professional filter chip strip now scrolls
  horizontally instead of wrapping. With 50+ dentists the wrapped
  rows pushed the calendar grid below the fold, leaving only the
  afternoon visible. The chip strip is now bounded to one row with
  an ``overflow-x-auto`` track; the calendar reclaims its height.
- feat(ux): receptionist can create a new patient inline from the *Nueva cita* modal. The patient selector dropdown surfaces a ``+ Crear paciente "<query>"`` row when the typed name doesn't match an existing record; clicking it opens a 3-field mini-form (nombre, apellidos, teléfono) that POSTs to ``/api/v1/patients`` and auto-selects the created patient. Closes the 30-second "patient on the phone" workflow. See ``docs/features/agenda-quick-patient-create.md`` and ``docs/technical/agenda-quick-patient-create.md``.
- perf(scheduler): replace ``AppointmentDailyView`` overlap-grouping loop with a union-find DSU (extracted to ``composables/calculateOverlapGroups.ts``); pre-bucket appointments by professional once; switch the per-column template ``v-for`` to a Map lookup and add ``v-memo`` so dragging an appointment no longer re-renders the other columns.
- perf(scheduler): ``useBlockedSegments`` now fetches per-professional availability in parallel via ``Promise.all`` (was sequential ``for…of``).
- perf(bundle): wrap ``AppointmentCalendar`` / ``AppointmentDailyView`` / ``AppointmentKanbanView`` / ``AppointmentMobileDayView`` in ``defineAsyncComponent``; the initial ``/agenda`` payload only ships the active mode for the current viewport.
- refactor(dx): extract ``formatLocalDate`` to ``utils/date.ts`` and remove the five duplicate copies across agenda components and the page; new ``frontend/tests/agenda/calculateOverlapGroups.test.ts`` pins the DSU output against fixtures.
- refactor(types): drop the ``as unknown as Record<string, unknown>`` cast pattern in ``useAppointments`` now that ``useApi`` accepts ``object`` payloads directly.
- refactor(perms): migrate the hardcoded ``can('agenda.appointments.write')`` gate in ``UnconfirmedPanel`` to ``PERMISSIONS.appointments.write``.
- fix(isolation): declare ``odontogram`` in ``manifest.depends``. The
  service already imported ``Treatment`` to render appointment
  treatments — the dependency was real, just undeclared.
  ``KNOWN_VIOLATIONS`` allowlist trimmed accordingly.
  (``treatment_plan`` stays as a legit known violation because
  treatment_plan depends on agenda — declaring would cycle.)
- fix(isolation): ``Appointment.patient`` no longer uses
  ``back_populates="appointments"`` — the matching attribute was
  removed from the foundational ``patients`` module. The
  relationship stays one-directional (Appointment → Patient); code
  that needs the reverse side queries agenda directly.
- perf(appointments-list): count query now hits the same indexed
  filters directly instead of materialising a subquery — drops the
  list endpoint from O(rows × eager-load tree) to O(rows) once a
  clinic crosses ~10k appointments.
- docs(user-manual): reescribir pantallas con guía operativa (ES + EN).
- **Slot uniqueness now ignores terminal statuses.** Migration
  `ag_0004` rebuilds the partial unique index
  `idx_appointment_slot` with
  `WHERE status NOT IN ('cancelled', 'completed', 'no_show')`.
  Previously the index excluded only `cancelled`, so a finished
  visit kept reserving its `(clinic, cabinet, professional,
  start_time)` slot and a fresh checked-in appointment couldn't
  be assigned to that cabinet. Slot competition now only applies
  among truly active statuses.
- New frontend slot mount **`appointment.completed.followup`** in
  `AppointmentQuickActions.vue` (issue #62). After a successful
  transition to `completed`, agenda renders a follow-up modal whose
  body is filled by any sibling module registered into the slot
  (e.g. `recalls` "Schedule a recall?" prompt). Modal stays hidden
  when no module has registered into the slot — no behaviour change
  for clinics that don't install recalls.

- Week view (`AppointmentCalendar`) now paints `clinic_closed` ranges per
  day as a hatched overlay, matching the daily view. Late-start mornings,
  early-close evenings, midday gaps and fully-closed days are all
  visually blocked instead of looking bookable. Slot math extracted into
  the new `useBlockedSegments` composable; daily view refactored to use
  it, dropping inline duplication.
- `GET /api/v1/agenda/appointments` now accepts a `patient_id` filter.
  Previously the patient-detail Citas tab passed `patient_id` but the
  endpoint silently ignored it and returned the whole clinic's
  appointments. `AppointmentService.list_appointments` gained a
  keyword-only `patient_id` argument.
- Patient detail → Clínica → Citas: `AppointmentsMode` paginates with
  the shared `PaginationBar` at page_size=20, dropping the hard-coded
  page_size=100 single-page dump.
- Added per-module `CLAUDE.md` for AI-agent context (2026-04-27).
- Mobile agenda: surface free slots for quick emergency booking (#61).
  - New composable `useFreeSlots` computes busy/free/blocked timeline
    entries client-side from appointments + schedules availability.
  - New components `AppointmentMobileTimeline` and
    `AppointmentMobileDaySummary`. Single-track UX (one professional or
    one cabinet at a time), persisted in `localStorage`.
  - Min-duration filter chips (15/20/30/45/60+) hide noisy short gaps;
    short gaps render as faded pills.
  - Free-slot tap pre-fills the appointment composer with start time,
    duration and resource (professional or cabinet).
  - `AppointmentModal` now takes an optional `initialCabinet` prop and
    renders fullscreen on mobile with larger tap targets.

## 0.4.0 — initial documented version

- Appointment CRUD with full state machine.
- Cabinet assignment with `appointment.cabinet_changed` events.
- Visit-level notes via `AppointmentTreatment`.
- Kanban view backed by `kanban_service`.
