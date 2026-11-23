"""Evidence tests for the pre-cutover verification gate, plus the approved
P1 idempotency repair's regression suite.

Covers:
1. Two genuinely concurrent `process_staged_events` callers (simulating two
   application instances) must never double-process the same row.
2. A single `X-Idempotency-Key` header covering an entire batch POST must
   not collapse distinct inner items into one deduped event.
3. Exact retry of that batch produces zero additional messages.
4. Two concurrent deliveries of the same batch produce no duplicates.
5. A single-message delivery with both a header and a message id resolves
   identically whichever of the two paths (legacy sync / new processor)
   handles it first.
6. Distinct, legitimate delivered->read status transitions for one message
   are preserved, not collapsed as "duplicates" of each other.
7. Two clinics that happen to share a provider-side message id never cross-
   contaminate — the dedup key is always clinic-scoped.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.core.email.encryption import encrypt_password
from app.database import async_session_maker
from app.modules.notifications.models import CommunicationMessage
from app.modules.whatsapp_kapso.models import WhatsappKapsoInboundEvent, WhatsappKapsoSettings
from app.modules.whatsapp_kapso.service import KapsoService

WEBHOOK = "/api/v1/whatsapp_kapso/webhook"


def _inbound_item(wamid: str, from_phone: str, body: str) -> dict:
    return {
        "message": {
            "id": wamid,
            "from": from_phone,
            "type": "text",
            "text": {"body": body},
            "kapso": {"direction": "inbound", "content": body},
        }
    }


async def _kapso_settings(db, clinic_id, *, pnid, secret) -> WhatsappKapsoSettings:
    row = WhatsappKapsoSettings(
        clinic_id=clinic_id,
        api_key_encrypted=encrypt_password("k"),
        phone_number_id=pnid,
        webhook_secret_encrypted=encrypt_password(secret),
        is_active=True,
    )
    db.add(row)
    await db.commit()
    return row


def _signed(payload: dict, secret: str) -> tuple[bytes, str]:
    raw = json.dumps(payload).encode()
    sig = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return raw, sig


async def _second_clinic(db: AsyncSession) -> Clinic:
    from uuid import uuid4

    clinic = Clinic(
        id=uuid4(),
        name="Second Test Clinic",
        tax_id="B55555555",
        address={"street": "Other St", "city": "Seville"},
        settings={"slot_duration_min": 15},
    )
    db.add(clinic)
    await db.commit()
    return clinic


@pytest.mark.asyncio
async def test_two_concurrent_processor_instances_never_double_process(
    db_session: AsyncSession, test_patient
):
    """Simulates two application instances each running their own scheduler
    tick at the same moment — FOR UPDATE SKIP LOCKED must partition the
    batch between them, not let both grab the same row."""
    for i in range(10):
        raw = json.dumps(
            _inbound_item(f"wamid.concurrent.{i}", test_patient.phone, f"msg {i}")
        ).encode()
        await KapsoService.stage_event(db_session, test_patient.clinic_id, raw, {})
    await db_session.commit()

    async def _tick():
        async with async_session_maker() as db:
            # per_clinic_limit raised to the full backlog size: this test
            # isolates FOR UPDATE SKIP LOCKED's concurrency safety, not the
            # (separately tested) per-clinic fairness cap — with the
            # default limit of 5 and all 10 rows in one clinic, each tick's
            # own query would only ever consider 5 "eligible" rows anyway,
            # regardless of locking, which would conflate the two concerns.
            return await KapsoService.process_staged_events(db, per_clinic_limit=10)

    results = await asyncio.gather(_tick(), _tick())
    assert sum(results) == 10  # every row claimed exactly once across both tickers

    rows = (
        (
            await db_session.execute(
                select(WhatsappKapsoInboundEvent).where(
                    WhatsappKapsoInboundEvent.clinic_id == test_patient.clinic_id
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 10
    assert all(r.status == "done" for r in rows)

    msgs = (
        (
            await db_session.execute(
                select(CommunicationMessage).where(
                    CommunicationMessage.dedup_key.like("wamid.concurrent.%")
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(msgs) == 10  # no row processed twice, no row lost


@pytest.mark.asyncio
async def test_shared_batch_idempotency_key_does_not_collapse_distinct_items(
    db_session: AsyncSession, test_patient
):
    """A batch POST carries ONE `X-Idempotency-Key` header for the whole
    request (ordinary HTTP semantics) — it must not become the dedup key
    for every inner item, or item #2+ would be silently dropped as
    'duplicates' of item #1."""
    batch = {
        "batch": True,
        "data": [
            _inbound_item("wamid.hdr.1", test_patient.phone, "first distinct message"),
            _inbound_item("wamid.hdr.2", test_patient.phone, "second distinct message"),
            _inbound_item("wamid.hdr.3", test_patient.phone, "third distinct message"),
        ],
    }
    raw = json.dumps(batch).encode()
    # One shared idempotency key for the whole batch request, as Kapso would
    # actually send it on the HTTP request itself.
    event = await KapsoService.stage_event(
        db_session, test_patient.clinic_id, raw, {"X-Idempotency-Key": "batch-request-abc"}
    )
    await db_session.commit()

    await KapsoService.process_staged_events(db_session)
    await db_session.refresh(event)

    msgs = (
        (
            await db_session.execute(
                select(CommunicationMessage).where(
                    CommunicationMessage.dedup_key.like("wamid.hdr.%")
                    | (CommunicationMessage.dedup_key == "batch-request-abc")
                )
            )
        )
        .scalars()
        .all()
    )
    # All three distinct messages must be recorded — none silently dropped
    # because they share one request-level idempotency header.
    assert len(msgs) == 3, (
        f"expected 3 distinct messages recorded, got {len(msgs)}: {[m.dedup_key for m in msgs]}"
    )


