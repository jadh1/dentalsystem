"""GitHub #110 (DF-109): a connected calendar account with failing
appointment writes must not report "ok" just because the OAuth
connection itself is authenticated.

`calendar_integration_health` used to group only `CalendarConnection
.status` — a provider rejecting every appointment write (not an auth
failure, so `connection.status` never moves off "connected") was
invisible to this card. Now also rolls up `CalendarEventMapping
.sync_status` for connected accounts: a still-retrying failure degrades
the card, one that exhausted its retry budget reports "error".
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, User
from app.modules.agenda.models import Appointment
from app.modules.calendar_sync.integration_health import calendar_integration_health
from app.modules.calendar_sync.models import CalendarConnection, CalendarEventMapping


async def _connection(db: AsyncSession, clinic: Clinic, user_id, **overrides) -> CalendarConnection:
    conn = CalendarConnection(
        clinic_id=clinic.id,
        user_id=user_id,
        provider="google",
        status="connected",
        access_token_encrypted="enc",
        refresh_token_encrypted="enc",
        **overrides,
    )
    db.add(conn)
    await db.flush()
    return conn


async def _appointment(db: AsyncSession, clinic: Clinic, professional_id) -> Appointment:
    start = datetime.now(UTC) + timedelta(hours=1)
    appt = Appointment(
        id=uuid4(),
        clinic_id=clinic.id,
        professional_id=professional_id,
        start_time=start,
        end_time=start + timedelta(hours=1),
    )
    db.add(appt)
    await db.flush()
    return appt


async def _mapping(
    db: AsyncSession,
    clinic: Clinic,
    appointment: Appointment,
    connection: CalendarConnection,
    **overrides,
) -> CalendarEventMapping:
    mapping = CalendarEventMapping(
        appointment_id=appointment.id,
        connection_id=connection.id,
        clinic_id=clinic.id,
        **overrides,
    )
    db.add(mapping)
    await db.flush()
    return mapping


@pytest.mark.asyncio
async def test_connected_account_with_still_retrying_failure_degrades(db_session, test_clinic):
    user = (await db_session.execute(select(User.id).limit(1))).scalars().first()
    conn = await _connection(db_session, test_clinic, user)
    appt = await _appointment(db_session, test_clinic, user)
    await _mapping(
        db_session, test_clinic, appt, conn, sync_status="failed", attempts=1, max_attempts=5
    )
    await db_session.commit()

    status = await calendar_integration_health(db_session, test_clinic.id)
    assert status.state == "degraded"
    assert status.reason_code == "calendar.degraded_sync_failures"


@pytest.mark.asyncio
async def test_connected_account_with_exhausted_retries_reports_error(db_session, test_clinic):
    user = (await db_session.execute(select(User.id).limit(1))).scalars().first()
    conn = await _connection(db_session, test_clinic, user)
    appt = await _appointment(db_session, test_clinic, user)
    await _mapping(
        db_session, test_clinic, appt, conn, sync_status="failed", attempts=5, max_attempts=5
    )
    await db_session.commit()

    status = await calendar_integration_health(db_session, test_clinic.id)
    assert status.state == "error"
    assert status.reason_code == "calendar.error_sync_retries_exhausted"


@pytest.mark.asyncio
async def test_connected_account_with_synced_mapping_only_reports_ok(db_session, test_clinic):
    user = (await db_session.execute(select(User.id).limit(1))).scalars().first()
    conn = await _connection(db_session, test_clinic, user)
    appt = await _appointment(db_session, test_clinic, user)
    await _mapping(db_session, test_clinic, appt, conn, sync_status="synced")
    await db_session.commit()

    status = await calendar_integration_health(db_session, test_clinic.id)
    assert status.state == "ok"


@pytest.mark.asyncio
async def test_reconnecting_alone_never_counts_as_a_successful_sync(db_session, test_clinic):
    """GitHub #110: `complete_connect`'s OAuth success stamps
    `last_connected_at`, never `last_synced_at` — a plain reconnect with
    zero appointments ever synced must not show recent sync activity."""
    user = (await db_session.execute(select(User.id).limit(1))).scalars().first()
    conn = await _connection(db_session, test_clinic, user, last_connected_at=datetime.now(UTC))
    await db_session.commit()
    assert conn.last_synced_at is None

    status = await calendar_integration_health(db_session, test_clinic.id)
    assert status.last_activity_at is None
