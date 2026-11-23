"""Cutover-blocker follow-up (round 2): the webhook must durably stage
every authenticated, valid delivery — admission control (durable
staging) and throughput control (how fast a clinic's backlog drains) are
different concerns, and only the second may ever be bounded per clinic.

Round 1 replaced a globally-shared, IP-keyed 120/minute limiter with a
*per-clinic* 120/minute HTTP-layer limiter. That was still wrong: it
could still 429 a clinic's own legitimate, correctly-signed delivery
(violating "an authenticated event is always durably staged"), and it
ran before signature verification, so an unauthenticated requester could
exhaust a real clinic's quota using nothing but its (non-secret)
`phone_number_id`. Round 2 removes the per-clinic HTTP-layer check
entirely — per-clinic throughput now lives only in the async processor's
existing `per_clinic_limit` fairness cap (see
test_scheduler_throughput.py) — leaving only a generic, non-clinic-
specific abuse floor at the door.

The limiter is disabled under TESTING (app/core/auth/router.py: `not
settings.TESTING`) for every other test in this suite — explicitly
re-enabled here, scoped to this file, to exercise the real behavior.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.core.auth.models import Clinic
from app.core.auth.router import limiter
from app.core.email.encryption import encrypt_password
from app.main import app
from app.modules.whatsapp_kapso.models import WhatsappKapsoInboundEvent, WhatsappKapsoSettings

WEBHOOK = "/api/v1/whatsapp_kapso/webhook"


@pytest.fixture
def real_rate_limiter():
    """Scoped re-enable + a clean in-memory counter, restored after."""
    original = limiter.enabled
    limiter.enabled = True
    limiter.reset()
    yield limiter
    limiter.reset()
    limiter.enabled = original


def _signed(payload: dict, secret: str) -> tuple[bytes, str]:
    raw = json.dumps(payload).encode()
    sig = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return raw, sig


async def _make_clinics(db_session, n: int):
    out = []
    for i in range(n):
        clinic = Clinic(
            id=uuid4(),
            name=f"RateLimit Test Clinic {i}",
            tax_id=f"B9{i:07d}",
            address={"street": "Test St", "city": "Valencia"},
            settings={},
        )
        db_session.add(clinic)
        secret = f"rl-secret-{i}"
        settings_row = WhatsappKapsoSettings(
            clinic_id=clinic.id,
            api_key_encrypted=encrypt_password("k"),
            phone_number_id=f"RLPNID{i}",
            webhook_secret_encrypted=encrypt_password(secret),
            is_active=True,
        )
        db_session.add(settings_row)
        out.append((clinic, settings_row, secret))
    await db_session.commit()
    return out


def _payload(wamid: str, phone_number_id: str) -> dict:
    return {
        "message": {
            "id": wamid,
            "from": "+34600000000",
            "type": "text",
            "text": {"body": "hi"},
            "kapso": {"direction": "inbound", "content": "hi"},
        },
        "phone_number_id": phone_number_id,
    }


@pytest.mark.asyncio
async def test_160_valid_deliveries_for_one_clinic_all_staged_without_quota_429s(
    db_session, real_rate_limiter
):
    """The exact regression the architecture requires: well past the OLD
    (both round-1 shared and round-1 per-clinic) 120/minute numbers, a
    single clinic's valid, correctly-signed traffic is never refused —
    every one of the 160 is durably staged, none 429'd, none duplicated."""
    clinics = await _make_clinics(db_session, 1)
    clinic, settings_row, secret = clinics[0]
    transport = ASGITransport(app=app)
    results = []
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        for i in range(160):
            payload = _payload(f"wamid.rl.160.{i}", settings_row.phone_number_id)
            raw, sig = _signed(payload, secret)
            resp = await ac.post(WEBHOOK, content=raw, headers={"X-Webhook-Signature": sig})
            results.append(resp.status_code)

    assert all(s == 200 for s in results), f"expected all 200, got: {set(results)}"

    staged = await db_session.scalar(
        select(func.count())
        .select_from(WhatsappKapsoInboundEvent)
        .where(WhatsappKapsoInboundEvent.clinic_id == clinic.id)
    )
    assert staged == 160, (
        "every valid delivery must be durably staged exactly once — no loss, no dup"
    )


