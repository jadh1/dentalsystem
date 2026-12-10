# Patients module

Patient identity: name, contact, demographics, status. Foundational
module — most other modules depend on it. Soft-deleted via `status`,
never hard-deleted.

## Public API

Routes mounted at `/api/v1/patients/`.

- `GET    /patients`        — list (paginated); `patients.read`
- `GET    /patients/{id}`   — detail; `patients.read`
- `POST   /patients`        — create; `patients.write`
- `POST   /patients/import.csv` — CSV or Excel (`.xlsx`) import, dispatched by
  filename extension (dry-run default, `dry_run=false` commits; validation
  reuses `PatientCreate`); `patients.write`
- `POST   /patients/{id}/restore` — restore a soft-archived patient (no-op
  when active); `patients.write`
- `PUT    /patients/{id}`   — update; `patients.write`
- `DELETE /patients/{id}`   — soft-archive (status → archived); `patients.write`

## Dependencies

`manifest.depends = []`. Foundational. **Other modules may declare
`depends: ["patients"]`** — keeping this module stable matters for the
whole system.

## Permissions

`patients.read`, `patients.write` (declared relative; registry
namespaces them).

## Tools exposed

Agent tools in `tools.py` (wrap `PatientService`, no logic duplicated).

| Tool | Category | Wraps | Permission |
|---|---|---|---|
| `search_patients` | READ | `PatientService.list_patients` | `patients.read` |
| `get_patient` | READ | `PatientService.get_patient` | `patients.read` |
| `create_patient` | WRITE | `PatientService.create_patient` | `patients.write` |
| `update_patient` | WRITE | `PatientService.update_patient` | `patients.write` |

`update_patient` covers contact data only (phone, email) — identity
fields stay manual. CSV import is HTTP-only (no agent tool — the LLM
must never emit 1,000 PII rows as an argument).

## Events emitted

| Event | When | Payload keys |
|---|---|---|
| `patient.created` | `PatientService.create_patient` succeeds | `patient_id`, `clinic_id`, `suppress_triggered_notifications`, `user_id` (when `created_by_user_id` is given), and, on a `duplicate_override`, `duplicate_override_of`/`duplicate_override_matched_on` |
| `patient.updated` | `PatientService.update` succeeds | `patient_id`, `clinic_id`, `changes` |
| `patient.archived` | `PatientService.archive` (soft-delete) | `patient_id`, `clinic_id` |
| `patient.restored` | `PatientService.restore` (status → active) | `patient_id`, `clinic_id` |

See `service.py:113`, `service.py:131`, `service.py:142`.

## Events consumed

None.

## Lifecycle

- `installable=True`, `auto_install=True`, `removable=False` —
  removing patients would orphan most of the system.

## Cross-location access (Phase 4 Batch 3)

`PatientLocationAccess` (`models.py`) is the **only** new authorization
primitive for controlled cross-location patient sharing — a clinic other
than the patient's own `clinic_id` sees the patient only if an explicit,
revocable, audited grant row exists here (`PatientLocationAccessService`
in `location_access.py`: `grant`/`revoke`/`has_access`/`list_grants`).
Every other `clinic_id`-scoped table (appointments, invoices, payments,
treatment plans) keeps filtering on its own `clinic_id` unchanged — this
is additive, not a retrofit, and a patient treated at a second,
authorized location gets a *new* location-owned operational record, not
a duplicate `Patient`. Never auto-inferred from matching
name/phone/email — a grant always names a `granted_by_user_id`. A row is
never deleted, only revoked (`revoked_at` stamped) — the row itself is
the audit trail. `ix_patient_location_access_active` (partial unique
index, `revoked_at IS NULL`) allows unlimited historical rows per
`(patient_id, clinic_id)` but at most one active grant at a time.
`Patient.organization_id` (nullable, denormalized from the patient's
clinic, stamped by `PatientService.create_patient`) makes "all patients
in this organization" an indexed query without joining through clinics
— no code reads it for access control yet; that is the later
13-subsystem tenant-isolation audit's job, which this batch unblocks
(closed — `test_tenant_scope_convention.py`).

