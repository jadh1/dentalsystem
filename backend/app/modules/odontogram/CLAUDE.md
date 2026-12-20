# Odontogram module

Dental charting: tooth state, surfaces, conditions, clinical
treatments per tooth.

## Public API

Routes mounted at `/api/v1/odontogram/`.

## Dependencies

`manifest.depends = ["patients", "catalog"]`.

## Permissions

`odontogram.read`, `odontogram.write`,
`odontogram.treatments.read`, `odontogram.treatments.write`.

## Events emitted

- `odontogram.treatment.added`
- `odontogram.treatment.status_changed`
- `odontogram.treatment.performed`
- `odontogram.treatment.deleted`
- `odontogram.treatment.reversed` — FIN-13 (financial architecture program F3/F5/§4). Published
  transactionally (`db=db`, ADR 0019) from `TreatmentService.reverse()`. Payload:
  `{clinic_id, patient_id, treatment_id, reason, authorized_by, reversed_at,
  settlement_preference}`. Payments' `on_treatment_reversed` creates a compensating negative
  `PatientEarnedEntry`; billing's `on_treatment_reversed` removes a still-draft invoice line,
  or — for an issued/partial/paid line — raises a credit note covering it, issues it, and
  settles it automatically using `settlement_preference` for however much was already paid
  (F5, closed 2026-12-18). A genuinely unexpected invoice status (voided/cancelled) still
  **raises** (rolling back this entire call, including the status flip and the compensating
  entry).

(Surface/tooth update events `odontogram.surface.updated`,
`odontogram.tooth.updated`, `odontogram.condition.changed` are declared
in `EventType` but not yet emitted by code — TODO.)

## Events consumed

None.

## Lifecycle

- `removable=False`. Treatment_plan, budget depend on tooth treatments.

## Gotchas

- **RBAC gating audit, 2026-12-16**: `OdontogramChart.vue`'s `isReadonly` (SA-7 pattern) is
  enforced on every tooth interaction surface except one that was found and fixed:
  `ToothTooltip.vue` (the hover-popover edit affordance) had no `readonly` prop at all — a
  user without `odontogram.treatments.write` could click any tooth's treatment in the tooltip
  and reach `TreatmentEditModal`, which has no permission checks of its own (the backend would
  reject the eventual write, but the UI shouldn't offer it). Fixed by threading `readonly`
  through `ToothQuadrant.vue` into `ToothTooltip.vue`. `TreatmentBar.vue` was independently
  confirmed to have no gap — it's the one component rendered only inside `OdontogramChart`,
  which already wraps it in `v-if="!isReadonly"`, unmounting it entirely rather than trusting
  it to self-gate. Regression test: `frontend/tests/odontogram/toothTooltipReadonly.test.ts`.

- **FDI numbering is strict** (11–48 permanent, 51–85 deciduous).
  Validate at the boundary; don't trust caller-supplied tooth ids.
- **Treatments fired on `performed`** are the trigger for budget +
  treatment_plan sync. Idempotency matters — a re-fire must not
  double-charge.
- **`unit_price: null` on `treatment.performed` is a contract**, not a
  missing field: `perform(publish_price=False)` is how treatment_plan
  finalizes a sessioned item whose amounts were already booked
  per-session by payments. Subscribers must not attribute revenue when
  the price is null.
- **`unit_price` is `price_snapshot` as-is — never multiply it by tooth
  count again (FIN-02, closed 2026-12-16).** `compute_price_snapshot()`
  already applies the pricing strategy in full (flat ignores tooth
  count; `per_tooth` multiplies once; `per_surface`/`per_role` sum/tier
  correctly) — the frozen `price_snapshot` is already the total. A
  since-removed second multiplication in `perform()`'s event payload
  double-booked every multi-tooth direct completion: flat €100 on 3
  teeth booked €300, €50/tooth on 3 teeth booked €450 instead of €150.
  See `tests/test_treatments.py::test_perform_multi_tooth_*`.
- **Surface state lives in JSONB** (`constants.py` defines the keys).
  Migrations that change the shape must include data migrations.
- **A `performed` treatment can't be hard-deleted (FIN-13, closed 2026-12-17).**
  `TreatmentService.delete()` now raises `ValueError` for any treatment whose status is
  `performed` — it may already have an earned entry, possibly an invoice line, and hard-deleting
  it would silently erase both with no compensating record. Use `TreatmentService.reverse()`
  instead (status → `reversed`, never deleted; one `TreatmentReversal` audit row per treatment,
  exactly-once via `uq_treatment_reversal_treatment`). `delete()` is unchanged for a never-performed
  `planned` treatment. All four cases from §4's table are handled (F5, closed 2026-12-18): no
  invoice line linked; linked to a still-draft line; linked to an issued/unpaid line (credit
  note settled via a `reduction`); linked to an issued/paid line (credit note settled via
  `reduction` for the unpaid share + `credit`/`refund` for the paid share, per
  `reverse()`'s own `settlement_preference` param). Odontogram cannot tell any of these cases
  apart itself — it doesn't depend on billing or payments — so `reverse()` always publishes and
  lets the reacting modules decide; see `payments/CLAUDE.md` and `billing/CLAUDE.md` for their
  halves.
  **Closed, GitHub #377 (QA-infrastructure completion program).** `perform()` now rejects a
  `'reversed'` treatment (`raise ValueError`, same pattern as `reverse()`/`delete()`'s own guards)
  instead of silently flipping status back to `performed` and refiring the event. Found via a
  Hypothesis stateful-machine test (`backend/tests/property/test_treatment_status_machine.py`)
  that reproduced the exact sequence live: `perform() -> reverse() -> perform()` again left the
  treatment at `status = 'performed'` while its `TreatmentReversal` row (never re-reversed) stayed
  behind — a second `reverse()` attempt was then rejected by `reverse()`'s own existing-row guard,
  not the status one, leaving the treatment stuck with no way back to `reversed` through the
  normal flow. `perform_treatment` (router.py) now catches the new `ValueError` the same way
  `delete_treatment`/`reverse_treatment` already did. Re-performing an already-`performed`
  treatment (not reversed) is unaffected — still an unguarded idempotent no-op, safe because the
  event handlers' own upserts don't double-book.

## Related ADRs

- `docs/adr/0001-modular-plugin-architecture.md`
- `docs/adr/0003-event-bus-over-direct-imports.md`

## CHANGELOG

See `./CHANGELOG.md`.
