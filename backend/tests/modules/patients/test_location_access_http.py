"""PatientLocationAccess — HTTP-layer enforcement (Phase 4 Batch 3,
completed this pass). `test_location_access.py` already covers the
service layer exhaustively; this file proves the two things that only
exist at the HTTP layer: `PatientService.get_patient`'s grant-awareness
(previously inert — grants existed but nothing ever checked them) and
the three new `/location-access` endpoints (grant/revoke/audit),
restricted to the patient's home clinic specifically, not just a
successful permission check.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership, Organization, User
from app.modules.agenda.models import Cabinet
from app.modules.patients.location_access import PatientLocationAccessService
from app.modules.patients.models import Patient


async def _home_admin_id(client: AsyncClient, auth_headers: dict[str, str]) -> UUID:
    me = await client.get("/api/v1/auth/me", headers=auth_headers)
    return UUID(me.json()["data"]["user"]["id"])


async def _other_clinic_with_admin(db: AsyncSession, *, name: str) -> tuple[Clinic, User, dict]:
    from app.core.auth.service import create_access_token, hash_password

    org = Organization(id=uuid4(), name=f"{name} Org")
    db.add(org)
    await db.flush()
    clinic = Clinic(
        id=uuid4(),
        name=name,
        tax_id=f"B{uuid4().int % 10**8:08d}",
        organization_id=org.id,
        address={"street": "X", "city": "Barcelona"},
        settings={"slot_duration_min": 15},
    )
    db.add(clinic)
    await db.flush()
    admin = User(
        email=f"{name.lower().replace(' ', '')}-{uuid4().hex[:6]}@test.clinic",
        password_hash=hash_password("Str0ngPassw0rd!!"),
        first_name="Admin",
        last_name=name,
        is_active=True,
    )
    db.add(admin)
    await db.flush()
    db.add(ClinicMembership(id=uuid4(), user_id=admin.id, clinic_id=clinic.id, role="admin"))
    db.add(Cabinet(id=uuid4(), clinic_id=clinic.id, name="Box 1", color="#3B82F6", display_order=0))
    await db.commit()
    token = create_access_token(admin.id, token_version=admin.token_version)
    return clinic, admin, {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_get_patient_is_inert_without_a_grant_and_live_once_one_exists(
    client: AsyncClient,
    auth_headers: dict[str, str],
    db_session: AsyncSession,
    test_patient: Patient,
) -> None:
    """The exact gap this pass closed: a grant row existing was
    previously meaningless — `get_patient` never checked it."""
    clinic_b, _admin_b, headers_b = await _other_clinic_with_admin(db_session, name="Clinic B")

    before = await client.get(f"/api/v1/patients/{test_patient.id}", headers=headers_b)
    assert before.status_code == 404, "no grant yet — must not resolve"

    home_admin_id = await _home_admin_id(client, auth_headers)
    await PatientLocationAccessService.grant(
        db_session,
        patient_id=test_patient.id,
        clinic_id=clinic_b.id,
        granted_by_user_id=home_admin_id,
        scope="read_only",
    )
    await db_session.commit()

    after = await client.get(f"/api/v1/patients/{test_patient.id}", headers=headers_b)
    assert after.status_code == 200, f"an active grant must make the patient resolve: {after.text}"
    assert after.json()["data"]["id"] == str(test_patient.id)


@pytest.mark.asyncio
async def test_read_only_grant_permits_read_but_not_write(
    client: AsyncClient,
    auth_headers: dict[str, str],
    db_session: AsyncSession,
    test_patient: Patient,
) -> None:
    """Scope enforcement: a `read_only` grant must satisfy GET but not
    PUT/DELETE/restore, which require `scope="treatment"` specifically."""
    clinic_b, _admin_b, headers_b = await _other_clinic_with_admin(
        db_session, name="Readonly Clinic"
    )
    home_admin_id = await _home_admin_id(client, auth_headers)
    await PatientLocationAccessService.grant(
        db_session,
        patient_id=test_patient.id,
        clinic_id=clinic_b.id,
        granted_by_user_id=home_admin_id,
        scope="read_only",
    )
    await db_session.commit()

    read = await client.get(f"/api/v1/patients/{test_patient.id}", headers=headers_b)
    assert read.status_code == 200, read.text

    write = await client.put(
        f"/api/v1/patients/{test_patient.id}",
        json={"first_name": "Renamed"},
        headers=headers_b,
    )
    assert write.status_code == 404, (
        f"a read_only grant must not satisfy a write endpoint's required_scope='treatment', "
        f"got {write.status_code}: {write.text}"
    )


@pytest.mark.asyncio
async def test_treatment_grant_permits_write(
    client: AsyncClient,
    auth_headers: dict[str, str],
    db_session: AsyncSession,
    test_patient: Patient,
) -> None:
    clinic_b, _admin_b, headers_b = await _other_clinic_with_admin(
        db_session, name="Treatment Clinic"
    )
    home_admin_id = await _home_admin_id(client, auth_headers)
    await PatientLocationAccessService.grant(
        db_session,
        patient_id=test_patient.id,
        clinic_id=clinic_b.id,
        granted_by_user_id=home_admin_id,
        scope="treatment",
    )
    await db_session.commit()

    write = await client.put(
        f"/api/v1/patients/{test_patient.id}",
        json={"first_name": "Renamed"},
        headers=headers_b,
    )
    assert write.status_code == 200, write.text


@pytest.mark.asyncio
async def test_only_the_home_clinic_can_grant_revoke_or_audit(
    client: AsyncClient,
    auth_headers: dict[str, str],
    db_session: AsyncSession,
    test_patient: Patient,
) -> None:
    """A clinic that merely *holds* a grant must not be able to grant
    access onward to a third clinic, revoke its own grant, or see the
    audit trail — only the patient's home clinic manages sharing."""
    clinic_b, _admin_b, headers_b = await _other_clinic_with_admin(db_session, name="Holder Clinic")
    clinic_c, _admin_c, _headers_c = await _other_clinic_with_admin(db_session, name="Third Clinic")
    home_admin_id = await _home_admin_id(client, auth_headers)
    await PatientLocationAccessService.grant(
        db_session,
        patient_id=test_patient.id,
        clinic_id=clinic_b.id,
        granted_by_user_id=home_admin_id,
        scope="treatment",
    )
    await db_session.commit()

    onward_grant = await client.post(
        f"/api/v1/patients/{test_patient.id}/location-access",
        json={"clinic_id": str(clinic_c.id), "scope": "read_only"},
        headers=headers_b,
    )
    assert onward_grant.status_code == 404, onward_grant.text

    self_revoke = await client.delete(
        f"/api/v1/patients/{test_patient.id}/location-access/{clinic_b.id}", headers=headers_b
    )
    assert self_revoke.status_code == 404, self_revoke.text

    audit = await client.get(
        f"/api/v1/patients/{test_patient.id}/location-access", headers=headers_b
    )
    assert audit.status_code == 404, audit.text