**HTTP + UI are both delivered.** `POST`/`DELETE`/`GET
.../location-access` (grant/revoke/audit, home-clinic-only, see
`permissions.md`); `SharedLocationsCard.vue` on the patient detail
page's Datos tab — list active grants by clinic name, a "Share access"
modal (search-by-name picker over the new `GET
/api/v1/auth/clinics/search`, deliberately not organization-restricted
— same as the grant endpoint itself, per
`test_a_grant_for_one_clinic_does_not_grant_access_at_another`), and a
per-row revoke action.

## Known gaps, pending authorization (Stage A, not yet built)

- **Concurrent duplicate-creation race — CLOSED.** `PatientService.create_patient`
  (`service.py:520`) now takes a per-clinic Postgres advisory transaction lock
  (`service.py:561`, `pg_advisory_xact_lock(hashtextextended('patient_create:{clinic_id}', 0))`)
  before running `find_potential_duplicate`, serializing every creation path (manual `POST /patients`, CSV
  import, lead conversion, `migration_import`'s patient mapper — anything that calls this one
  chokepoint) against each other for the same clinic, for the duration of the creating
  transaction. A match raises `DuplicatePatientError` unless the caller passes
  `allow_duplicate=True`, in which case the override is itself audited (`duplicate_override_of`/
  `duplicate_override_matched_on` on the published event, landing in `activity_journal`). Real
  cross-connection concurrency (not just inspection) is covered by
  `test_concurrent_identical_creates_yield_exactly_one_success` and
  `test_manual_and_csv_creation_race_on_the_same_identity`. See
  `DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md` §Q.56/§Q.58 for the full investigation and
  closure record.

## Gotchas

- **Soft delete only.** `DELETE /patients/{id}` flips `status` to
  archived; the row stays. Do not add a hard-delete endpoint.
- **Multi-tenancy.** Every query MUST filter `Patient.clinic_id`.
  This includes future agent tools.
- **No cross-module FKs into patients without `depends: ["patients"]`**
  in the consuming module's manifest.
- **`do_not_contact` flag** — operational opt-out used by recalls and
  any future outreach module. Sibling modules MUST filter
  `Patient.do_not_contact == False` in addition to the
  `Patient.status != "archived"` filter when building call/outreach
  lists.
- **Patient-detail slots** — three stable contracts exposed by this
  module so siblings can plug into the patient file without imports:
  - `patient.summary.cards` — entries in the Resumen grid. Ctx
    `{ patient }`. Order convention: 10 plan, 20 next appointment,
    30 balance, 40 diagnoses, 50 medical history, 60 quick actions.
  - `patient.header.alerts` — clinical chips inside
    ``PatientStickyHeader``. Ctx `{ patient }`. Owner: ``patients_clinical``.
  - `patient.summary.actions` — module-contributed action buttons
    (recalls "Set recall", etc.). Rendered in both the sticky header
    and the Quick-Actions card. Ctx `{ patient }`. Kept under its
    legacy name so existing registrations keep working.
  - `patient.detail.administracion.payments` — owned by ``payments``,
    drives the Cobros sub-mode in the Administración tab.
  - `patient.detail.sidebar` — deprecated, kept registered for
    community modules. Renders as a section at the bottom of Resumen.
  - `patient.diagnosis.subtabs` — optional sub-tabs rendered inside
    the *Diagnosis* mode of `ClinicalTab`, alongside the implicit
    "Odontograma" tab. Ctx `{ patientId, readonly? }`. Order
    convention: 10 odontogram (implicit), 20 periodontogram. With
    zero registered entries `DiagnosisModeContainer.vue` falls back
    to the bare `<DiagnosisMode>` render — uninstalling every
    optional consumer restores the pre-slot UI verbatim.

## Related ADRs

- `docs/adr/0001-modular-plugin-architecture.md`
- `docs/adr/0003-event-bus-over-direct-imports.md`
- `docs/adr/0005-relative-permissions.md`

## CHANGELOG

See `./CHANGELOG.md`.
