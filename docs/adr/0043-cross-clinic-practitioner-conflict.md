# 0043 — Practitioner booking conflicts are enforced globally, not per-clinic

- **Status:** accepted
- **Date:** 2026-11-24
- **Deciders:** agenda module maintainers
- **Tags:** agenda, data-integrity, multi-tenancy

## Context

`agenda`'s only booking-conflict guard was `idx_appointment_slot`, a
partial unique index on `(clinic_id, cabinet_id, professional_id,
start_time)`. Because `clinic_id` is part of the key, two appointments
for the same `professional_id` at the identical `start_time` in two
*different* clinics never collided.

A `User` can hold a `ClinicMembership` (with `is_professional=True`) in
more than one clinic — the data model has always allowed this, and
nothing in `AppointmentService.validate_professional_access` (checks
membership in the *requesting* clinic only) or the old index prevented
it. A dentist who works at Clinic A on Mondays and Clinic B on
Wednesdays, but is still a member of both year-round, could be booked
at 09:00 in both clinics simultaneously with no error from either the
API or the database.

This surfaced while closing two related defects in the same guard (true
interval overlap, and NULL-`cabinet_id` bypassing the index entirely —
see `backend/app/modules/agenda/CHANGELOG.md`). The replacement is a
Postgres `EXCLUDE USING gist` constraint on `professional_id` +
`tstzrange(start_time, end_time)`; the key question this ADR answers is
what belongs in that constraint's key.

## Decision

A practitioner cannot be double-booked across clinics. Appointment time
conflicts for a given `professional_id` are enforced **globally** —
`excl_appointment_professional_overlap` has no `clinic_id` in its key —
not per clinic.

Rationale: a human cannot physically be in two places at once. This
isn't a configurable business rule with legitimate exceptions; it's a
constraint on reality that happens to need encoding in the schema. Any
clinic a professional has an active membership in is a clinic they
could, in principle, be double-booked into — scoping the guard to one
clinic at a time leaves every *other* clinic's calendar unprotected for
exactly the same professional.

Room/cabinet conflicts are the opposite case and get their own,
separate, per-clinic constraint (`excl_appointment_cabinet_overlap`,
keyed on `clinic_id` + `cabinet_id`): a physical room in Clinic A's
building has no relationship to a same-named or same-UUID-coincidence
cabinet in Clinic B. Resources are clinic-scoped; people are not.

## Consequences

### Good

- Closes a real double-booking hole with no additional application
  code — one database constraint, enforced unconditionally, can't be
  bypassed by a new code path that forgets to call a validation
  helper.
- The same constraint also closes the true-overlap defect (#1 in the
  CHANGELOG entry) in one shot, since both problems are "the key omits
  information that should have been in it."

### Bad / accepted trade-offs

- A clinic admin cannot intentionally schedule the *same* professional
  into two clinics' calendars at overlapping times even in a scenario
  where that would somehow be correct (e.g. a data-entry error being
  modeled on purpose, or a professional record that's actually shared
  by two distinct humans by mistake). We consider this acceptable: the
  fix for "this professional_id actually represents two different
  people" is to split the `User` row, not to weaken a safety
  constraint that exists to prevent exactly this class of error.
- A multi-clinic professional who legitimately needs back-to-back
  (non-overlapping) appointments across clinics — e.g. finishing at
  Clinic A at 12:00 and starting at Clinic B at 12:00 — is unaffected
  (half-open ranges `[start, end)` don't overlap at a shared boundary
  instant), but anything that actually overlaps, including travel time
  between locations, is now rejected. This is the intended behavior,
  not a bug to route around.

## Alternatives considered

- **Per-clinic only** (keep `clinic_id` in the exclusion constraint's
  key, matching the old index) — rejected. This is the status quo
  defect: it allows a physically impossible schedule and provides no
  actual safety guarantee, just a narrower one that looks like a fix
  without being one.
- **Application-layer check instead of a DB constraint** (query other
  clinics' appointments for the same professional before insert) —
  rejected. Race-prone (two concurrent requests both pass the
  pre-check), and every future write path (tools.py, bulk import,
  admin scripts) would have to remember to call it. A DB constraint is
  the only guarantee that holds regardless of which code path writes
  the row.

## How to verify the rule still holds

- `backend/tests/test_appointment_conflict_constraints.py::test_cross_clinic_double_booking_rejected`
- `backend/tests/test_appointment_conflict_constraints.py::test_different_clinics_different_professionals_same_slot_still_works`
  (the negative case — two unrelated professionals in different clinics
  must NOT collide)
- `\d appointments` on any environment should show
  `excl_appointment_professional_overlap` with no `clinic_id` term.

## References

- `backend/app/modules/agenda/models.py` — `Appointment.__table_args__`
- `backend/app/modules/agenda/migrations/versions/ag_0007_booking_conflict_exclusion.py`
- `backend/app/modules/agenda/CHANGELOG.md` (Unreleased)
- `backend/app/modules/agenda/CLAUDE.md` — "Gotchas" / booking conflicts