@pytest.mark.asyncio
async def test_home_clinic_full_grant_revoke_audit_round_trip(
    client: AsyncClient,
    auth_headers: dict[str, str],
    db_session: AsyncSession,
    test_patient: Patient,
) -> None:
    """The full workflow, as the home clinic's own admin."""
    clinic_b, _admin_b, headers_b = await _other_clinic_with_admin(
        db_session, name="Roundtrip Clinic"
    )

    grant = await client.post(
        f"/api/v1/patients/{test_patient.id}/location-access",
        json={"clinic_id": str(clinic_b.id), "scope": "treatment"},
        headers=auth_headers,
    )
    assert grant.status_code == 201, grant.text
    assert grant.json()["data"]["revoked_at"] is None

    still_works = await client.get(f"/api/v1/patients/{test_patient.id}", headers=headers_b)
    assert still_works.status_code == 200

    active_list = await client.get(
        f"/api/v1/patients/{test_patient.id}/location-access", headers=auth_headers
    )
    assert active_list.status_code == 200
    assert len(active_list.json()["data"]) == 1

    revoke = await client.delete(
        f"/api/v1/patients/{test_patient.id}/location-access/{clinic_b.id}", headers=auth_headers
    )
    assert revoke.status_code == 204, revoke.text

    now_denied = await client.get(f"/api/v1/patients/{test_patient.id}", headers=headers_b)
    assert now_denied.status_code == 404, "revocation must take effect immediately"

    # The audit trail is never deleted, only marked revoked.
    full_history = await client.get(
        f"/api/v1/patients/{test_patient.id}/location-access",
        params={"include_revoked": "true"},
        headers=auth_headers,
    )
    assert full_history.status_code == 200
    rows = full_history.json()["data"]
    assert len(rows) == 1
    assert rows[0]["revoked_at"] is not None

    active_only_now = await client.get(
        f"/api/v1/patients/{test_patient.id}/location-access", headers=auth_headers
    )
    assert active_only_now.json()["data"] == []


