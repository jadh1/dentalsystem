"""HTTP-layer contract for lead conversion vs. a duplicate patient match
(Task 5). This mirrors Task 4's ``test_patient_create_duplicate_http.py``
exactly, applied to ``POST /api/v1/leads/{id}/convert``:
``LeadService.convert`` goes through ``PatientService.create_patient``
(Task 2), which raises ``DuplicatePatientError`` when it finds a likely
duplicate unless the caller passes ``allow_duplicate=True``. This proves
the leads router turns that into a real 409 (never marking the lead
converted), that ``?allow_duplicate=true`` really bypasses it end-to-end,
and that the override is gated by the same ``leads.write`` + ``patients.write``
permissions as a normal conversion (no new, finer-grained "override"
permission)."""

from __future__ import annotations

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.modules.leads.models import Lead

from .conftest import STAFF_ROLE, make_headers, role_grants
from .test_leads import PATIENT_BODY, _create_lead

BASE = "/api/v1/leads/"


async def test_convert_returns_409_on_duplicate_patient(
    client: AsyncClient, auth_headers: dict, test_patient, db_session: AsyncSession
) -> None:
    """A lead whose *converted* data collides with an existing patient
    (here: phone + name, same tier Task 4 covers) answers 409 and the lead
    is left unconverted."""
    lead = await _create_lead(client, auth_headers)

    response = await client.post(
        f"{BASE}{lead['id']}/convert",
        json={
            **PATIENT_BODY,
            "first_name": test_patient.first_name,
            "last_name": test_patient.last_name,
            "phone": test_patient.phone,
        },
        headers=auth_headers,
    )
    assert response.status_code == 409, response.text
    body = response.json()
    # Plain, human-readable string — never a dict (main.py's
    # http_exception_handler stringifies `detail` unconditionally, and
    # frontend/app/utils/error.ts only reads a string `.data.detail` /
    # `.data.message`).
    assert isinstance(body["message"], str)
    assert test_patient.full_name in body["message"]
    assert str(test_patient.id) not in body["message"], (
        "a human should see a name, not a raw UUID, for a resolvable match"
    )

    # The lead must not have been silently converted on the failed attempt.
    row = (await db_session.execute(select(Lead).where(Lead.id == lead["id"]))).scalar_one()
    assert row.status != "converted"
    assert row.patient_id is None


async def test_convert_allow_duplicate_query_param_bypasses(
    client: AsyncClient, auth_headers: dict, test_patient, test_clinic: Clinic
) -> None:
    lead = await _create_lead(client, auth_headers)

    response = await client.post(
        f"{BASE}{lead['id']}/convert?allow_duplicate=true",
        json={
            **PATIENT_BODY,
            "first_name": test_patient.first_name,
            "last_name": test_patient.last_name,
            "phone": test_patient.phone,
        },
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["patient"]["id"] != str(test_patient.id)
    assert data["lead"]["status"] == "converted"
    assert data["lead"]["patient_id"] == data["patient"]["id"]


async def test_convert_allow_duplicate_still_requires_patients_write(
    client: AsyncClient,
    db_session: AsyncSession,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient,
) -> None:
    """The override must not open a side door around the existing
    patients.write dependency — no new, finer-grained permission exists
    for "override", by design (same as Task 4's manual-create test)."""
    lead = await _create_lead(client, auth_headers)
    headers = await make_headers(db_session, test_clinic.id, role=STAFF_ROLE)

    async with role_grants(db_session, STAFF_ROLE, ["read"]):
        denied = await client.post(
            f"{BASE}{lead['id']}/convert?allow_duplicate=true",
            json={
                **PATIENT_BODY,
                "first_name": test_patient.first_name,
                "last_name": test_patient.last_name,
                "phone": test_patient.phone,
            },
            headers=headers,
        )
    assert denied.status_code == 403, denied.text


async def test_convert_no_duplicate_still_converts_normally(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    """Non-duplicate conversion is unaffected by the new query param."""
    lead = await _create_lead(client, auth_headers)
    response = await client.post(
        f"{BASE}{lead['id']}/convert", json=PATIENT_BODY, headers=auth_headers
    )
    assert response.status_code == 200, response.text
