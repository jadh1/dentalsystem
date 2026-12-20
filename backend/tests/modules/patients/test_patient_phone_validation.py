"""GitHub #139 (DF-138): reject an invalid, nonempty phone number at the
HTTP boundary for patient create/update, while keeping
``PatientService``'s own lenient ``normalize_phone_number`` untouched for
CSV/XLSX import and any other caller that must never drop an
unusual-but-intentional number. See ``backend/tests/core/test_phone.py``
for the underlying ``normalize_phone_number``/``normalize_phone_number_strict``
contract this relies on — not duplicated here.
"""

from __future__ import annotations

from httpx import AsyncClient

from app.core.auth.models import Clinic
from app.modules.patients.service import PatientService


async def test_create_patient_rejects_letters_in_phone(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    response = await client.post(
        "/api/v1/patients",
        json={"first_name": "A", "last_name": "B", "phone": "call me maybe"},
        headers=auth_headers,
    )
    assert response.status_code == 422, response.text


async def test_create_patient_rejects_an_incomplete_number(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    response = await client.post(
        "/api/v1/patients",
        json={"first_name": "A", "last_name": "B", "phone": "123"},
        headers=auth_headers,
    )
    assert response.status_code == 422, response.text


async def test_create_patient_accepts_a_valid_international_number(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    response = await client.post(
        "/api/v1/patients",
        json={"first_name": "A", "last_name": "B", "phone": "+34666123456"},
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    assert response.json()["data"]["phone"] == "+34666123456"


async def test_create_patient_accepts_a_valid_local_lebanese_number(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    # test_clinic has no `settings.country`, so the router's own fallback
    # ("LB") applies — same fallback PatientService itself uses.
    response = await client.post(
        "/api/v1/patients",
        json={"first_name": "A", "last_name": "B", "phone": "03123456"},
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    assert response.json()["data"]["phone"].startswith("+961")


async def test_create_patient_allows_an_empty_phone(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    response = await client.post(
        "/api/v1/patients",
        json={"first_name": "A", "last_name": "B", "phone": ""},
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text


async def test_create_patient_allows_an_omitted_phone(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    response = await client.post(
        "/api/v1/patients",
        json={"first_name": "A", "last_name": "B"},
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text


async def test_update_patient_rejects_an_invalid_phone(
    client: AsyncClient, auth_headers: dict, test_patient
) -> None:
    response = await client.put(
        f"/api/v1/patients/{test_patient.id}",
        json={"phone": "not a phone"},
        headers=auth_headers,
    )
    assert response.status_code == 422, response.text


async def test_update_patient_allows_clearing_the_phone(
    client: AsyncClient, auth_headers: dict, test_patient
) -> None:
    response = await client.put(
        f"/api/v1/patients/{test_patient.id}",
        json={"phone": None},
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["phone"] is None


async def test_update_patient_extended_rejects_an_invalid_phone(
    client: AsyncClient, auth_headers: dict, test_patient
) -> None:
    response = await client.put(
        f"/api/v1/patients/{test_patient.id}/extended",
        json={"phone": "++123"},
        headers=auth_headers,
    )
    assert response.status_code == 422, response.text


async def test_service_level_create_stays_lenient_for_import_paths(db_session, test_clinic) -> None:
    """The router's new 422 gate must never leak into ``PatientService``
    itself — CSV/XLSX import and lead conversion call this directly and
    must keep preserving an unusual-but-intentional number rather than
    silently dropping the row."""
    patient = await PatientService.create_patient(
        db_session,
        test_clinic.id,
        {"first_name": "Legacy", "last_name": "Row", "phone": "call me maybe"},
    )
    assert patient.phone == "call me maybe"
