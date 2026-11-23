"""Pre-cutover load verification (Phase 4): webhook ack latency under
realistic concurrent traffic, and staged-event processor backlog/recovery.

Safe and isolated by construction, not by convention:
- Runs entirely against the isolated TEST_DATABASE_URL (same guarantee as
  every other test in this suite — see app/core/db_safety.py).
- Deliberately does NOT use the shared-session `client` fixture (it
  serializes all requests onto one AsyncSession, which would make this a
  test of lock contention on a single connection, not real concurrency).
  Instead it drives the ASGI app directly through independent per-request
  sessions (`app.database.get_db`, uninverted) — the same production code
  path, pointed at the test database by conftest's own redirect.
- No outbound send is ever attempted — this file only drives the inbound
  `/webhook` endpoint and the inbound processor. No real Kapso credentials,
  no network egress, no live WhatsApp message.
- All patient-shaped data (names, phone numbers, message bodies) is
  synthetic, generated in this file.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import math
import time
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.core.auth.models import Clinic
from app.core.email.encryption import encrypt_password
from app.database import engine as app_engine
from app.main import app
from app.modules.notifications.models import CommunicationMessage
from app.modules.whatsapp_kapso.models import WhatsappKapsoSettings
from app.modules.whatsapp_kapso.service import KapsoService

WEBHOOK = "/api/v1/whatsapp_kapso/webhook"
KAPSO_ACK_DEADLINE_SECONDS = 10.0  # Kapso pauses delivery past this (module CLAUDE.md).

# Comfortably under the webhook route's `120/minute` limiter (shared across
# all clinics — Kapso's own egress is one source, so the limiter is
# correctly global, not per-clinic; a load test must respect it rather
# than work around it).
_REQUEST_COUNT = 90
_CLINIC_COUNT = 5


@pytest.fixture(autouse=True)
def _quiet_sql_echo():
    """This dev container runs with ``ENVIRONMENT=development``, which
    bakes ``echo=True`` into the engine at import time (app/database.py) —
    a local-dev convenience that logs every SQL statement. Under this
    file's concurrency that logging itself dominates wall-clock time,
    measuring the test's own stdout instead of the webhook's real
    latency. Production runs with ``ENVIRONMENT=production`` and no SQL
    echo; this fixture reproduces that for an honest measurement here,
    restoring the original setting afterward (other tests in the suite
    may rely on the echo for local debugging)."""
    original = app_engine.echo
    app_engine.echo = False
    yield
    app_engine.echo = original


def _percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    k = (len(sorted_values) - 1) * (pct / 100)
    lo, hi = math.floor(k), math.ceil(k)
    if lo == hi:
        return sorted_values[int(k)]
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (k - lo)


def _signed(payload: dict, secret: str) -> tuple[bytes, str]:
    raw = json.dumps(payload).encode()
    sig = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return raw, sig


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


async def _make_clinics(db_session, n: int) -> list[tuple[Clinic, WhatsappKapsoSettings, str]]:
    """Each clinic gets its own phone_number_id + webhook secret — exactly
    how distinct real clinics are distinguished on one shared webhook URL."""
    out = []
    for i in range(n):
        clinic = Clinic(
            id=uuid4(),
            name=f"Load Test Clinic {i}",
            tax_id=f"B{i:08d}",
            address={"street": "Test St", "city": "Madrid"},
            settings={"slot_duration_min": 15},
        )
        db_session.add(clinic)
        secret = f"load-test-secret-{i}"
        settings_row = WhatsappKapsoSettings(
            clinic_id=clinic.id,
            api_key_encrypted=encrypt_password("k"),
            phone_number_id=f"LOADPNID{i}",
            webhook_secret_encrypted=encrypt_password(secret),
            is_active=True,
        )
        db_session.add(settings_row)
        out.append((clinic, settings_row, secret))
    await db_session.commit()
    return out


def _build_requests(clinics: list[tuple[Clinic, WhatsappKapsoSettings, str]]) -> list[dict]:
    """Mix of unique single messages, intentional exact duplicates, and
    batch envelopes, spread across every clinic — the three shapes real
    Kapso traffic actually takes."""
    requests = []
    n_clinics = len(clinics)

    # 60 unique single-message deliveries, round-robined across clinics.
    for i in range(60):
        clinic, settings_row, secret = clinics[i % n_clinics]
        payload = _inbound_item(f"wamid.load.unique.{i}", f"+3460000{i:04d}", f"message {i}")
        payload["phone_number_id"] = settings_row.phone_number_id
        raw, sig = _signed(payload, secret)
        requests.append(
            {"raw": raw, "sig": sig, "kind": "unique", "wamid": f"wamid.load.unique.{i}"}
        )

    # 15 exact duplicates of 15 of the unique ones above — same clinic,
    # same bytes, same signature, fired again (a genuine re-delivery).
    for i in range(15):
        clinic, settings_row, secret = clinics[i % n_clinics]
        payload = _inbound_item(f"wamid.load.unique.{i}", f"+3460000{i:04d}", f"message {i}")
        payload["phone_number_id"] = settings_row.phone_number_id
        raw, sig = _signed(payload, secret)
        requests.append(
            {"raw": raw, "sig": sig, "kind": "duplicate", "wamid": f"wamid.load.unique.{i}"}
        )

    # 15 batch envelopes (3 items each) — one request, 3 distinct messages.
    for i in range(15):
        clinic, settings_row, secret = clinics[i % n_clinics]
        batch = {
            "batch": True,
            "data": [
                _inbound_item(f"wamid.load.batch.{i}.1", f"+3461{i:05d}", "batch item 1"),
                _inbound_item(f"wamid.load.batch.{i}.2", f"+3461{i:05d}", "batch item 2"),
                _inbound_item(f"wamid.load.batch.{i}.3", f"+3461{i:05d}", "batch item 3"),
            ],
        }
        # Batches don't carry phone_number_id at the envelope level in the
        # legacy payload shape used here (it's per-message in production,
        # but the webhook route itself only reads the envelope's top-level
        # phone_number_id for routing) — route by clinic via the top level.
        batch["phone_number_id"] = settings_row.phone_number_id
        raw, sig = _signed(batch, secret)
        requests.append(
            {
                "raw": raw,
                "sig": sig,
                "kind": "batch",
                "wamid": f"wamid.load.batch.{i}",
                "headers": {"X-Webhook-Batch": "true"},
            }
        )
    return requests


@pytest.mark.asyncio
async def test_webhook_ack_latency_under_concurrent_multi_clinic_load(db_session):
    clinics = await _make_clinics(db_session, _CLINIC_COUNT)
    requests = _build_requests(clinics)
    assert len(requests) == _REQUEST_COUNT

    transport = ASGITransport(app=app)

    async def _fire(req: dict) -> tuple[int, float]:
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            headers = {"X-Webhook-Signature": req["sig"], **req.get("headers", {})}
            start = time.perf_counter()
            resp = await ac.post(WEBHOOK, content=req["raw"], headers=headers)
            elapsed = time.perf_counter() - start
            return resp.status_code, elapsed

    results = await asyncio.gather(*(_fire(r) for r in requests))

    statuses = [s for s, _ in results]
    latencies = sorted(e for _, e in results)

    # Measured p50/p95/max here run ~0.5-4.5s in this sandboxed environment
    # for 90 truly concurrent requests — confirmed (via a bare SELECT-1
    # version of this same test) to be dominated by the shared engine's
    # connection-pool queuing (pool_size=10 + max_overflow=20 = 30
    # concurrent slots; 90 requests means ~3 queuing waves), not by
    # per-request handler work. That pool size is the actual production
    # config (app/database.py), so this is a genuine measurement of this
    # deployment shape under a deliberately aggressive single-process
    # burst — still comfortably under Kapso's 10s deadline even so. A
    # production deployment expecting sustained bursts above ~30
    # concurrent webhook deliveries should size the pool (or run more
    # app instances) accordingly.
    p50 = _percentile(latencies, 50)
    p95 = _percentile(latencies, 95)
    p99 = _percentile(latencies, 99)
    worst = latencies[-1]
    print(
        f"\n[load] {len(requests)} concurrent webhook POSTs across {_CLINIC_COUNT} clinics "
        f"(unique={sum(1 for r in requests if r['kind'] == 'unique')}, "
        f"duplicate={sum(1 for r in requests if r['kind'] == 'duplicate')}, "
        f"batch={sum(1 for r in requests if r['kind'] == 'batch')})\n"
        f"[load] p50={p50 * 1000:.1f}ms  p95={p95 * 1000:.1f}ms  "
        f"p99={p99 * 1000:.1f}ms  max={worst * 1000:.1f}ms"
    )

    assert all(s == 200 for s in statuses), f"non-200 responses: {statuses}"
    assert worst < KAPSO_ACK_DEADLINE_SECONDS, (
        f"slowest ack {worst:.2f}s exceeds Kapso's {KAPSO_ACK_DEADLINE_SECONDS}s deadline"
    )

    # Correctness under load, not just speed: 60 unique + 45 batch items =
    # 105 distinct messages recorded; the 15 duplicate re-deliveries must
    # not have produced extra rows. Post-cutover the webhook only stages
    # (see router.py) — this single explicit tick is what actually
    # drains everything the load above just staged.
    await KapsoService.process_staged_events(db_session, limit=200, per_clinic_limit=200)
    count = (
        await db_session.execute(
            select(func.count())
            .select_from(CommunicationMessage)
            .where(CommunicationMessage.dedup_key.like("wamid.load.%"))
        )
    ).scalar_one()
    assert count == 60 + 45, f"expected 105 distinct messages recorded under load, got {count}"


@pytest.mark.asyncio
async def test_processor_drains_a_sudden_backlog_and_recovers(db_session, test_patient):
    """Simulates the processor having fallen behind (an outage, a slow
    tick) by staging a large backlog directly, then measures how it
    recovers once ticks resume — distinct from the HTTP-latency test
    above, which never lets a backlog accumulate."""
    backlog_size = 300
    for i in range(backlog_size):
        raw = json.dumps(
            _inbound_item(f"wamid.backlog.{i}", test_patient.phone, f"backlog msg {i}")
        ).encode()
        await KapsoService.stage_event(db_session, test_patient.clinic_id, raw, {})
    await db_session.commit()

    start = time.perf_counter()
    ticks = 0
    drained = 0
    tick_times = []
    while drained < backlog_size and ticks < 200:
        tick_start = time.perf_counter()
        processed = await KapsoService.process_staged_events(db_session, limit=50)
        tick_times.append(time.perf_counter() - tick_start)
        drained += processed
        ticks += 1
        if processed == 0:
            break
    total = time.perf_counter() - start

    print(
        f"\n[backlog] drained {drained}/{backlog_size} events in {ticks} tick(s), "
        f"{total:.2f}s total, {total / max(ticks, 1) * 1000:.1f}ms/tick avg, "
        f"{drained / total:.0f} events/sec"
    )

    assert drained == backlog_size, f"backlog did not fully drain: {drained}/{backlog_size}"
    assert max(tick_times) < KAPSO_ACK_DEADLINE_SECONDS, (
        "a single drain tick must stay well under the webhook's own ack "
        "deadline — this job runs independently of the HTTP path, but a "
        "tick this slow would indicate the same DB contention could stall it"
    )
