# Agenda module

Appointments, scheduling, cabinets. Owns the `Appointment` entity and
its state machine.

## Public API

Routes mounted at `/api/v1/agenda/`. See `router.py` for the full
surface (appointments CRUD, transitions, cabinet assignments, kanban).

**QR check-in.** Staff mints a signed 15-minute token per appointment
(`POST /appointments/{id}/check-in-token`, returns the token plus the
patient-facing URL built server-side from `ALLOWED_ORIGINS`); tokens are
signed with `AGENDA_PUBLIC_SECRET_KEY`, hard-required in production
(`SECRET_KEY` fallback is dev-only, #538);
`GET .../check-in-qr` renders the same URL as PNG. Patients consume it
unauthenticated at the agenda-owned `/p/check-in/<token>` page via
`POST /public/check-in/{token}` (per-IP + per-token limits,
`note="kiosk-checkin"`), through the canonical status machine.
The token carries a `source` claim (ADR 0037): `counter` (staff mint
default) auto-submits on scan; `reminder` (mailed links, minted by the
notification sweep with a clinic-day TTL) requires a press, so
mail-scanner pre-fetches check nobody in; missing/unknown fails safe
to `reminder`. Check-in is accepted only inside the start_time window
(two hours before start until one hour after end).

## Dependencies

`manifest.depends = ["patients", "catalog", "odontogram"]`.

**Planned-work contract (#309/#337).** Booking against treatment-plan
items is a two-way product dependency, but ``treatment_plan`` already
declares ``agenda`` and the manifest graph must stay acyclic — so this
module NEVER imports treatment_plan. It owns the
``PlannedWorkProvider`` protocol + registry in ``planned_work.py``;
``treatment_plan`` registers its implementation from ``on_activate``
(``agenda_provider.py``). Since #337 the ``appointment_treatments``
table and its ``AppointmentTreatment`` model are treatment_plan-owned
too (the planned-item FK is NOT NULL — it was always the plan's visit
bridge): the provider installs ``Appointment.treatments`` via backref,
serves the full eager-load options, creates the link rows at booking,
and hands agenda the clinic-scoped row for the visit-note editor.
Agenda touches the rows only duck-typed. The FK allowlist in
``tests/test_module_fk_isolation.py`` is empty.

## Permissions

`agenda.appointments.{read,write}`, `agenda.cabinets.{read,write}`.

## Tools exposed

Agent tools in `tools.py` (wrap `AppointmentService`, no logic duplicated).
Write tools use `ctx.supervisor_id` (the human in the loop) for audit columns.

| Tool | Category | Wraps | Permission |
|---|---|---|---|
| `get_day_overview` | READ | `AppointmentService.list_appointments` | `agenda.appointments.read` |
| `get_appointment` | READ | `AppointmentService.get_appointment` | `agenda.appointments.read` |
| `list_cabinets` | READ | `CabinetService.list_cabinets` | `agenda.cabinets.read` |
| `list_professionals` | READ | `kanban_service._fetch_professionals` | `agenda.appointments.read` |
| `book_appointment` | WRITE | `AppointmentService.create_appointment` | `agenda.appointments.write` |
| `reschedule_appointment` | WRITE | `AppointmentService.update_appointment` | `agenda.appointments.write` |
| `update_appointment_status` | WRITE | `AppointmentService.transition` | `agenda.appointments.write` |
| `cancel_appointment` | DESTRUCTIVE | `AppointmentService.cancel_appointment` | `agenda.appointments.write` |

`update_appointment_status` excludes `cancelled` (that's `cancel_appointment`,
DESTRUCTIVE). Invalid transitions return the allowed next states from
`VALID_TRANSITIONS` so the agent can self-correct instead of retry-looping.

`find_free_slots` is intentionally **not** here — free-slot computation belongs to
`schedules`, which will register its own tool. Agenda does not cross that boundary.

## Frontend slots exposed

- `appointment.completed.followup` — rendered by `AppointmentQuickActions.vue`
  after a successful transition to `completed`. Sibling modules
  (e.g. `recalls`) register components that prompt the receptionist
  for a follow-up action. Modal stays hidden when no registrations
  exist. Slot ctx: `{ appointment }`.

## Events emitted

- `appointment.scheduled` — new appointment
- `appointment.updated` — generic update; carries `rescheduled: true` +
  `old_start_time`/`new_start_time` when `start_time` actually changed
- `appointment.status_changed` — published alongside specific status events; payload carries `from_status`/`to_status`/`changed_at`/`changed_by`
- `appointment.cabinet_changed` — cabinet (re)assignment, payload includes `from_cabinet_id`/`to_cabinet_id` (nullable)
- `agenda.visit_note_updated` — visit-level note (reuses `AppointmentTreatment.notes`)

## Events consumed

None.

## Lifecycle

- `removable=False`. Most modules depend on appointments.

## Gotchas

- **Booking conflicts are enforced by two Postgres `EXCLUDE USING gist`
  constraints** (migration `ag_0007`, needs `CREATE EXTENSION
  btree_gist`), not by application code or a unique index:
  - `excl_appointment_professional_overlap` — keyed on `professional_id`
    only. Deliberately **global** (no `clinic_id`): a professional who
    is a member of two clinics cannot be double-booked at overlapping
    times in either, by product decision (ADR 0043 — a person can't
    physically be in two places at once). This also covers true
    interval overlap for the common single-clinic case (09:00-10:00 vs
    09:30-10:30 for the same professional now collides; it never did
    before — the old guard only matched identical `start_time`).
  - `excl_appointment_cabinet_overlap` — keyed on `(clinic_id,
    cabinet_id)`, `WHERE cabinet_id IS NOT NULL`. Rooms *are*
    clinic-specific, so this one stays per-clinic. The `IS NOT NULL`
    filter means it simply doesn't apply to deferred-cabinet
    appointments (issue #51, `cabinet_id` starts NULL) — that's fine,
    because the professional-level constraint above is a
    NULL-independent backstop that covers every appointment regardless
    of cabinet assignment.
  - Both exempt terminal statuses (`cancelled`, `completed`, `no_show`
    — `TERMINAL_APPOINTMENT_STATUSES` in `models.py`): a finished visit
    doesn't keep reserving its slot.
  - `ck_appointment_end_after_start` (`end_time > start_time`) is a
    plain `CheckConstraint`, backed by a Pydantic validator on
    `AppointmentCreate`/`AppointmentUpdate` for a clean 422 on the
    common path; the DB constraint is the backstop for partial updates
    that only touch one of the two fields.
  - `idx_appointment_slot` (the old unique index this replaces) is
    gone — it's fully subsumed by the two constraints above.
  - `router.py`'s existing `except IntegrityError` → 409 handling
    already covers the exclusion violations (asyncpg's
    `ExclusionViolationError` maps to the same SQLAlchemy
    `IntegrityError` the old unique-violation did); it additionally
    sniffs the SQLSTATE/constraint name to answer 400 instead of 409
    when the underlying cause was `ck_appointment_end_after_start`,
    not a real slot conflict.
  - Tests build schema via `Base.metadata.create_all()` (no Alembic —
    see `tests/conftest.py`), so the extension is also created via a
    `before_create` DDL event on `Appointment.__table__` in
    `models.py` — don't remove that hook without checking it isn't the
    only thing enabling `btree_gist` for the test database.

- **Datetime semantics (issue #161).** Naive `start_time`/`end_time`
  entering the module (payloads, filters) are **clinic-local wall-clock**
  (`clinics.timezone`); aware values are instants. Storage is UTC; API
  responses serialize both fields **with the clinic offset** via
  `router._localize` (audit timestamps stay UTC). Helpers in `tz.py` —
  don't hand-roll conversions, and never compare naive vs stored values.
  **Frontend:** anything that shows an hour or buckets by day reads the
  clinic wall-clock via `parseWallClock()` / `clinicNow()` from
  `~~/app/utils/wallClock` (or slices the ISO string) — never
  `new Date(iso).getHours()`/`toLocaleTimeString()`, which re-render the
  instant in the *device's* timezone (mobile showed 13:00 for a 12:00
  appointment on a phone one hour ahead of the clinic). Instant math
  (sorting, overlap, "starts in N min", timers) keeps using `new Date`.

- **Schedules must NOT be a dependency.** The `schedules` module depends
  on agenda; the data flow is one-way. Never declare
  `depends: ["schedules"]` here. See `schedules/CLAUDE.md`.
- **Status transitions go through `AppointmentService.transition`** —
  it publishes both the specific status event and the generic
  `appointment.status_changed`.
- **Cabinet assignment uses `assign_cabinet`** — it publishes
  `appointment.cabinet_changed` with both old and new ids.
- **Mobile free-slot computation is client-side** (#61). The composable
  `frontend/composables/useFreeSlots.ts` derives gaps from already-loaded
  appointments + the optional `schedules` availability payload. Do not
  add a backend free-slot endpoint without ADR — the data flow stays
  client-side and the schedules dependency stays optional.

## Related ADRs

- `docs/adr/0001-modular-plugin-architecture.md`
- `docs/adr/0003-event-bus-over-direct-imports.md`
- `docs/adr/0043-cross-clinic-practitioner-conflict.md`

## CHANGELOG

See `./CHANGELOG.md`.
