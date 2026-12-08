"""PatientMapper: duplicate-match branch + bulk-send silencing.

Task 2 made ``PatientService.create_patient`` raise
``DuplicatePatientError`` when it finds a likely duplicate
(national_id, email+date_of_birth, or phone+name). Two *different*
legacy records (different ``canonical_uuid``) that happen to share
phone+name now hit this path during a full-practice migration — this
module's own ``ctx.resolver``-based re-run idempotency
(``existing is not None: return existing``) does NOT cover this case,
since the two records have distinct canonical_uuids.

The two things this file proves:

1. The duplicate match must resolve the *second* legacy record's
   canonical_uuid to the *first* (matched) patient's real Dentisflow
   id — never ``None`` — because every other mapper in the job
   (treatments, payments, appointments, ...) looks up that id via
   ``ctx.resolver``. Getting this wrong silently orphans or
   mis-attaches every dependent clinical/financial record for that
   legacy patient. Proven here with a *dependent* mapper (``DebtMapper``),
   not just the patient mapper's own return value.
2. ``PatientMapper.apply()`` must suppress patient-facing notification
   sends (welcome messages, webhooks) for every row it creates — a
   full-practice migration must never bulk-notify years-old patients.
"""

from __future__ import annotations

import time
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership
from app.core.email.encryption import encrypt_password
from app.modules.integrations.models import WebhookDelivery, WebhookSubscription
from app.modules.migration_import.mappers.base import MapperContext, MappingResolver
from app.modules.migration_import.mappers.debt import DebtMapper
from app.modules.migration_import.mappers.patient import PatientMapper
from app.modules.migration_import.models import ImportJob, ImportWarning
from app.modules.notifications.models import ClinicNotificationSettings, CommunicationMessage
from app.modules.patients.models import Patient
from app.modules.payments.models import PatientEarnedEntry


async def _admin_user_id(db: AsyncSession, clinic_id) -> object:
    return (
        await db.execute(
            select(ClinicMembership.user_id).where(ClinicMembership.clinic_id == clinic_id)
        )
    ).scalar_one()


async def _ctx(db: AsyncSession, clinic_id, created_by) -> MapperContext:
    job = ImportJob(
        clinic_id=clinic_id,
        created_by=created_by,
        status="executing",
        original_filename="t.dpm",
        file_path="/tmp/t.dpm",
        file_size=0,
    )
    db.add(job)
    await db.flush()
    return MapperContext(
        db=db,
        clinic_id=clinic_id,
        job_id=job.id,
        resolver=MappingResolver(db=db, clinic_id=clinic_id, job_id=job.id),
        import_fiscal_compliance=False,
        created_by=created_by,
    )


def _debt_payload(**overrides) -> dict:
    base = {
        "patient_uuid": str(uuid4()),
        "applied_treatment_uuid": None,
        "owed_amount": "100.00",
        "due_date": "2024-06-15",
        "cancelled_by_uuid": None,
        "uncollectible": False,
        "treatment_number": "1",
        "phase_number": 1,
    }
    base.update(overrides)
    return base