def _batch_payload() -> dict:
    return {
        "batch": True,
        "data": [
            _inbound_item("wamid.retry.1", "+34600000001", "first"),
            _inbound_item("wamid.retry.2", "+34600000001", "second"),
            _inbound_item("wamid.retry.3", "+34600000001", "third"),
        ],
    }


@pytest.mark.asyncio
async def test_exact_batch_retry_produces_zero_additional_messages(
    db_session: AsyncSession, test_patient
):
    """Kapso's documented retry is a re-POST of the identical body. In our
    model that's a second staged row with byte-identical raw_body — each
    inner item's wamid-based key is unchanged, so reprocessing it must be a
    pure no-op, not 3 more rows."""
    raw = json.dumps(_batch_payload()).encode()
    await KapsoService.stage_event(db_session, test_patient.clinic_id, raw, {})
    await db_session.commit()
    await KapsoService.process_staged_events(db_session)

    # The "retry": Kapso re-delivers the same bytes as a fresh HTTP POST,
    # which stages as a second, independent row.
    await KapsoService.stage_event(db_session, test_patient.clinic_id, raw, {})
    await db_session.commit()
    await KapsoService.process_staged_events(db_session)

    msgs = (
        (
            await db_session.execute(
                select(CommunicationMessage).where(
                    CommunicationMessage.dedup_key.like("wamid.retry.%")
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(msgs) == 3, f"expected exactly 3, got {len(msgs)}: {[m.dedup_key for m in msgs]}"


@pytest.mark.asyncio
async def test_two_concurrent_deliveries_of_the_same_batch_no_duplicates(
    db_session: AsyncSession, test_patient
):
    """Two staged rows carrying the identical batch content (a genuine
    double-delivery, not a sequential retry) processed concurrently by two
    workers must still converge on exactly 3 messages, not 6."""
    raw = json.dumps(_batch_payload()).encode()
    await KapsoService.stage_event(db_session, test_patient.clinic_id, raw, {})
    await KapsoService.stage_event(db_session, test_patient.clinic_id, raw, {})
    await db_session.commit()

    async def _tick():
        async with async_session_maker() as db:
            return await KapsoService.process_staged_events(db, per_clinic_limit=10)

    await asyncio.gather(_tick(), _tick())

    msgs = (
        (
            await db_session.execute(
                select(CommunicationMessage).where(
                    CommunicationMessage.dedup_key.like("wamid.retry.%")
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(msgs) == 3, f"expected exactly 3, got {len(msgs)}: {[m.dedup_key for m in msgs]}"


@pytest.mark.asyncio
async def test_single_message_with_header_and_id_legacy_and_processor_agree(
    client: AsyncClient, db_session: AsyncSession, test_patient
):
    """A real webhook call runs BOTH paths (dual-write). With an
    X-Idempotency-Key header present on a single-message (non-batch)
    delivery, both paths must resolve to message.id, not the header —
    otherwise the legacy path (always message.id) and the processor (if it
    preferred the header) would disagree and produce two rows for one
    message."""
    settings = await _kapso_settings(
        db_session, test_patient.clinic_id, pnid="AGREE1", secret="agree-secret"
    )
    payload = _inbound_item("wamid.agree.1", test_patient.phone, "single message, header present")
    payload["phone_number_id"] = settings.phone_number_id
    raw, sig = _signed(payload, "agree-secret")

    resp = await client.post(
        WEBHOOK,
        content=raw,
        headers={"X-Webhook-Signature": sig, "X-Idempotency-Key": "unrelated-envelope-id"},
    )
    assert resp.status_code == 200

    # Run the processor too — if the two paths disagreed on the key, this
    # would insert a second row instead of deduping against the legacy
    # path's row.
    await KapsoService.process_staged_events(db_session)

    msgs = (
        (
            await db_session.execute(
                select(CommunicationMessage).where(
                    CommunicationMessage.dedup_key == "wamid.agree.1"
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(msgs) == 1

    # And the header value itself must never have become a dedup_key.
    via_header = (
        await db_session.execute(
            select(CommunicationMessage).where(
                CommunicationMessage.dedup_key == "unrelated-envelope-id"
            )
        )
    ).first()
    assert via_header is None


@pytest.mark.asyncio
async def test_distinct_status_transitions_for_one_message_are_preserved(
    db_session: AsyncSession, test_patient
):
    """delivered -> read for the SAME wamid are two distinct, legitimate
    events, not duplicates of each other — both must apply."""
    sent = CommunicationMessage(
        clinic_id=test_patient.clinic_id,
        channel="whatsapp",
        to_address=test_patient.phone,
        patient_id=test_patient.id,
        template_key="appointment_reminder",
        status="sent",
        provider="whatsapp_kapso",
        provider_message_id="wamid.status.1",
    )
    db_session.add(sent)
    await db_session.commit()

    delivered = json.dumps(
        {
            "message": {
                "id": "wamid.status.1",
                "kapso": {"direction": "outbound", "status": "delivered"},
            }
        }
    ).encode()
    read = json.dumps(
        {"message": {"id": "wamid.status.1", "kapso": {"direction": "outbound", "status": "read"}}}
    ).encode()
    await KapsoService.stage_event(db_session, test_patient.clinic_id, delivered, {})
    await db_session.commit()
    await KapsoService.process_staged_events(db_session)

    await db_session.refresh(sent)
    assert sent.status == "delivered"
    assert sent.delivered_at is not None
    assert sent.read_at is None

    await KapsoService.stage_event(db_session, test_patient.clinic_id, read, {})
    await db_session.commit()
    await KapsoService.process_staged_events(db_session)

    await db_session.refresh(sent)
    assert sent.status == "read"
    assert sent.delivered_at is not None
    assert sent.read_at is not None


@pytest.mark.asyncio
async def test_two_clinics_with_overlapping_message_id_no_collision(
    db_session: AsyncSession, test_patient
):
    """Two clinics' inbound events sharing the same provider message id
    (an edge case, but the dedup index is (clinic_id, dedup_key) composite,
    never global) must each be recorded independently."""
    other_clinic = await _second_clinic(db_session)

    shared_wamid = "wamid.shared.across.clinics"
    raw_a = json.dumps(
        _inbound_item(shared_wamid, test_patient.phone, "clinic A's message")
    ).encode()
    raw_b = json.dumps(_inbound_item(shared_wamid, "+34699999999", "clinic B's message")).encode()

    await KapsoService.stage_event(db_session, test_patient.clinic_id, raw_a, {})
    await KapsoService.stage_event(db_session, other_clinic.id, raw_b, {})
    await db_session.commit()
    await KapsoService.process_staged_events(db_session)

    msgs = (
        (
            await db_session.execute(
                select(CommunicationMessage).where(CommunicationMessage.dedup_key == shared_wamid)
            )
        )
        .scalars()
        .all()
    )
    assert len(msgs) == 2
    assert {m.clinic_id for m in msgs} == {test_patient.clinic_id, other_clinic.id}
    assert {m.body_text for m in msgs} == {"clinic A's message", "clinic B's message"}
