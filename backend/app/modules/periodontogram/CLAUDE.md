# Periodontogram module

SEPA-standard periodontal charting: dated snapshots, six probing sites per
tooth, computed BoP/PI/CAL indices. **Optional, removable**.

## Public API

- Routes mounted at `/api/v1/periodontogram/`. All 10 endpoints below are shipped.
  - `GET    /patients/{id}/snapshots`                        — `periodontogram.read`
  - `GET    /patients/{id}/timeline`                          — `periodontogram.read`
  - `GET    /patients/{id}/draft`                             — `periodontogram.read`
  - `POST   /patients/{id}/draft`                             — `periodontogram.write`
  - `GET    /snapshots/{id}`                                  — `periodontogram.read`
  - `PATCH  /snapshots/{id}/teeth/{tn}`                       — `periodontogram.write`
  - `PATCH  /snapshots/{id}/teeth/{tn}/sites/{site}`          — `periodontogram.write`
  - `POST   /snapshots/{id}/close`                            — `periodontogram.write`
  - `DELETE /snapshots/{id}`                                  — `periodontogram.write` (draft only)
  - `GET    /snapshots/{id}/indices`                          — `periodontogram.read`

## Dependencies

`manifest.depends = ["patients", "odontogram"]`. Reads `OdontogramService`
at draft creation to pre-fill `is_present` / `is_implant` per tooth.
**No FK** to `tooth_records` — uninstall stays clean.

## Permissions

`periodontogram.read`, `periodontogram.write`.

## Events emitted

| Event | When | Payload keys |
|---|---|---|
| `periodontogram.snapshot.closed` | snapshot transitions draft → closed | `snapshot_id`, `patient_id`, `clinic_id`, `indices`, `closed_at`, `closed_by` |

## Events consumed

| Event | Handler | Effect |
|---|---|---|
| `odontogram.treatment.performed` | `on_odontogram_treatment_performed` | Transactional (ADR 0019). Flips the active draft's `is_present`/`is_implant` to `True` for the affected teeth when `clinical_type == "implant"` — mirrors `_read_odontogram_flags`'s own rule exactly. No-op for every other clinical type: extraction's effect on presence runs through `ToothRecord.general_condition`, which odontogram doesn't publish an event for yet (`tooth.updated`/`condition.changed` are declared but not emitted — see that module's own CLAUDE.md). |
| `patient.archived` | `on_patient_archived` | Transactional (ADR 0019). Deletes the active draft, if any. The partial unique index already stopped it being *reused*; this stops it lingering. |

## Lifecycle

- `installable=True`, `auto_install=False` (optional module — manual
  activation from admin UI), `removable=True`.
- Alembic branch: `branch_labels=("periodontogram",)`. Branch-scoped
  uninstall via `alembic downgrade periodontogram@-1` drops only this
  module's three tables.

## Gotchas / non-obvious invariants

- **Permanent dentition only.** FDI 11–48. DB CHECK rejects deciduous
  numbers — periodontogram exams are clinically permanent-tooth only.
- **One draft per patient.** Partial unique index
  `uq_perio_snap_one_draft_per_patient` blocks a second draft until the
  first closes or is discarded.
- **Snapshots are immutable once closed.** No "reopen" in MVP; corrections
  require a new session.
- **`close_snapshot` locks the row before re-checking status (GitHub
  #22, DF-21/CL-01, closed 2026-12-18).** `get_snapshot(..., for_update=True)`
  issues `SELECT ... FOR UPDATE OF` the snapshot row only; two
  overlapping close requests now genuinely serialize — the loser blocks
  until the winner commits, then sees the already-`closed` row and gets
  the existing 409 instead of re-running the close and double-publishing
  `periodontogram.snapshot.closed`. Without this lock both racers could
  read `status == draft` before either committed. `for_update` defaults
  to `False` so ordinary reads stay lock-free; only pass it from a
  write path that conditions on current status before mutating.
- **Index computation is the source of truth at close.** `snapshot.indices`
  is a JSONB cache populated on transition to `closed` — recompute via
  `indices.compute_indices(sites)` if you ever need to backfill.
- **No `clinical_notes` polymorphic owner.** `clinical_notes` is
  `removable=False`; pushing a new `owner_type` from a removable module
  would leave orphan rows on uninstall. Notes live as a plain `notes`
  TEXT column on the snapshot.
- **No FK to odontogram.** Coupling is via service read at draft creation
  and via the event bus. Do not add cross-module FKs.

## Related ADRs

- `docs/adr/0001-modular-plugin-architecture.md`
- `docs/adr/0002-per-module-alembic-branches.md`
- `docs/adr/0003-event-bus-over-direct-imports.md`
- `docs/adr/0014-periodontogram-snapshot-model.md` *(pending)* — rationale
  for immutable dated snapshots over event sourcing.

## CHANGELOG

See `./CHANGELOG.md`.