@pytest.mark.asyncio
async def test_a_shared_patient_does_not_expose_the_home_clinics_documents(
    client: AsyncClient,
    auth_headers: dict[str, str],
    db_session: AsyncSession,
    test_patient: Patient,
) -> None:
    """Confirms the approved design's own boundary: identity sharing
    does not widen access to clinic-owned clinical records. A document
    uploaded at the home clinic must still 404 for the granted clinic —
    `DocumentService.get_document` is untouched by this pass, still
    scoped to `ctx.clinic_id` alone, by design."""
    from app.modules.media.models import Document

    clinic_b, _admin_b, headers_b = await _other_clinic_with_admin(db_session, name="Media Clinic")
    home_admin_id = await _home_admin_id(client, auth_headers)
    await PatientLocationAccessService.grant(
        db_session,
        patient_id=test_patient.id,
        clinic_id=clinic_b.id,
        granted_by_user_id=home_admin_id,
        scope="treatment",
    )
    document = Document(
        id=uuid4(),
        clinic_id=test_patient.clinic_id,
        patient_id=test_patient.id,
        document_type="consent",
        title="Consent form",
        media_kind="document",
        mime_type="application/pdf",
        original_filename="consent.pdf",
        storage_path=f"{test_patient.clinic_id}/consent.pdf",
        file_size=100,
        uploaded_by=home_admin_id,
    )
    db_session.add(document)
    await db_session.commit()

    patient_visible = await client.get(f"/api/v1/patients/{test_patient.id}", headers=headers_b)
    assert patient_visible.status_code == 200

    doc_hidden = await client.get(f"/api/v1/media/documents/{document.id}", headers=headers_b)
    assert doc_hidden.status_code == 404, (
        f"a shared patient's identity must not leak the home clinic's own "
        f"document records, got {doc_hidden.status_code}: {doc_hidden.text}"
    )


@pytest.mark.asyncio
async def test_concurrent_grant_attempts_do_not_create_two_active_rows(
    client: AsyncClient,
    auth_headers: dict[str, str],
    db_session: AsyncSession,
    test_patient: Patient,
) -> None:
    """Concurrent operations: the partial unique index
    (`ix_patient_location_access_active`) is the actual backstop, not a
    new lock — confirm it holds under real concurrency, not just
    sequentially (already covered by `test_duplicate_active_grant_is_rejected`
    in the service-level test file)."""
    import asyncio

    from app.database import async_session_maker

    clinic = Clinic(
        id=uuid4(),
        name="Concurrent Grant Clinic",
        tax_id=f"B{uuid4().int % 10**8:08d}",
        address={},
        settings={},
    )
    db_session.add(clinic)
    await db_session.commit()
    clinic_id = clinic.id
    patient_id = test_patient.id
    granter_id = await _home_admin_id(client, auth_headers)

    async def _attempt() -> str:
        try:
            async with async_session_maker() as db:
                await PatientLocationAccessService.grant(
                    db,
                    patient_id=patient_id,
                    clinic_id=clinic_id,
                    granted_by_user_id=granter_id,
                    scope="treatment",
                )
                await db.commit()
            return "granted"
        except Exception:  # noqa: BLE001
            return "refused"

    results = await asyncio.gather(_attempt(), _attempt())
    assert results.count("granted") == 1, f"exactly one concurrent grant must win, got {results}"

    active = await PatientLocationAccessService.list_grants(
        db_session, patient_id=patient_id, active_only=True
    )
    assert len([g for g in active if g.clinic_id == clinic_id]) == 1
