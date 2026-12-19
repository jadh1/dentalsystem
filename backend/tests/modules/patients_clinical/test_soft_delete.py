"""Soft-delete semantics for patients_clinical (audit DATA-01).

House rule: never hard-delete patient data. Deletes archive the row
(``status = "archived"``); lists show only active rows; gets still return
the archived row for historical reference (M2); contact upserts revive.
"""

from uuid import uuid4

import pytest
from httpx import AsyncClient

from app.modules.patients_clinical.service import PatientsClinicalService

_KINDS = (
    ("allergy", {"name": "Penicilina", "severity": "critical"}),
    ("medication", {"name": "Ibuprofeno"}),
    ("disease", {"name": "Diabetes", "is_critical": True}),
    ("surgery", {"procedure": "Apendicectomia"}),
)


def _svc(kind):
    return {
        "allergy": (
            PatientsClinicalService.create_allergy,
            PatientsClinicalService.get_allergy,
            PatientsClinicalService.list_allergies,
            PatientsClinicalService.delete_allergy,
        ),
        "medication": (
            PatientsClinicalService.create_medication,
            PatientsClinicalService.get_medication,
            PatientsClinicalService.list_medications,
            PatientsClinicalService.delete_medication,
        ),
        "disease": (
            PatientsClinicalService.create_systemic_disease,
            PatientsClinicalService.get_systemic_disease,
            PatientsClinicalService.list_systemic_diseases,
            PatientsClinicalService.delete_systemic_disease,
        ),
        "surgery": (
            PatientsClinicalService.create_surgical_history,
            PatientsClinicalService.get_surgical_history,
            PatientsClinicalService.list_surgical_history,
            PatientsClinicalService.delete_surgical_history,
        ),
    }[kind]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,data", _KINDS, ids=[k for k, _ in _KINDS])
async def test_delete_archives_row_lists_exclude_get_returns(db_session, test_patient, kind, data):
    """Delete keeps the row (archived), hides it from lists, get still finds it."""
    create, get, list_all, delete = _svc(kind)
    row = await create(db_session, test_patient.clinic_id, test_patient.id, dict(data))
    row_id = row.id
    assert row.status == "active"

    fetched = await get(db_session, test_patient.clinic_id, row_id)
    assert fetched is not None
    await delete(db_session, fetched)

    assert (await get(db_session, test_patient.clinic_id, row_id)) is not None
    assert (await get(db_session, test_patient.clinic_id, row_id)).status == "archived"
    remaining = await list_all(db_session, test_patient.clinic_id, test_patient.id)
    assert all(r.id != row_id for r in remaining)


@pytest.mark.asyncio
async def test_getters_are_clinic_scoped(db_session, test_patient):
    """A row from clinic A is invisible to a clinic B lookup (#537)."""
    row = await PatientsClinicalService.create_allergy(
        db_session,
        test_patient.clinic_id,
        test_patient.id,
        {"name": "Penicilina", "severity": "critical"},
    )
    assert (await PatientsClinicalService.get_allergy(db_session, uuid4(), row.id)) is None
    assert (
        await PatientsClinicalService.get_allergy(db_session, test_patient.clinic_id, row.id)
    ) is not None


@pytest.mark.asyncio
async def test_lists_and_contacts_are_clinic_scoped(db_session, test_patient):
    """Lists and 1:1 contacts honour the clinic scope too (SEC-06 follow-up)."""
    await PatientsClinicalService.create_allergy(
        db_session,
        test_patient.clinic_id,
        test_patient.id,
        {"name": "Penicilina", "severity": "critical"},
    )
    await PatientsClinicalService.upsert_emergency_contact(
        db_session,
        test_patient.clinic_id,
        test_patient.id,
        {"name": "Ana", "phone": "+34111111"},
    )
    assert await PatientsClinicalService.list_allergies(db_session, uuid4(), test_patient.id) == []
    assert (
        await PatientsClinicalService.get_emergency_contact(db_session, uuid4(), test_patient.id)
        is None
    )


@pytest.mark.asyncio
async def test_archived_allergy_stops_alerting(db_session, test_patient):
    """Alerts derive from the active set: an archived critical allergy is silent."""
    row = await PatientsClinicalService.create_allergy(
        db_session,
        test_patient.clinic_id,
        test_patient.id,
        {"name": "Penicilina", "severity": "critical"},
    )
    assert any(
        a["type"] == "allergy"
        for a in await PatientsClinicalService.compute_alerts(
            db_session, test_patient.clinic_id, test_patient.id
        )
    )

    await PatientsClinicalService.delete_allergy(db_session, row)
    assert not any(
        a["type"] == "allergy"
        for a in await PatientsClinicalService.compute_alerts(
            db_session, test_patient.clinic_id, test_patient.id
        )
    )


