---
module: patients
last_verified_commit: 0b42085
---

# Patients — permissions

Returned by `PatientsModule.get_permissions()` (relative names; the
permission registry namespaces them as `patients.<name>`).

| Permission | Allows | Required by |
|------------|--------|-------------|
| `patients.read` | Read patient identity rows (list, recent, detail, extended GET). | `GET /api/v1/patients`, `GET /api/v1/patients/recent`, `GET /api/v1/patients/{id}`, `GET /api/v1/patients/{id}/extended`, `GET /api/v1/patients/{id}/location-access` |
| `patients.write` | Create, update, archive, edit extended demographics, grant/revoke cross-location access, commit/preview a CSV import and read its history. | `POST /api/v1/patients`, `PUT /api/v1/patients/{id}`, `DELETE /api/v1/patients/{id}`, `PUT /api/v1/patients/{id}/extended`, `POST /api/v1/patients/import.csv`, `GET /api/v1/patients/import.csv/history` (paginated, newest first — one row per non-dry-run commit, see `PatientImportLog`), `POST /api/v1/patients/{id}/restore`, `POST /api/v1/patients/{id}/location-access`, `DELETE /api/v1/patients/{id}/location-access/{clinic_id}`, `GET /api/v1/auth/clinics/search` (core auth module — the clinic-name picker behind the location-access grant UI; gated here rather than on its own permission since it has no purpose other than feeding that grant) |

`get_patient` additionally honours an active `PatientLocationAccess` grant (Phase 4 Batch 3) for a clinic other than the patient's own home `clinic_id` — `GET`/extended reads accept either grant scope, `PUT`/`DELETE`/`restore` require `scope="treatment"` specifically. The three `location-access` endpoints are restricted further than the bare permission check: only the patient's *home* clinic (`patient.clinic_id == ctx.clinic_id`, checked directly) may grant, revoke, or list grants — a clinic merely holding a grant manages nothing here.

## Role assignment

Default role mappings (in `backend/app/core/auth/permissions.py`):

| Role | Patients access |
|------|-----------------|
| `admin` | Both (via `*`). |
| `dentist` | Both (via `clinical.*`). |
| `hygienist` | Read only (`clinical.patients.read`). |
| `assistant` | Both (`clinical.patients.*`). |
| `receptionist` | Both (`clinical.patients.*`). |

## Adding a new permission

1. Add the relative name to `get_permissions()` in
   `backend/app/modules/patients/__init__.py`.
2. Add the namespaced form to the relevant role(s) in
   `backend/app/core/auth/permissions.py`.
3. Add a row to the table above.
4. Annotate the endpoint(s) with `Depends(require_permission(...))`.
5. Update `frontend/app/config/permissions.ts` if it gates UI.
