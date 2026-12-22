"""GitHub #30 (DF-29 · B34-DATA): appointment- and odontogram-driven
treatment completion omitted ``item_name`` from the
``treatment_plan.treatment_completed`` payload, so the completion email
fell back to generic wording. Manual completion (service.py's
``_finalize_item``) already included it — this pins the other two
publishers to the same payload shape.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import EventType, event_bus
from app.modules.agenda.models import Appointment
from app.modules.treatment_plan import events as tp_events
from app.modules.treatment_plan.models import AppointmentTreatment, PlannedTreatmentItem
from tests.test_treatment_plan import (
    _create_plan_with_items,
    _ensure_clinic_and_patient,
    _seed_catalog_crown,
)


def _record_published(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict]]:
    calls: list[tuple[str, dict]] = []
    original_publish = event_bus.publish

    async def recording_publish(event_type, data, **kwargs):
        calls.append((event_type, data))
        return await original_publish(event_type, data, **kwargs)

    monkeypatch.setattr(event_bus, "publish", recording_publish)
    return calls


def _completed_payloads(calls: list[tuple[str, dict]]) -> list[dict]:
    return [data for etype, data in calls if etype == EventType.TREATMENT_PLAN_TREATMENT_COMPLETED]


@pytest.mark.asyncio
async def test_appointment_driven_completion_includes_item_name(
    db_session: AsyncSession,
    client: AsyncClient,
    auth_headers: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = await _ensure_clinic_and_patient(db_session, client, auth_headers)
    ctx["crown_id"] = await _seed_catalog_crown(db_session, ctx["clinic_id"])
    _plan_id, item_ids = await _create_plan_with_items(client, auth_headers, ctx, [16])

    item = (
        await db_session.execute(
            select(PlannedTreatmentItem).where(PlannedTreatmentItem.id == item_ids[0])
        )
    ).scalar_one()

    appointment = Appointment(
        id=uuid4(),
        clinic_id=ctx["clinic_id"],
        patient_id=ctx["patient_id"],
        professional_id=ctx["user_id"],
        start_time=datetime.now(UTC),
        end_time=datetime.now(UTC) + timedelta(minutes=30),
        status="completed",
    )
    db_session.add(appointment)
    await db_session.flush()
    db_session.add(
        AppointmentTreatment(
            id=uuid4(),
            appointment_id=appointment.id,
            planned_treatment_item_id=item.id,
            completed_in_appointment=True,
        )
    )
    await db_session.commit()

    calls = _record_published(monkeypatch)
    await tp_events.on_appointment_completed(
        {
            "appointment_id": str(appointment.id),
            "clinic_id": ctx["clinic_id"],
            "patient_id": ctx["patient_id"],
        },
        db=db_session,
    )

    payloads = _completed_payloads(calls)
    assert len(payloads) == 1
    assert payloads[0]["item_name"] == "Corona"


@pytest.mark.asyncio
async def test_odontogram_driven_completion_includes_item_name(
    db_session: AsyncSession,
    client: AsyncClient,
    auth_headers: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = await _ensure_clinic_and_patient(db_session, client, auth_headers)
    ctx["crown_id"] = await _seed_catalog_crown(db_session, ctx["clinic_id"])
    plan_resp = await client.post(
        "/api/v1/treatment_plan/treatment-plans",
        headers=auth_headers,
        json={"patient_id": ctx["patient_id"], "title": "Odontogram-driven plan"},
    )
    assert plan_resp.status_code == 201, plan_resp.text

    treatment_resp = await client.post(
        f"/api/v1/odontogram/patients/{ctx['patient_id']}/treatments",
        headers=auth_headers,
        json={"catalog_item_id": ctx["crown_id"], "tooth_numbers": [26], "status": "planned"},
    )
    assert treatment_resp.status_code == 201, treatment_resp.text
    treatment_id = treatment_resp.json()["data"]["id"]

    add = await client.post(
        f"/api/v1/treatment_plan/treatment-plans/{plan_resp.json()['data']['id']}/items",
        headers=auth_headers,
        json={"treatment_id": treatment_id},
    )
    assert add.status_code == 201, add.text

    calls = _record_published(monkeypatch)
    await tp_events.on_treatment_performed(
        {
            "treatment_id": treatment_id,
            "clinic_id": ctx["clinic_id"],
            "patient_id": ctx["patient_id"],
        },
        db=db_session,
    )

    payloads = _completed_payloads(calls)
    assert len(payloads) == 1
    assert payloads[0]["item_name"] == "Corona"
