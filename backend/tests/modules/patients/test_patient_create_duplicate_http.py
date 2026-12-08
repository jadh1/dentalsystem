"""HTTP-layer contract for manual patient creation vs. a duplicate match
(Task 4). ``PatientService.create_patient`` (Task 2) already raises
``DuplicatePatientError`` when it finds a likely duplicate unless the
caller passes ``allow_duplicate=True`` — this proves the router turns
that into a real 409, that ``?allow_duplicate=true`` really bypasses it
end-to-end through the HTTP surface, and that the override is gated by
the same ``patients.write`` permission as the normal create (no new,
finer-grained permission exists for "override" — a deliberate decision,
not a gap)."""

from __future__ import annotations

from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership, User


async def test_create_patient_returns_409_on_duplicate(
    client: AsyncClient, auth_headers: dict, test_patient
) -> None:
    response = await client.post(
        "/api/v1/patients",
        json={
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


async def test_create_patient_allow_duplicate_query_param_bypasses(
    client: AsyncClient, auth_headers: dict, test_patient
) -> None:
    response = await client.post(
        "/api/v1/patients?allow_duplicate=true",
        json={
            "first_name": test_patient.first_name,
            "last_name": test_patient.last_name,
            "phone": test_patient.phone,
        },
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    assert response.json()["data"]["id"] != str(test_patient.id)


async def test_create_patient_without_write_permission_is_forbidden(
    client: AsyncClient,
    db_session: AsyncSession,
    test_clinic: Clinic,
    test_patient,
) -> None:
    """``hygienist`` only has ``patients.read`` (manifest.role_permissions)
    — the override must not open a side door around that."""
    from app.core.auth.service import create_access_token, hash_password

    hygienist = User(
        email=f"hyg-{uuid4().hex[:8]}@test.clinic",
        password_hash=hash_password("TestPass1234"),
        first_name="Hyg",
        last_name="Staff",
    )
    db_session.add(hygienist)
    await db_session.flush()
    db_session.add(
        ClinicMembership(user_id=hygienist.id, clinic_id=test_clinic.id, role="hygienist")
    )
    await db_session.commit()
    headers = {
        "Authorization": f"Bearer {create_access_token(hygienist.id, token_version=hygienist.token_version)}"
    }

    response = await client.post(
        "/api/v1/patients?allow_duplicate=true",
        json={
            "first_name": test_patient.first_name,
            "last_name": test_patient.last_name,
            "phone": test_patient.phone,
        },
        headers=headers,
    )
    assert response.status_code == 403, response.text


async def test_create_patient_no_duplicate_still_creates_normally(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    """Non-duplicate creation is unaffected by the new query param."""
    response = await client.post(
        "/api/v1/patients",
        json={"first_name": "Brand", "last_name": "New", "phone": "+34611222333"},
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
