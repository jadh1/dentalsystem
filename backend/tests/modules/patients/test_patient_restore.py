"""patients restore: archived -> active, no-op when active, 404s, media cascade."""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.modules.patients.models import Patient
from app.modules.patients.service import PatientService


@pytest.mark.asyncio
async def test_restore_archived_patient_then_noop(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    await PatientService.archive_patient(db_session, test_patient)
    assert test_patient.status == "archived"

    response = await client.post(
        f"/api/v1/patients/{test_patient.id}/restore", headers=auth_headers
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["status"] == "active"

    again = await client.post(f"/api/v1/patients/{test_patient.id}/restore", headers=auth_headers)
    assert again.status_code == 200
    assert again.json()["data"]["status"] == "active"


@pytest.mark.asyncio
async def test_restore_unknown_patient_404s(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    response = await client.post(f"/api/v1/patients/{uuid4()}/restore", headers=auth_headers)
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_restore_other_clinic_patient_404s(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    db_session: AsyncSession,
) -> None:
    other_clinic = Clinic(
        id=uuid4(),
        name="Other Clinic",
        tax_id="B99999991",
        address={"street": "Calle Otra", "city": "Madrid"},
        settings={"slot_duration_min": 15},
    )
    db_session.add(other_clinic)
    await db_session.flush()
    other_patient = Patient(
        clinic_id=other_clinic.id, first_name="Otra", last_name="Clínica", status="archived"
    )
    db_session.add(other_patient)
    await db_session.commit()

    response = await client.post(
        f"/api/v1/patients/{other_patient.id}/restore", headers=auth_headers
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_restore_reverses_media_archive_cascade(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    from app.core.auth.models import User
    from app.modules.media.models import Document

    uploader = (
        await db_session.execute(select(User).where(User.email == "test@example.com"))
    ).scalar_one()
    doc = Document(
        clinic_id=test_clinic.id,
        patient_id=test_patient.id,
        status="active",
        document_type="consent",
        title="Consentimiento",
        original_filename="consent.pdf",
        storage_path="test/consent.pdf",
        mime_type="application/pdf",
        file_size=10,
        uploaded_by=uploader.id,
    )
    db_session.add(doc)
    await db_session.commit()

    await PatientService.archive_patient(db_session, test_patient)
    await db_session.commit()
    await db_session.refresh(doc)
    assert doc.status == "archived"

    response = await client.post(
        f"/api/v1/patients/{test_patient.id}/restore", headers=auth_headers
    )
    assert response.status_code == 200, response.text
    await db_session.refresh(doc)
    assert doc.status == "active"


async def _make_document(
    db_session: AsyncSession, test_clinic: Clinic, test_patient: Patient, status: str = "active"
):
    from app.core.auth.models import User
    from app.modules.media.models import Document

    uploader = (
        await db_session.execute(select(User).where(User.email == "test@example.com"))
    ).scalar_one()
    doc = Document(
        clinic_id=test_clinic.id,
        patient_id=test_patient.id,
        status=status,
        document_type="consent",
        title="Consentimiento",
        original_filename="consent.pdf",
        storage_path=f"test/{uuid4()}.pdf",
        mime_type="application/pdf",
        file_size=10,
        uploaded_by=uploader.id,
    )
    db_session.add(doc)
    await db_session.commit()
    return doc


@pytest.mark.asyncio
async def test_restore_never_reactivates_an_independently_deleted_document(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """GitHub #66 (DF-65): active A + independently-deleted B. Archiving
    and restoring the patient must only bring A back — B was deleted on
    its own, before the patient was ever archived, and must stay
    archived."""
    from app.modules.media.service import DocumentService

    doc_a = await _make_document(db_session, test_clinic, test_patient, status="active")
    doc_b = await _make_document(db_session, test_clinic, test_patient, status="active")
    await DocumentService.delete_document(db_session, doc_b)
    await db_session.commit()
    assert doc_b.status == "archived"
    assert doc_b.archived_via_patient_cascade is False

    await PatientService.archive_patient(db_session, test_patient)
    await db_session.commit()
    await db_session.refresh(doc_a)
    await db_session.refresh(doc_b)
    # A was active, so the cascade archives it (and tags it as cascade's own).
    assert doc_a.status == "archived"
    assert doc_a.archived_via_patient_cascade is True
    # B was already archived (not active) — the cascade's own query only
    # selects active rows, so it never touches B; B's provenance stays False.
    assert doc_b.status == "archived"
    assert doc_b.archived_via_patient_cascade is False

    response = await client.post(
        f"/api/v1/patients/{test_patient.id}/restore", headers=auth_headers
    )
    assert response.status_code == 200, response.text
    await db_session.refresh(doc_a)
    await db_session.refresh(doc_b)
    assert doc_a.status == "active"
    assert doc_b.status == "archived", "independently deleted document must never come back"


@pytest.mark.asyncio
async def test_restore_never_reactivates_an_unknown_provenance_legacy_document(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """A row archived before this column existed (archived_via_patient_cascade
    stays NULL/unknown) must never be speculatively restored."""
    doc = await _make_document(db_session, test_clinic, test_patient, status="archived")
    assert doc.archived_via_patient_cascade is None

    await PatientService.archive_patient(db_session, test_patient)
    await db_session.commit()

    response = await client.post(
        f"/api/v1/patients/{test_patient.id}/restore", headers=auth_headers
    )
    assert response.status_code == 200, response.text
    await db_session.refresh(doc)
    assert doc.status == "archived", "unknown-provenance legacy row must never auto-restore"


@pytest.mark.asyncio
async def test_restore_supports_repeated_archive_restore_cycles(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """A document must correctly follow the patient through more than
    one archive/restore cycle, each time re-tagged by the cascade that
    most recently touched it."""
    doc = await _make_document(db_session, test_clinic, test_patient, status="active")

    for _ in range(2):
        await PatientService.archive_patient(db_session, test_patient)
        await db_session.commit()
        await db_session.refresh(doc)
        assert doc.status == "archived"
        assert doc.archived_via_patient_cascade is True

        response = await client.post(
            f"/api/v1/patients/{test_patient.id}/restore", headers=auth_headers
        )
        assert response.status_code == 200, response.text
        await db_session.refresh(doc)
        assert doc.status == "active"
        # Reset to neutral on restore — the next cycle re-stamps it fresh,
        # never carries a stale True forward.
        assert doc.archived_via_patient_cascade is None
        # Patient is already active again (restore_patient set it) — the
        # next loop iteration's archive_patient call needs nothing further.


@pytest.mark.asyncio
async def test_independent_deletion_after_cascade_archive_revokes_restore_eligibility(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """A document the cascade archived, then independently deleted again
    afterward, must not be restored — the independent decision wins."""
    from app.modules.media.service import DocumentService

    doc = await _make_document(db_session, test_clinic, test_patient, status="active")

    await PatientService.archive_patient(db_session, test_patient)
    await db_session.commit()
    await db_session.refresh(doc)
    assert doc.archived_via_patient_cascade is True

    await DocumentService.delete_document(db_session, doc)
    await db_session.commit()
    await db_session.refresh(doc)
    assert doc.archived_via_patient_cascade is False

    response = await client.post(
        f"/api/v1/patients/{test_patient.id}/restore", headers=auth_headers
    )
    assert response.status_code == 200, response.text
    await db_session.refresh(doc)
    assert doc.status == "archived"


@pytest.mark.asyncio
async def test_restoring_one_patient_never_touches_another_patients_documents(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """Cross-patient isolation: archiving/restoring patient X must never
    touch patient Y's documents, cascade-archived or otherwise."""
    other_patient = Patient(
        clinic_id=test_clinic.id, first_name="Other", last_name="Patient", status="active"
    )
    db_session.add(other_patient)
    await db_session.commit()

    doc_x = await _make_document(db_session, test_clinic, test_patient, status="active")
    doc_y = await _make_document(db_session, test_clinic, other_patient, status="active")

    await PatientService.archive_patient(db_session, test_patient)
    await db_session.commit()
    await db_session.refresh(doc_x)
    await db_session.refresh(doc_y)
    assert doc_x.status == "archived"
    assert doc_y.status == "active", "another patient's document must never be touched"

    await client.post(f"/api/v1/patients/{test_patient.id}/restore", headers=auth_headers)
    await db_session.refresh(doc_y)
    assert doc_y.status == "active"