@pytest.mark.asyncio
async def test_critical_disease_alerts_without_any_medical_context_row(db_session, test_patient):
    """GitHub #65 (DF-64): a standalone systemic disease (created without
    ever touching MedicalContext — the individual-entry path, unlike
    bulk history replacement which always creates one) used to vanish
    from compute_alerts entirely, because the function returned early
    whenever context was None, before the critical-disease loop ran."""
    assert (
        await PatientsClinicalService.get_medical_context(
            db_session, test_patient.clinic_id, test_patient.id
        )
        is None
    )

    disease = await PatientsClinicalService.create_systemic_disease(
        db_session,
        test_patient.clinic_id,
        test_patient.id,
        {"name": "Diabetes", "is_critical": True},
    )

    alerts = await PatientsClinicalService.compute_alerts(
        db_session, test_patient.clinic_id, test_patient.id
    )
    disease_alerts = [a for a in alerts if a["type"] == "systemic_disease"]
    assert len(disease_alerts) == 1
    assert disease_alerts[0]["title"] == "Diabetes"

    # Creating an (empty) context afterward must not change the count —
    # still exactly one alert, not a duplicate.
    await PatientsClinicalService.upsert_medical_context(
        db_session, test_patient.clinic_id, test_patient.id, {}, None
    )
    alerts_after_context = await PatientsClinicalService.compute_alerts(
        db_session, test_patient.clinic_id, test_patient.id
    )
    assert len([a for a in alerts_after_context if a["type"] == "systemic_disease"]) == 1

    # A non-critical disease still never alerts, context or not.
    await PatientsClinicalService.create_systemic_disease(
        db_session,
        test_patient.clinic_id,
        test_patient.id,
        {"name": "Asma leve", "is_critical": False},
    )
    alerts_with_noncritical = await PatientsClinicalService.compute_alerts(
        db_session, test_patient.clinic_id, test_patient.id
    )
    assert len([a for a in alerts_with_noncritical if a["type"] == "systemic_disease"]) == 1

    # Archiving the critical disease silences it, same as allergies above.
    await PatientsClinicalService.delete_systemic_disease(db_session, disease)
    alerts_after_archive = await PatientsClinicalService.compute_alerts(
        db_session, test_patient.clinic_id, test_patient.id
    )
    assert not any(a["type"] == "systemic_disease" for a in alerts_after_archive)


@pytest.mark.asyncio
async def test_contact_upsert_revives_archived_row(db_session, test_patient):
    """1:1 contacts reuse the PK row: delete then upsert reactivates it."""
    contact = await PatientsClinicalService.upsert_emergency_contact(
        db_session,
        test_patient.clinic_id,
        test_patient.id,
        {"name": "Ana", "phone": "+34111111"},
    )
    await PatientsClinicalService.delete_emergency_contact(db_session, contact)
    assert (
        await PatientsClinicalService.get_emergency_contact(
            db_session, test_patient.clinic_id, test_patient.id
        )
    ).status == "archived"

    revived = await PatientsClinicalService.upsert_emergency_contact(
        db_session,
        test_patient.clinic_id,
        test_patient.id,
        {"name": "Ana", "phone": "+34222222"},
    )
    assert revived.status == "active"
    assert revived.phone == "+34222222"


@pytest.mark.asyncio
async def test_replace_preserves_history(db_session, test_patient):
    """Bulk replace archives the old set instead of destroying it."""
    old_row = await PatientsClinicalService.create_allergy(
        db_session,
        test_patient.clinic_id,
        test_patient.id,
        {"name": "Penicilina", "severity": "high"},
    )
    await PatientsClinicalService.replace_medical_history(
        db_session,
        test_patient.clinic_id,
        test_patient.id,
        {"allergies": [{"name": "Latex", "severity": "medium"}]},
        None,
    )
    current = await PatientsClinicalService.list_allergies(
        db_session, test_patient.clinic_id, test_patient.id
    )
    assert [a.name for a in current] == ["Latex"]
    # The superseded row survives, archived, instead of being destroyed.
    kept = await PatientsClinicalService.get_allergy(db_session, test_patient.clinic_id, old_row.id)
    assert kept is not None and kept.status == "archived" and kept.name == "Penicilina"


@pytest.mark.asyncio
async def test_deleted_contact_reads_as_absent_over_http(
    client: AsyncClient, auth_headers: dict, test_patient
):
    """The patient page treats GET data=null as "no contact": an archived
    row must not resurface there after DELETE."""
    base = f"/api/v1/patients_clinical/patients/{test_patient.id}"
    for path in ("emergency-contact", "legal-guardian"):
        res = await client.put(
            f"{base}/{path}",
            json={"name": "Ana", "phone": "+34111111", "relationship": "parent"},
            headers=auth_headers,
        )
        assert res.status_code == 200, res.text
        assert (await client.delete(f"{base}/{path}", headers=auth_headers)).status_code == 204
        res = await client.get(f"{base}/{path}", headers=auth_headers)
        assert res.status_code == 200 and res.json()["data"] is None