@pytest.mark.asyncio
async def test_concurrent_second_clinic_is_unaffected_by_the_first(db_session, real_rate_limiter):
    """Concurrent valid deliveries for a second clinic, fired while the
    first clinic is mid-flood, must be entirely unaffected — there is no
    shared clinic-level budget left for one to exhaust."""
    clinics = await _make_clinics(db_session, 2)
    (clinic_a, settings_a, secret_a), (clinic_b, settings_b, secret_b) = clinics
    transport = ASGITransport(app=app)

    async def _flood_a():
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            out = []
            for i in range(150):
                payload = _payload(f"wamid.rl.concurrent.a.{i}", settings_a.phone_number_id)
                raw, sig = _signed(payload, secret_a)
                resp = await ac.post(WEBHOOK, content=raw, headers={"X-Webhook-Signature": sig})
                out.append(resp.status_code)
            return out

    async def _send_b():
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            out = []
            for i in range(20):
                payload = _payload(f"wamid.rl.concurrent.b.{i}", settings_b.phone_number_id)
                raw, sig = _signed(payload, secret_b)
                resp = await ac.post(WEBHOOK, content=raw, headers={"X-Webhook-Signature": sig})
                out.append(resp.status_code)
            return out

    results_a, results_b = await asyncio.gather(_flood_a(), _send_b())

    assert all(s == 200 for s in results_a)
    assert all(s == 200 for s in results_b)

    staged_b = await db_session.scalar(
        select(func.count())
        .select_from(WhatsappKapsoInboundEvent)
        .where(WhatsappKapsoInboundEvent.clinic_id == clinic_b.id)
    )
    assert staged_b == 20


@pytest.mark.asyncio
async def test_invalid_signatures_targeting_a_clinic_cannot_exhaust_its_allowance(
    db_session, real_rate_limiter
):
    """The specific vector round 1 missed: garbage requests carrying a
    REAL clinic's (non-secret) phone_number_id but a WRONG signature
    must (a) never be staged, (b) never get 200, and (c) never cost that
    clinic's own subsequent legitimate deliveries anything — there is no
    per-clinic HTTP-layer allowance left for unauthenticated traffic to
    spend in the first place."""
    clinics = await _make_clinics(db_session, 1)
    clinic, settings_row, secret = clinics[0]
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        bad_results = []
        for i in range(100):
            payload = _payload(f"wamid.rl.attack.{i}", settings_row.phone_number_id)
            raw, _ = _signed(payload, secret)
            resp = await ac.post(
                WEBHOOK, content=raw, headers={"X-Webhook-Signature": "totally-wrong"}
            )
            bad_results.append(resp.status_code)

        # The clinic's own legitimate traffic, right after the attack.
        good_results = []
        for i in range(30):
            payload = _payload(f"wamid.rl.good.{i}", settings_row.phone_number_id)
            raw, sig = _signed(payload, secret)
            resp = await ac.post(WEBHOOK, content=raw, headers={"X-Webhook-Signature": sig})
            good_results.append(resp.status_code)

    assert all(s == 401 for s in bad_results), "forged signatures must never be accepted"
    assert all(s == 200 for s in good_results), (
        "the attack must not have cost this clinic's own legitimate traffic anything"
    )

    staged_from_attack = await db_session.scalar(
        select(func.count())
        .select_from(WhatsappKapsoInboundEvent)
        .where(WhatsappKapsoInboundEvent.clinic_id == clinic.id)
    )
    assert staged_from_attack == 30  # only the 30 legitimate ones


# "Database unavailable: retryable failure, not false acknowledgment" is
# already covered by
# test_inbound_staging.py::test_db_unavailable_at_request_time_surfaces_5xx
# (unaffected by this file's changes — the DB-unavailable path is above
# where the rate limiter runs, and this follow-up didn't touch staging
# itself) — not duplicated here.
