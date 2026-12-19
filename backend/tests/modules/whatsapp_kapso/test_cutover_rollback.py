"""Cutover-blocker follow-up, question 3: cutover/rollback correctness,
verified without relying solely on "both paths share a dedup key" as the
safety argument (that argument covers inbound messages only — delivery-
status updates have no dedup key at all, a gap this file found and fixes).
"""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.core.events import EventType
from app.database import async_session_maker
from app.modules.notifications import gateway as gateway_module
from app.modules.notifications.gateway import NotificationGateway
from app.modules.notifications.models import CommunicationMessage
from app.modules.whatsapp_kapso.service import KapsoService

# --------------------------------------------------------------------------- #
# Confirmed defect: record_delivery_status had no dedup protection on its
# EVENT PUBLISH (only on the data, which upserts idempotently regardless).
# Two concurrent callers applying the identical status transition — the
# dual-write period IS this, by design, until cutover — could each
# publish NOTIFICATION_DELIVERED once, i.e. twice total for one real
# transition. Nothing subscribes to that event today (grepped the whole
# backend), so there is no ACTIVE duplicated side effect right now — but
# the guarantee itself ("re-enabling the legacy path cannot cause
# duplicate external side effects") was not actually true before the
# `SELECT ... FOR UPDATE` + before/after status comparison fix in
# gateway.py. This is independent of any dedup_key — delivery-status
# updates were never keyed by one.
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_concurrent_status_update_race_publishes_the_event_exactly_once(
    test_patient, monkeypatch
):
    sent = CommunicationMessage(
        clinic_id=test_patient.clinic_id,
        channel="whatsapp",
        to_address=test_patient.phone,
        patient_id=test_patient.id,
        template_key="appointment_reminder",
        status="sent",
        provider="whatsapp_kapso",
        provider_message_id="wamid.race.delivered",
    )
    async with async_session_maker() as setup_db:
        setup_db.add(sent)
        await setup_db.commit()

    publish_calls = []
    real_publish = gateway_module.event_bus.publish

    async def _counting_publish(event_type, payload):
        if event_type == EventType.NOTIFICATION_DELIVERED:
            publish_calls.append(payload)
        return await real_publish(event_type, payload)

    monkeypatch.setattr(
        gateway_module.event_bus, "publish", AsyncMock(side_effect=_counting_publish)
    )

    async def _apply():
        async with async_session_maker() as db:
            return await NotificationGateway.record_delivery_status(
                db, test_patient.clinic_id, "wamid.race.delivered", "delivered"
            )

    # Simulates the legacy synchronous path and the processor racing on
    # the exact same "delivered" webhook for the exact same message —
    # the scenario that exists for real during the dual-write period
    # BEFORE cutover (not just a hypothetical rollback case).
    results = await asyncio.gather(_apply(), _apply())
    assert not any(isinstance(r, Exception) for r in results)

    assert len(publish_calls) == 1, (
        f"expected exactly one NOTIFICATION_DELIVERED publish for one real "
        f"transition, got {len(publish_calls)}"
    )

    async with async_session_maker() as check_db:
        refreshed = (
            await check_db.execute(
                select(CommunicationMessage).where(
                    CommunicationMessage.provider_message_id == "wamid.race.delivered"
                )
            )
        ).scalar_one()
        assert refreshed.status == "delivered"