@pytest.mark.asyncio
async def test_duplicate_phone_name_match_resolves_dependent_mapper_to_matched_patient(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """Two distinct legacy patient records sharing phone+name: the job
    must not abort, must create only the first patient, must record
    exactly one ImportWarning, and — critically — a dependent mapper
    (DebtMapper) referencing the DUPLICATE's canonical_uuid must
    resolve to the FIRST (matched) patient's id."""
    admin_id = await _admin_user_id(db_session, test_clinic.id)
    ctx = await _ctx(db_session, test_clinic.id, admin_id)

    canonical_1 = str(uuid4())
    canonical_2 = str(uuid4())

    payload = {
        "given_name": "Ana",
        "family_name": "Lopez",
        "mobile_phone": "+34600111222",
    }

    first_id = await PatientMapper().apply(
        ctx,
        entity_type="patient",
        payload=dict(payload),
        raw={},
        canonical_uuid=canonical_1,
        source_id="src-1",
        source_system="gesden",
    )
    assert first_id is not None

    second_id = await PatientMapper().apply(
        ctx,
        entity_type="patient",
        payload=dict(payload),
        raw={},
        canonical_uuid=canonical_2,
        source_id="src-2",
        source_system="gesden",
    )

    # Resolves to the MATCHED patient — never None, never a new row.
    assert second_id == first_id

    patients = (
        (await db_session.execute(select(Patient).where(Patient.clinic_id == test_clinic.id)))
        .scalars()
        .all()
    )
    assert len(patients) == 1
    assert patients[0].id == first_id

    warnings = (
        (await db_session.execute(select(ImportWarning).where(ImportWarning.job_id == ctx.job_id)))
        .scalars()
        .all()
    )
    duplicate_warnings = [w for w in warnings if w.code == "patient.possible_duplicate"]
    assert len(duplicate_warnings) == 1
    assert duplicate_warnings[0].entity_type == "patient"
    assert duplicate_warnings[0].source_id == "src-2"
    assert duplicate_warnings[0].severity == "warning"
    assert duplicate_warnings[0].raw_data["matched_patient_id"] == str(first_id)
    assert duplicate_warnings[0].raw_data["matched_on"] == "phone+name"

    # The resolver itself must carry the re-association — this is
    # exactly what every dependent mapper reads via ctx.resolver.get(...).
    resolved = await ctx.resolver.get("patient", canonical_2)
    assert resolved == first_id

    # Dependent mapper proof: a debt row referencing the DUPLICATE
    # legacy record's canonical_uuid must attach to the matched
    # (first) patient — not fail to resolve, not attach to nothing.
    debt_result = await DebtMapper().apply(
        ctx,
        entity_type="debt",
        payload=_debt_payload(patient_uuid=canonical_2, owed_amount="250.00"),
        raw={},
        canonical_uuid=str(uuid4()),
        source_id="debt-1",
        source_system="gesden",
    )
    assert debt_result is not None

    earned = (
        (
            await db_session.execute(
                select(PatientEarnedEntry).where(PatientEarnedEntry.patient_id == first_id)
            )
        )
        .scalars()
        .all()
    )
    assert len(earned) == 1
    assert earned[0].amount == Decimal("250.00")


@pytest.mark.asyncio
async def test_bulk_import_never_triggers_patient_facing_sends(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """A full-practice migration must not bulk-notify years-old
    patients, even when the clinic has auto_send: true for welcome
    messages and an active webhook subscription listening for
    patient.created."""
    admin_id = await _admin_user_id(db_session, test_clinic.id)
    ctx = await _ctx(db_session, test_clinic.id, admin_id)

    db_session.add(
        ClinicNotificationSettings(
            clinic_id=test_clinic.id,
            settings={"welcome": {"auto_send": True, "enabled": True}},
        )
    )
    db_session.add(
        WebhookSubscription(
            clinic_id=test_clinic.id,
            target_url="https://example.com/hook",
            event_types=["patient.created"],
            secret_encrypted=encrypt_password("whsec"),
        )
    )
    await db_session.flush()

    result = await PatientMapper().apply(
        ctx,
        entity_type="patient",
        payload={
            "given_name": "Carlos",
            "family_name": "Ruiz",
            "email": "carlos.ruiz@example.com",
            "mobile_phone": "+34600999888",
        },
        raw={},
        canonical_uuid=str(uuid4()),
        source_id="src-3",
        source_system="gesden",
    )
    assert result is not None

    messages = (
        (
            await db_session.execute(
                select(CommunicationMessage).where(CommunicationMessage.clinic_id == test_clinic.id)
            )
        )
        .scalars()
        .all()
    )
    assert messages == []

    deliveries = (
        (
            await db_session.execute(
                select(WebhookDelivery).where(WebhookDelivery.clinic_id == test_clinic.id)
            )
        )
        .scalars()
        .all()
    )
    assert deliveries == []


@pytest.mark.asyncio
async def test_realistic_batch_completes_without_failure_or_slowdown(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """A multi-hundred-row migration job, including a realistic ~10%
    duplicate-phone+name rate, must complete with zero exceptions and
    without a measurable slowdown from the per-row advisory lock
    (``create_patient``'s ``pg_advisory_xact_lock``) or the new
    duplicate-match branch. ``execute_in_background`` commits every
    500 entities (``_COMMIT_BATCH``, ``service.py``), not once for the
    whole job and not once per row, so the advisory lock here is held
    at most for a batch, never for the whole job — this single
    transaction (300 rows, well under the 500-row batch boundary) is
    the worst case for lock hold time, and still must finish quickly.
    """
    admin_id = await _admin_user_id(db_session, test_clinic.id)
    ctx = await _ctx(db_session, test_clinic.id, admin_id)

    unique_count = 270
    duplicate_count = 30
    originals: list[tuple[str, str, str, str]] = []  # (canonical_uuid, first, last, phone)
    for i in range(unique_count):
        originals.append((str(uuid4()), f"Nombre{i}", f"Apellido{i}", f"+3460000{i:04d}"))

    start = time.monotonic()

    created_ids: set = set()
    for canonical_uuid, first, last, phone in originals:
        pid = await PatientMapper().apply(
            ctx,
            entity_type="patient",
            payload={"given_name": first, "family_name": last, "mobile_phone": phone},
            raw={},
            canonical_uuid=canonical_uuid,
            source_id=canonical_uuid,
            source_system="gesden",
        )
        assert pid is not None
        created_ids.add(pid)

    assert len(created_ids) == unique_count

    duplicate_warnings = 0
    for i in range(duplicate_count):
        canonical_uuid, first, last, phone = originals[i]
        dup_canonical = str(uuid4())
        pid = await PatientMapper().apply(
            ctx,
            entity_type="patient",
            payload={"given_name": first, "family_name": last, "mobile_phone": phone},
            raw={},
            canonical_uuid=dup_canonical,
            source_id=dup_canonical,
            source_system="gesden",
        )
        assert pid is not None
        assert pid in created_ids  # resolved to an existing (matched) patient, not a new one
        duplicate_warnings += 1

    elapsed = time.monotonic() - start

    patients = (
        (await db_session.execute(select(Patient).where(Patient.clinic_id == test_clinic.id)))
        .scalars()
        .all()
    )
    assert len(patients) == unique_count

    warnings = (
        (
            await db_session.execute(
                select(ImportWarning).where(
                    ImportWarning.job_id == ctx.job_id,
                    ImportWarning.code == "patient.possible_duplicate",
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(warnings) == duplicate_count == duplicate_warnings

    # Generous smoke bound — not a tight perf assertion (flaky across
    # machines), just enough to catch a pathological O(n^2) regression.
    # Logged for the task report regardless of pass/fail.
    print(
        f"\n[perf] {unique_count + duplicate_count} rows "
        f"({unique_count} unique + {duplicate_count} duplicate) in {elapsed:.2f}s"
    )
    assert elapsed < 60.0
