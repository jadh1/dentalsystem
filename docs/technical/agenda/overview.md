---
module: agenda
last_verified_commit: 0000000
---

# Agenda — technical overview

> _Scaffolded stub — replace with proper documentation when this module is next touched._

Auto-discovered facts about the `agenda` module. See the module's
own notes at `backend/app/modules/agenda/CLAUDE.md` for context
the scaffold could not infer.

## API surface

- `DELETE /api/v1/agenda/appointments/{appointment_id}`
- `DELETE /api/v1/agenda/cabinets/{cabinet_id}`
- `GET /api/v1/agenda/appointments`
- `GET /api/v1/agenda/appointments/{appointment_id}`
- `GET /api/v1/agenda/appointments/{appointment_id}/cabinet-history`
- `GET /api/v1/agenda/appointments/{appointment_id}/transitions`
- `GET /api/v1/agenda/cabinets`
- `GET /api/v1/agenda/kanban/day`
- `PATCH /api/v1/agenda/appointment-treatments/{appointment_treatment_id}`
- `PATCH /api/v1/agenda/appointments/{appointment_id}/cabinet`
- `POST /api/v1/agenda/appointments`
- `POST /api/v1/agenda/appointments/{appointment_id}/transitions`
- `POST /api/v1/agenda/cabinets`
- `PUT /api/v1/agenda/appointments/{appointment_id}`
- `PUT /api/v1/agenda/cabinets/{cabinet_id}`

## Frontend

- `backend/app/modules/agenda/frontend/pages/appointments/index.vue` → `/appointments`

## Permissions

`appointments.read`, `appointments.write`, `cabinets.read`, `cabinets.write`

See [`./permissions.md`](./permissions.md) for the full role mapping.

## Booking conflicts

Two Postgres `EXCLUDE USING gist` constraints on `appointments`
(migration `ag_0007`, requires `btree_gist`) guard against
double-booking — no unique index, no application-level check:

- `excl_appointment_professional_overlap` — `professional_id` +
  `tstzrange(start_time, end_time)`. Deliberately **global** (no
  `clinic_id` in the key): a professional belonging to two clinics
  can't be double-booked across them either. See
  [ADR 0043](../../adr/0043-cross-clinic-practitioner-conflict.md).
- `excl_appointment_cabinet_overlap` — `clinic_id` + `cabinet_id` +
  `tstzrange(start_time, end_time)`, `WHERE cabinet_id IS NOT NULL`.
  Per-clinic (rooms are a clinic-specific resource); appointments with
  no cabinet yet assigned (issue #51) rely on the professional-level
  constraint above instead.

Both exempt `cancelled`/`completed`/`no_show` appointments. A plain
`CheckConstraint` (`ck_appointment_end_after_start`) plus a Pydantic
validator reject `end_time <= start_time`. See
`backend/app/modules/agenda/CLAUDE.md` "Gotchas" for the full
rationale and `backend/app/modules/agenda/CHANGELOG.md` (Unreleased)
for what this replaced.

## Events

- **Emits:** _(none)_
- **Subscribes:** _(none)_

module participates in the event bus).

## See also

- Module CLAUDE notes: `backend/app/modules/agenda/CLAUDE.md`
- [Documentation portal contract](../../technical/documentation-portal.md)