@pytest.mark.asyncio
async def test_distinct_transitions_still_each_publish_once(test_patient, monkeypatch):
    """Corrected 2026-12-19 (GitHub #121, DF-118): this test used to
    assert that a delivered -> read progression published
    NOTIFICATION_DELIVERED twice (once per transition) and called that
    the correct behavior to protect. It wasn't — that double-publish
    for one message's single delivery fact is exactly the defect #121
    fixed (a subscriber counting deliveries from events would
    overcount). The real, still-correct distinction this test exists
    to protect is narrower: the race-condition fix above (duplicate
    identical-status webhooks collapse to one publish) must not
    *also* suppress the message's one genuine delivery-fact event —
    read is still represented, just via msg.status/read_at rather than
    a second NOTIFICATION_DELIVERED publish."""
    sent = CommunicationMessage(
        clinic_id=test_patient.clinic_id,
        channel="whatsapp",
        to_address=test_patient.phone,
        patient_id=test_patient.id,
        template_key="appointment_reminder",
        status="sent",
        provider="whatsapp_kapso",
        provider_message_id="wamid.distinct.1",
    )
    async with async_session_maker() as setup_db:
        setup_db.add(sent)
        await setup_db.commit()

    publish_calls = []
    real_publish = gateway_module.event_bus.publish

    async def _counting_publish(event_type, payload):
        if event_type == EventType.NOTIFICATION_DELIVERED:
            publish_calls.append(payload["status"])
        return await real_publish(event_type, payload)

    monkeypatch.setattr(
        gateway_module.event_bus, "publish", AsyncMock(side_effect=_counting_publish)
    )

    async with async_session_maker() as db:
        await NotificationGateway.record_delivery_status(
            db, test_patient.clinic_id, "wamid.distinct.1", "delivered"
        )
    async with async_session_maker() as db:
        await NotificationGateway.record_delivery_status(
            db, test_patient.clinic_id, "wamid.distinct.1", "read"
        )

    # One delivery fact, published on the first transition into
    # delivered-or-read — the later read progression on an
    # already-delivered message is not a second delivery event.
    assert publish_calls == ["delivered"]

    async with async_session_maker() as check_db:
        refreshed = (
            await check_db.execute(
                select(CommunicationMessage).where(
                    CommunicationMessage.provider_message_id == "wamid.distinct.1"
                )
            )
        ).scalar_one()
        # read is still represented — just not via a second publish.
        assert refreshed.status == "read"
        assert refreshed.read_at is not None


# --------------------------------------------------------------------------- #
# "Processor-only mode handles every supported event type" and "removing
# the legacy synchronous call cannot lose staged events" — verified by
# literally not calling the legacy path at all (only stage_event +
# process_staged_events), covering every category _process_item supports:
# inbound (phone), inbound (BSUID-only), delivery status, and
# identity_changed.
# --------------------------------------------------------------------------- #


async def _second_clinic(db: AsyncSession) -> Clinic:
    clinic = Clinic(
        id=uuid4(),
        name="Cutover Test Clinic",
        tax_id="B6543210",
        address={"street": "Test St", "city": "Malaga"},
        settings={},
    )
    db.add(clinic)
    await db.commit()
    return clinic


