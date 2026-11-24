"""CalendarSyncService: connection lifecycle + outbox dispatch.

All provider calls are faked via a small in-memory adapter (no HTTP at
all here — the adapters' own wire-shape tests live in
test_google_adapter.py / test_outlook_adapter.py). This file exercises
the business logic: honest status transitions, token refresh-on-expiry,
and create/update/delete branching at dispatch time.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.auth.models import ClinicMembership, User
from app.core.email.encryption import decrypt_password
from app.modules.agenda.models import Appointment
from app.modules.calendar_sync import service as service_module
from app.modules.calendar_sync.adapters.base import (
    CalendarEventData,
    CalendarInfo,
    TokenRefreshResult,
)
from app.modules.calendar_sync.models import CalendarEventMapping
from app.modules.calendar_sync.service import CalendarSyncService, provider_configured
from app.modules.calendar_sync.state import sign_state


class FakeAdapter:
    """Controllable in-memory stand-in for a CalendarProviderAdapter."""

    provider = "google"

    def __init__(self):
        self.calendars = [CalendarInfo(id="primary", summary="Primary", is_primary=True)]
        self.created: list[tuple[str, CalendarEventData]] = []
        self.updated: list[tuple[str, CalendarEventData]] = []
        self.deleted: list[str] = []
        self.list_calendars_error: Exception | None = None
        self.refresh_result: TokenRefreshResult | None = None
        self._next_id = 0

    def build_authorization_url(self, *, state, redirect_uri):
        return f"https://provider.example/authorize?state={state}"

    async def exchange_code(self, *, code, redirect_uri):
        return TokenRefreshResult(
            access_token="AT", expires_at=datetime.now(UTC) + timedelta(hours=1), refresh_token="RT"
        )

    async def refresh_access_token(self, *, refresh_token):
        if self.refresh_result is not None:
            return self.refresh_result
        return TokenRefreshResult(
            access_token="AT2", expires_at=datetime.now(UTC) + timedelta(hours=1)
        )

    async def list_calendars(self, *, access_token):
        if self.list_calendars_error:
            raise self.list_calendars_error
        return self.calendars

    async def create_event(self, *, access_token, calendar_id, event):
        self._next_id += 1
        ext_id = f"ext-{self._next_id}"
        self.created.append((ext_id, event))
        return ext_id

    async def update_event(self, *, access_token, calendar_id, external_event_id, event):
        self.updated.append((external_event_id, event))

    async def delete_event(self, *, access_token, calendar_id, external_event_id):
        self.deleted.append(external_event_id)


@pytest.fixture
def fake_adapter(monkeypatch):
    adapter = FakeAdapter()
    monkeypatch.setattr(service_module, "get_adapter", lambda provider: adapter)
    return adapter


async def _make_user(db, clinic_id, role="dentist") -> User:
    user = User(
        email=f"staff-{uuid4().hex[:8]}@test.clinic",
        password_hash="not-a-real-hash",
        first_name="Staff",
        last_name="Member",
    )
    db.add(user)
    await db.flush()
    db.add(ClinicMembership(user_id=user.id, clinic_id=clinic_id, role=role))
    await db.commit()
    return user


async def _make_appointment(db, clinic_id, professional_id, *, status="scheduled") -> Appointment:
    appt = Appointment(
        id=uuid4(),
        clinic_id=clinic_id,
        professional_id=professional_id,
        start_time=datetime(2026, 12, 1, 10, 0, tzinfo=UTC),
        end_time=datetime(2026, 12, 1, 10, 30, tzinfo=UTC),
        treatment_type="Cleaning",
        status=status,
    )
    db.add(appt)
    await db.commit()
    return appt


# --------------------------------------------------------------- configured
def test_provider_configured_false_by_default(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "GOOGLE_CALENDAR_CLIENT_ID", "")
    monkeypatch.setattr(settings, "GOOGLE_CALENDAR_CLIENT_SECRET", "")
    assert provider_configured("google") is False


def test_provider_configured_true_when_both_set(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "GOOGLE_CALENDAR_CLIENT_ID", "id")
    monkeypatch.setattr(settings, "GOOGLE_CALENDAR_CLIENT_SECRET", "secret")
    assert provider_configured("google") is True


def test_provider_configured_rejects_unknown_provider():
    with pytest.raises(ValueError):
        provider_configured("yahoo")


# ------------------------------------------------------------------ connect
@pytest.mark.asyncio
async def test_complete_connect_marks_connected_on_success(db_session, test_clinic, fake_adapter):
    user = await _make_user(db_session, test_clinic.id)
    connection = await CalendarSyncService.complete_connect(
        db_session,
        "google",
        clinic_id=test_clinic.id,
        user_id=user.id,
        code="code",
        state=sign_state(clinic_id=test_clinic.id, user_id=user.id, provider="google"),
    )
    assert connection.status == "connected"
    assert connection.external_calendar_id == "primary"
    assert connection.last_error is None
    assert decrypt_password(connection.access_token_encrypted) == "AT"
    assert decrypt_password(connection.refresh_token_encrypted) == "RT"


@pytest.mark.asyncio
async def test_complete_connect_marks_error_when_list_calendars_fails(
    db_session, test_clinic, fake_adapter
):
    fake_adapter.list_calendars_error = RuntimeError("boom")
    from app.modules.calendar_sync.adapters.base import CalendarProviderAdapterError

    fake_adapter.list_calendars_error = CalendarProviderAdapterError("transport error")
    user = await _make_user(db_session, test_clinic.id)
    connection = await CalendarSyncService.complete_connect(
        db_session,
        "google",
        clinic_id=test_clinic.id,
        user_id=user.id,
        code="code",
        state=sign_state(clinic_id=test_clinic.id, user_id=user.id, provider="google"),
    )
    assert connection.status == "error"
    assert "transport error" in connection.last_error


@pytest.mark.asyncio
async def test_complete_connect_no_refresh_token_is_error(db_session, test_clinic, fake_adapter):
    async def exchange_without_refresh(*, code, redirect_uri):
        return TokenRefreshResult(
            access_token="AT", expires_at=datetime.now(UTC) + timedelta(hours=1), refresh_token=None
        )

    fake_adapter.exchange_code = exchange_without_refresh
    user = await _make_user(db_session, test_clinic.id)
    connection = await CalendarSyncService.complete_connect(
        db_session,
        "google",
        clinic_id=test_clinic.id,
        user_id=user.id,
        code="code",
        state=sign_state(clinic_id=test_clinic.id, user_id=user.id, provider="google"),
    )
    assert connection.status == "error"
    assert "refresh token" in connection.last_error


@pytest.mark.asyncio
async def test_disconnect_clears_tokens(db_session, test_clinic, fake_adapter):
    user = await _make_user(db_session, test_clinic.id)
    await CalendarSyncService.complete_connect(
        db_session,
        "google",
        clinic_id=test_clinic.id,
        user_id=user.id,
        code="c",
        state=sign_state(clinic_id=test_clinic.id, user_id=user.id, provider="google"),
    )
    connection = await CalendarSyncService.disconnect(db_session, test_clinic.id, user.id, "google")
    assert connection.status == "disconnected"
    assert connection.access_token_encrypted == ""
    assert connection.refresh_token_encrypted == ""


@pytest.mark.asyncio
async def test_disconnect_missing_connection_returns_none(db_session, test_clinic):
    result = await CalendarSyncService.disconnect(db_session, test_clinic.id, uuid4(), "google")
    assert result is None


# ------------------------------------------------------------ mark pending
@pytest.mark.asyncio
async def test_mark_pending_creates_one_mapping_per_active_connection(
    db_session, test_clinic, fake_adapter
):
    user = await _make_user(db_session, test_clinic.id)
    connection = await CalendarSyncService.complete_connect(
        db_session,
        "google",
        clinic_id=test_clinic.id,
        user_id=user.id,
        code="c",
        state=sign_state(clinic_id=test_clinic.id, user_id=user.id, provider="google"),
    )
    appt = await _make_appointment(db_session, test_clinic.id, user.id)

    await CalendarSyncService.mark_pending_for_appointment(
        db_session, clinic_id=test_clinic.id, professional_id=user.id, appointment_id=appt.id
    )
    await db_session.commit()

    rows = (await db_session.execute(select(CalendarEventMapping))).scalars().all()
    assert len(rows) == 1
    assert rows[0].connection_id == connection.id
    assert rows[0].sync_status == "pending"


@pytest.mark.asyncio
async def test_mark_pending_skips_disconnected_connections(db_session, test_clinic, fake_adapter):
    user = await _make_user(db_session, test_clinic.id)
    await CalendarSyncService.complete_connect(
        db_session,
        "google",
        clinic_id=test_clinic.id,
        user_id=user.id,
        code="c",
        state=sign_state(clinic_id=test_clinic.id, user_id=user.id, provider="google"),
    )
    await CalendarSyncService.disconnect(db_session, test_clinic.id, user.id, "google")
    appt = await _make_appointment(db_session, test_clinic.id, user.id)

    await CalendarSyncService.mark_pending_for_appointment(
        db_session, clinic_id=test_clinic.id, professional_id=user.id, appointment_id=appt.id
    )
    await db_session.commit()

    rows = (await db_session.execute(select(CalendarEventMapping))).scalars().all()
    assert rows == []


@pytest.mark.asyncio
async def test_mark_pending_is_idempotent(db_session, test_clinic, fake_adapter):
    user = await _make_user(db_session, test_clinic.id)
    await CalendarSyncService.complete_connect(
        db_session,
        "google",
        clinic_id=test_clinic.id,
        user_id=user.id,
        code="c",
        state=sign_state(clinic_id=test_clinic.id, user_id=user.id, provider="google"),
    )
    appt = await _make_appointment(db_session, test_clinic.id, user.id)

    for _ in range(3):
        await CalendarSyncService.mark_pending_for_appointment(
            db_session, clinic_id=test_clinic.id, professional_id=user.id, appointment_id=appt.id
        )
        await db_session.commit()

    rows = (await db_session.execute(select(CalendarEventMapping))).scalars().all()
    assert len(rows) == 1


# -------------------------------------------------------------- dispatch
@pytest.mark.asyncio
async def test_dispatch_creates_external_event_for_new_mapping(
    db_session, test_clinic, fake_adapter
):
    user = await _make_user(db_session, test_clinic.id)
    connection = await CalendarSyncService.complete_connect(
        db_session,
        "google",
        clinic_id=test_clinic.id,
        user_id=user.id,
        code="c",
        state=sign_state(clinic_id=test_clinic.id, user_id=user.id, provider="google"),
    )
    appt = await _make_appointment(db_session, test_clinic.id, user.id)
    db_session.add(
        CalendarEventMapping(
            appointment_id=appt.id,
            connection_id=connection.id,
            clinic_id=test_clinic.id,
            sync_status="pending",
        )
    )
    await db_session.commit()

    attempted = await CalendarSyncService.dispatch_pending(db_session)
    assert attempted == 1
    assert len(fake_adapter.created) == 1

    mapping = (await db_session.execute(select(CalendarEventMapping))).scalar_one()
    assert mapping.sync_status == "synced"
    assert mapping.external_event_id == fake_adapter.created[0][0]
    assert mapping.attempts == 1


@pytest.mark.asyncio
async def test_dispatch_updates_existing_external_event(db_session, test_clinic, fake_adapter):
    user = await _make_user(db_session, test_clinic.id)
    connection = await CalendarSyncService.complete_connect(
        db_session,
        "google",
        clinic_id=test_clinic.id,
        user_id=user.id,
        code="c",
        state=sign_state(clinic_id=test_clinic.id, user_id=user.id, provider="google"),
    )
    appt = await _make_appointment(db_session, test_clinic.id, user.id)
    db_session.add(
        CalendarEventMapping(
            appointment_id=appt.id,
            connection_id=connection.id,
            clinic_id=test_clinic.id,
            sync_status="pending",
            external_event_id="ext-already-there",
        )
    )
    await db_session.commit()

    await CalendarSyncService.dispatch_pending(db_session)

    assert fake_adapter.updated == [("ext-already-there", fake_adapter.updated[0][1])]
    mapping = (await db_session.execute(select(CalendarEventMapping))).scalar_one()
    assert mapping.sync_status == "synced"
    assert mapping.external_event_id == "ext-already-there"


@pytest.mark.asyncio
async def test_dispatch_deletes_event_for_cancelled_appointment(
    db_session, test_clinic, fake_adapter
):
    user = await _make_user(db_session, test_clinic.id)
    connection = await CalendarSyncService.complete_connect(
        db_session,
        "google",
        clinic_id=test_clinic.id,
        user_id=user.id,
        code="c",
        state=sign_state(clinic_id=test_clinic.id, user_id=user.id, provider="google"),
    )
    appt = await _make_appointment(db_session, test_clinic.id, user.id, status="cancelled")
    db_session.add(
        CalendarEventMapping(
            appointment_id=appt.id,
            connection_id=connection.id,
            clinic_id=test_clinic.id,
            sync_status="pending",
            external_event_id="ext-to-delete",
        )
    )
    await db_session.commit()

    await CalendarSyncService.dispatch_pending(db_session)

    assert fake_adapter.deleted == ["ext-to-delete"]
    mapping = (await db_session.execute(select(CalendarEventMapping))).scalar_one()
    assert mapping.sync_status == "skipped"


@pytest.mark.asyncio
async def test_dispatch_marks_failed_on_provider_error(db_session, test_clinic, fake_adapter):
    from app.modules.calendar_sync.adapters.base import CalendarProviderAdapterError

    async def boom(*, access_token, calendar_id, event):
        raise CalendarProviderAdapterError("Google Calendar returned HTTP 500: oops")

    fake_adapter.create_event = boom

    user = await _make_user(db_session, test_clinic.id)
    connection = await CalendarSyncService.complete_connect(
        db_session,
        "google",
        clinic_id=test_clinic.id,
        user_id=user.id,
        code="c",
        state=sign_state(clinic_id=test_clinic.id, user_id=user.id, provider="google"),
    )
    appt = await _make_appointment(db_session, test_clinic.id, user.id)
    db_session.add(
        CalendarEventMapping(
            appointment_id=appt.id,
            connection_id=connection.id,
            clinic_id=test_clinic.id,
            sync_status="pending",
        )
    )
    await db_session.commit()

    await CalendarSyncService.dispatch_pending(db_session)

    mapping = (await db_session.execute(select(CalendarEventMapping))).scalar_one()
    assert mapping.sync_status == "failed"
    assert "500" in mapping.last_error
    assert mapping.attempts == 1


@pytest.mark.asyncio
async def test_dispatch_refreshes_expired_token(db_session, test_clinic, fake_adapter):
    user = await _make_user(db_session, test_clinic.id)
    connection = await CalendarSyncService.complete_connect(
        db_session,
        "google",
        clinic_id=test_clinic.id,
        user_id=user.id,
        code="c",
        state=sign_state(clinic_id=test_clinic.id, user_id=user.id, provider="google"),
    )
    # Force expiry.
    connection.token_expires_at = datetime.now(UTC) - timedelta(hours=1)
    await db_session.commit()

    fake_adapter.refresh_result = TokenRefreshResult(
        access_token="FRESH", expires_at=datetime.now(UTC) + timedelta(hours=1)
    )

    appt = await _make_appointment(db_session, test_clinic.id, user.id)
    db_session.add(
        CalendarEventMapping(
            appointment_id=appt.id,
            connection_id=connection.id,
            clinic_id=test_clinic.id,
            sync_status="pending",
        )
    )
    await db_session.commit()

    await CalendarSyncService.dispatch_pending(db_session)

    await db_session.refresh(connection)
    assert decrypt_password(connection.access_token_encrypted) == "FRESH"
    mapping = (await db_session.execute(select(CalendarEventMapping))).scalar_one()
    assert mapping.sync_status == "synced"


@pytest.mark.asyncio
async def test_dispatch_skips_when_connection_disconnected_mid_flight(
    db_session, test_clinic, fake_adapter
):
    """A mapping can still be `pending` from before the user disconnected
    (the handler that marked it pending and the disconnect click can race).
    The dispatcher must not call the provider with a cleared token."""
    user = await _make_user(db_session, test_clinic.id)
    connection = await CalendarSyncService.complete_connect(
        db_session,
        "google",
        clinic_id=test_clinic.id,
        user_id=user.id,
        code="c",
        state=sign_state(clinic_id=test_clinic.id, user_id=user.id, provider="google"),
    )
    appt = await _make_appointment(db_session, test_clinic.id, user.id)
    db_session.add(
        CalendarEventMapping(
            appointment_id=appt.id,
            connection_id=connection.id,
            clinic_id=test_clinic.id,
            sync_status="pending",
        )
    )
    await db_session.commit()

    await CalendarSyncService.disconnect(db_session, test_clinic.id, user.id, "google")

    await CalendarSyncService.dispatch_pending(db_session)

    mapping = (await db_session.execute(select(CalendarEventMapping))).scalar_one()
    assert mapping.sync_status == "skipped"
    assert fake_adapter.created == []
