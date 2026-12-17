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
- `odontogram.treatment.reversed` — FIN-13 (financial architecture program F3/§4). Published
  transactionally (`db=db`, ADR 0019) from `TreatmentService.reverse()`. Payload:
  `{clinic_id, patient_id, treatment_id, reason, authorized_by, reversed_at}`. Payments'
  `on_treatment_reversed` creates a compensating negative `PatientEarnedEntry`; billing's
  `on_treatment_reversed` removes a still-draft invoice line, or **raises** (rolling back this
  entire call, including the status flip and the compensating entry) if the entry is linked to
  an already-issued invoice line — that case needs credit-note settlement, not yet built (F5).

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
  `planned` treatment. Scoped to F3's two simplest cases only (no invoice line linked; linked to a
  still-draft line) — an entry linked to an **issued** invoice line is rejected (409, via billing's
  subscriber raising) until F5 builds credit-note settlement. Odontogram cannot tell the two cases
  apart itself — it doesn't depend on billing or payments — so `reverse()` always publishes and lets
  the reacting modules decide; see `payments/CLAUDE.md` and `billing/CLAUDE.md` for their halves.
  **Known gap, not fixed here (out of F3's scope, flagged rather than silently left)**:
  `perform()` itself still has no guard against being called on an already-`reversed` treatment —
  it would silently flip the status back to `performed` and refire the event. Payments' insert
  would be swallowed by the existing unique index (no double-booking), but nothing currently
  stops a UI action from doing this. Needs its own guard if "re-performing a reversed treatment"
  is ever a real workflow this product wants to support — not assumed here.

## Related ADRs

- `docs/adr/0001-modular-plugin-architecture.md`
- `docs/adr/0003-event-bus-over-direct-imports.md`

## CHANGELOG

See `./CHANGELOG.md`.