@pytest.mark.asyncio
async def test_processor_only_mode_handles_every_item_category_without_the_legacy_call(
    db_session: AsyncSession, test_patient
):
    """No call to router._process_event anywhere in this test — only
    stage_event + process_staged_events, simulating the post-cutover
    world. Every category _process_item supports must still work, and
    nothing is lost by the legacy call's absence."""
    other_clinic = await _second_clinic(db_session)

    # 1. Inbound, phone-identified.
    inbound_raw = json.dumps(
        {
            "message": {
                "id": "wamid.cutover.inbound",
                "from": test_patient.phone,
                "type": "text",
                "text": {"body": "hello"},
                "kapso": {"direction": "inbound", "content": "hello"},
            }
        }
    ).encode()
    # 2. Inbound, BSUID-only (no phone at all).
    bsuid_raw = json.dumps(
        {
            "message": {
                "id": "wamid.cutover.bsuid",
                "from_user_id": "bsuid-cutover-1",
                "type": "text",
                "text": {"body": "hi from bsuid"},
                "kapso": {"direction": "inbound", "content": "hi from bsuid"},
            }
        }
    ).encode()
    # 3. Delivery status for a previously-sent message.
    sent = CommunicationMessage(
        clinic_id=other_clinic.id,
        channel="whatsapp",
        to_address="+34600000001",
        template_key="appointment_reminder",
        status="sent",
        provider="whatsapp_kapso",
        provider_message_id="wamid.cutover.status",
    )
    db_session.add(sent)
    await db_session.commit()
    status_raw = json.dumps(
        {
            "message": {
                "id": "wamid.cutover.status",
                "kapso": {"direction": "outbound", "status": "delivered"},
            }
        }
    ).encode()
    # 4. identity_changed.
    identity_raw = json.dumps(
        {
            "type": "whatsapp.contact.identity_changed",
            "data": {"business_scoped_user_id": "bsuid-cutover-2"},
        }
    ).encode()

    for raw, clinic_id in [
        (inbound_raw, test_patient.clinic_id),
        (bsuid_raw, test_patient.clinic_id),
        (status_raw, other_clinic.id),
        (identity_raw, test_patient.clinic_id),
    ]:
        await KapsoService.stage_event(db_session, clinic_id, raw, {})
    await db_session.commit()

    processed = await KapsoService.process_staged_events(db_session)
    assert processed == 4

    inbound_msg = (
        await db_session.execute(
            select(CommunicationMessage).where(
                CommunicationMessage.dedup_key == "wamid.cutover.inbound"
            )
        )
    ).scalar_one_or_none()
    assert inbound_msg is not None

    bsuid_msg = (
        await db_session.execute(
            select(CommunicationMessage).where(
                CommunicationMessage.dedup_key == "wamid.cutover.bsuid"
            )
        )
    ).scalar_one_or_none()
    assert bsuid_msg is not None

    await db_session.refresh(sent)
    assert sent.status == "delivered"

    from app.modules.whatsapp_kapso.models import WhatsappContactIdentity

    identity = (
        await db_session.execute(
            select(WhatsappContactIdentity).where(
                WhatsappContactIdentity.business_scoped_user_id == "bsuid-cutover-2"
            )
        )
    ).scalar_one_or_none()
    assert identity is not None


@pytest.mark.asyncio
async def test_rollback_re_enabling_legacy_does_not_disrupt_batch_or_bsuid(
    db_session: AsyncSession, test_patient
):
    """Rollback = re-adding the legacy synchronous call. It must not
    disrupt batch/BSUID handling, which the legacy path never understood
    in the first place — it silently no-ops on a batch envelope (no
    top-level `message` key) and has no BSUID branch at all, so its mere
    presence alongside the processor changes nothing about what the
    processor itself does."""
    from app.modules.whatsapp_kapso.router import _process_event

    batch = {
        "batch": True,
        "data": [
            {
                "message": {
                    "id": "wamid.rollback.batch.1",
                    "from_user_id": "bsuid-rollback-1",
                    "type": "text",
                    "text": {"body": "batch+bsuid item"},
                    "kapso": {"direction": "inbound", "content": "batch+bsuid item"},
                }
            },
        ],
    }
    raw = json.dumps(batch).encode()

    # The legacy call, run exactly as router.webhook() would run it
    # post-rollback — on the FULL (batch-shaped) payload.
    await _process_event(db_session, test_patient.clinic_id, batch)
    await db_session.commit()

    # Legacy must have done nothing with it (no top-level `message`).
    no_legacy_write = (
        await db_session.execute(
            select(CommunicationMessage).where(
                CommunicationMessage.dedup_key == "wamid.rollback.batch.1"
            )
        )
    ).first()
    assert no_legacy_write is None

    # The processor, independently, still does its job correctly.
    event = await KapsoService.stage_event(db_session, test_patient.clinic_id, raw, {})
    await db_session.commit()
    await KapsoService.process_staged_events(db_session)
    await db_session.refresh(event)
    assert event.status == "done"

    msg = (
        await db_session.execute(
            select(CommunicationMessage).where(
                CommunicationMessage.dedup_key == "wamid.rollback.batch.1"
            )
        )
    ).scalar_one_or_none()
    assert msg is not None

    from app.modules.whatsapp_kapso.models import WhatsappContactIdentity

    identity = (
        await db_session.execute(
            select(WhatsappContactIdentity).where(
                WhatsappContactIdentity.business_scoped_user_id == "bsuid-rollback-1"
            )
        )
    ).scalar_one_or_none()
    assert identity is not None
