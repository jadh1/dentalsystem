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
    CalendarEventAlreadyExistsError,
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
    supports_client_event_id = True
    supports_transaction_id = False

    def __init__(self):
        self.calendars = [CalendarInfo(id="primary", summary="Primary", is_primary=True)]
        self.created: list[tuple[str, CalendarEventData]] = []
        self.updated: list[tuple[str, CalendarEventData]] = []
        self.deleted: list[str] = []
        self.list_calendars_error: Exception | None = None
        self.refresh_result: TokenRefreshResult | None = None
        self._next_id = 0
        self._by_client_id: dict[str, CalendarEventData] = {}
        self.last_transaction_id: str | None = None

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

    async def create_event(
        self, *, access_token, calendar_id, event, event_id=None, transaction_id=None
    ):
        if event_id is not None and event_id in self._by_client_id:
            raise CalendarEventAlreadyExistsError(f"id already exists: {event_id}")
        self._next_id += 1
        ext_id = event_id or f"ext-{self._next_id}"
        self.created.append((ext_id, event))
        self.last_transaction_id = transaction_id
        if event_id is not None:
            self._by_client_id[event_id] = event
        return ext_id

    async def get_event(self, *, access_token, calendar_id, external_event_id):
        return self._by_client_id.get(external_event_id)

    async def update_event(self, *, access_token, calendar_id, external_event_id, event):
        self.updated.append((external_event_id, event))

    async def delete_event(self, *, access_token, calendar_id, external_event_id):
        self.deleted.append(external_event_id)
        # A real provider frees the id on deletion — a later create_event
        # with the same (deterministic, mapping-derived) id must succeed
        # as a genuine create, not an AlreadyExists adoption of the
        # just-deleted event (GitHub #72, DF-71).
        self._by_client_id.pop(external_event_id, None)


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


@pytest.mark.asyncio
async def test_reconnect_reconciles_mappings_left_stale_while_disconnected(
    db_session, test_clinic, fake_adapter
):
    """GitHub #107 (DF-106): an appointment cancelled while the account was
    disconnected left its mapping frozen `synced` (disconnected
    connections never get picked up by `mark_pending_for_appointment`'s
    "connected"/"error" filter, and `dispatch_pending` only ever selects
    `pending`/`failed` rows) — so the stale external event stayed visible
    indefinitely once reconnected, unless some unrelated future edit on
    the same appointment happened to touch it. Reconnecting the same
    account must reconcile every existing mapping against current
    appointment state on its own."""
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
    await CalendarSyncService.mark_pending_for_appointment(
        db_session, clinic_id=test_clinic.id, professional_id=user.id, appointment_id=appt.id
    )
    await db_session.commit()
    await CalendarSyncService.dispatch_pending(db_session)
    mapping = (await db_session.execute(select(CalendarEventMapping))).scalar_one()
    assert mapping.sync_status == "synced"
    synced_event_id = mapping.external_event_id

    await CalendarSyncService.disconnect(db_session, test_clinic.id, user.id, "google")

    # The appointment is cancelled while disconnected — reconciliation
    # must not fire (no transmission while disconnected is the explicit
    # contract), so the mapping stays exactly as it was.
    appt.status = "cancelled"
    await db_session.commit()
    await CalendarSyncService.mark_pending_for_appointment(
        db_session, clinic_id=test_clinic.id, professional_id=user.id, appointment_id=appt.id
    )
    await db_session.commit()
    await db_session.refresh(mapping)
    assert mapping.sync_status == "synced", "must not reopen a disconnected connection's mapping"
    assert fake_adapter.deleted == []

    # Reconnect the same account.
    await CalendarSyncService.complete_connect(
        db_session,
        "google",
        clinic_id=test_clinic.id,
        user_id=user.id,
        code="c2",
        state=sign_state(clinic_id=test_clinic.id, user_id=user.id, provider="google"),
    )
    await db_session.refresh(mapping)
    assert mapping.sync_status == "pending", "reconnection must reopen stale mappings on its own"

    # The next dispatch tick resolves it correctly against the (now
    # cancelled) appointment's real state — no other event needed.
    await CalendarSyncService.dispatch_pending(db_session)
    await db_session.refresh(mapping)
    assert mapping.sync_status == "skipped"
    assert fake_adapter.deleted == [synced_event_id]


@pytest.mark.asyncio
async def test_reconnect_does_not_touch_mappings_already_queued(
    db_session, test_clinic, fake_adapter
):
    """A mapping already `pending`/`failed` at reconnect time must be left
    alone — reconciliation must not clobber work a concurrent dispatch
    tick might already be mid-flight on."""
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
    mapping = CalendarEventMapping(
        appointment_id=appt.id,
        connection_id=connection.id,
        clinic_id=test_clinic.id,
        sync_status="failed",
        last_error="some prior transient error",
        attempts=3,
    )
    db_session.add(mapping)
    await db_session.commit()

    await CalendarSyncService.disconnect(db_session, test_clinic.id, user.id, "google")
    await CalendarSyncService.complete_connect(
        db_session,
        "google",
        clinic_id=test_clinic.id,
        user_id=user.id,
        code="c2",
        state=sign_state(clinic_id=test_clinic.id, user_id=user.id, provider="google"),
    )

    await db_session.refresh(mapping)
    assert mapping.sync_status == "failed"
    assert mapping.attempts == 3
    assert mapping.last_error == "some prior transient error"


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
async def test_attempts_reset_on_success_so_repeated_reschedules_never_exhaust_the_budget(
    db_session, test_clinic, fake_adapter
):
    """GitHub #69 (DF-68): attempts only ever incremented, never reset —
    a creation plus four successful updates consumed the default budget
    of five permanently (max_attempts=5), so a later, genuinely new
    change (e.g. a cancellation) stayed pending forever instead of being
    picked up by dispatch_pending's `attempts < max_attempts` filter."""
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

    # Initial create + five successful reschedules — one more sync cycle
    # than the default max_attempts, which would have exhausted an
    # unreset counter.
    for _ in range(6):
        await CalendarSyncService.mark_pending_for_appointment(
            db_session, clinic_id=test_clinic.id, professional_id=user.id, appointment_id=appt.id
        )
        await db_session.commit()
        attempted = await CalendarSyncService.dispatch_pending(db_session)
        assert attempted == 1

    mapping = (await db_session.execute(select(CalendarEventMapping))).scalar_one()
    assert mapping.sync_status == "synced"
    assert mapping.attempts == 0

    # A later cancellation must still be picked up — not silently stuck
    # pending because the budget was already spent.
    appt.status = "cancelled"
    await db_session.commit()
    await CalendarSyncService.mark_pending_for_appointment(
        db_session, clinic_id=test_clinic.id, professional_id=user.id, appointment_id=appt.id
    )
    await db_session.commit()
    attempted = await CalendarSyncService.dispatch_pending(db_session)
    assert attempted == 1
    await db_session.refresh(mapping)
    assert mapping.sync_status == "skipped"
    assert len(fake_adapter.deleted) == 1


@pytest.mark.asyncio
async def test_repeated_provider_failures_still_stop_at_max_attempts(
    db_session, test_clinic, fake_adapter
):
    """The reset-on-success fix must not weaken the opposite case: a
    mapping that genuinely keeps failing (no success ever resets it)
    still stops being retried once it exhausts max_attempts."""
    from app.modules.calendar_sync.adapters.base import CalendarProviderAdapterError

    async def _always_fails(
        *, access_token, calendar_id, event, event_id=None, transaction_id=None
    ):
        raise CalendarProviderAdapterError("boom")

    fake_adapter.create_event = _always_fails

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

    for _ in range(5):
        attempted = await CalendarSyncService.dispatch_pending(db_session)
        assert attempted == 1

    mapping = (await db_session.execute(select(CalendarEventMapping))).scalar_one()
    assert mapping.attempts == 5
    assert mapping.sync_status == "failed"

    # Budget exhausted — the next tick must not pick it up at all.
    attempted = await CalendarSyncService.dispatch_pending(db_session)
    assert attempted == 0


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
async def test_dispatch_commits_per_row_not_once_per_batch(db_session, test_clinic, fake_adapter):
    """Bug A2 (calendar_sync's own instance of the ambiguous-acceptance
    defect class): the single commit used to sit outside the whole batch
    loop. A crash anywhere mid-batch rolled back every row processed so
    far in that tick — including rows whose adapter.create_event() had
    already succeeded against the real provider, risking a duplicate
    external event on retry. Commits must happen per row, bounding a
    crash's blast radius to at most the one row in flight — verified
    structurally here by counting actual commit calls across a 3-row
    batch, not inferred from the code."""
    import unittest.mock as mock

    user = await _make_user(db_session, test_clinic.id)
    connection = await CalendarSyncService.complete_connect(
        db_session,
        "google",
        clinic_id=test_clinic.id,
        user_id=user.id,
        code="c",
        state=sign_state(clinic_id=test_clinic.id, user_id=user.id, provider="google"),
    )
    for i in range(3):
        appt = Appointment(
            id=uuid4(),
            clinic_id=test_clinic.id,
            professional_id=user.id,
            start_time=datetime(2026, 12, 1, 10 + i, 0, tzinfo=UTC),
            end_time=datetime(2026, 12, 1, 10 + i, 30, tzinfo=UTC),
            treatment_type="Cleaning",
            status="scheduled",
        )
        db_session.add(appt)
        await db_session.flush()
        db_session.add(
            CalendarEventMapping(
                appointment_id=appt.id,
                connection_id=connection.id,
                clinic_id=test_clinic.id,
                sync_status="pending",
            )
        )
    await db_session.commit()

    with mock.patch.object(db_session, "commit", wraps=db_session.commit) as commit_spy:
        attempted = await CalendarSyncService.dispatch_pending(db_session)

    assert attempted == 3
    assert commit_spy.call_count == 3, "must commit once per row, not once for the whole batch"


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
    # GitHub #69 (DF-68): a success resets attempts to 0 (a fresh retry
    # budget for the next genuinely new change) rather than leaving the
    # incremented count — see test_attempts_reset_on_success_so_repeated_
    # reschedules_never_exhaust_the_budget for the full regression.
    assert mapping.attempts == 0


@pytest.mark.asyncio
async def test_event_title_never_discloses_treatment_type(db_session, test_clinic, fake_adapter):
    """GitHub #28 (DF-27): the title is commonly surfaced separately from
    the description (shared calendars, notification previews, synced
    devices) — it must stay generic on both create and update payloads,
    never the appointment's own treatment_type."""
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
    assert appt.treatment_type == "Cleaning"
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

    created_event = fake_adapter.created[0][1]
    assert created_event.summary == "Dentisflow appointment"
    assert "Cleaning" not in created_event.summary

    mapping = (await db_session.execute(select(CalendarEventMapping))).scalar_one()
    mapping.sync_status = "pending"
    await db_session.commit()

    await CalendarSyncService.dispatch_pending(db_session)

    updated_event = fake_adapter.updated[0][1]
    assert updated_event.summary == "Dentisflow appointment"
    assert "Cleaning" not in updated_event.summary


@pytest.mark.asyncio
async def test_dispatch_reconciles_ambiguous_create_via_stable_id(
    db_session, test_clinic, fake_adapter
):
    """Bug A2 closure: simulates the crash scenario directly — the
    create actually succeeded on the provider (Google, which supports a
    caller-chosen id) but the local commit never happened, so the row
    is retried from scratch, with the identical deterministic id. The
    second attempt must adopt the already-created event, never create a
    second one."""
    from app.modules.calendar_sync.service import _stable_client_event_id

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
    mapping = CalendarEventMapping(
        appointment_id=appt.id,
        connection_id=connection.id,
        clinic_id=test_clinic.id,
        sync_status="pending",
    )
    db_session.add(mapping)
    await db_session.commit()

    # Simulate: a prior attempt's create_event() already succeeded on
    # the provider with this row's deterministic id, but the crash
    # happened before external_event_id was ever persisted locally —
    # mapping is still exactly as it was before any attempt.
    deterministic_id = _stable_client_event_id(mapping.id)
    fake_adapter._by_client_id[deterministic_id] = object()  # "exists on the provider"
    fake_adapter.created.append((deterministic_id, "prior-crashed-attempt"))

    attempted = await CalendarSyncService.dispatch_pending(db_session)
    assert attempted == 1
    # The adapter's create_event must have been asked for the SAME id
    # again, and must not have been allowed to silently create a second
    # event — the fake raises CalendarEventAlreadyExistsError for that,
    # which only correct reconciliation code survives.
    assert len(fake_adapter.created) == 1, "must not create a second, duplicate event"

    await db_session.refresh(mapping)
    assert mapping.sync_status == "synced"
    assert mapping.external_event_id == deterministic_id


@pytest.mark.asyncio
async def test_dispatch_passes_transaction_id_for_outlook_capable_adapter(
    db_session, test_clinic, fake_adapter
):
    """Closure pass: a provider with supports_transaction_id=True (the
    Outlook shape) must receive a stable, mapping-derived transaction_id
    on create — the durable identity established before the external
    call, per Microsoft's own documented retry-dedup purpose for this
    field. A provider without the capability (Google, supports_client_event_id
    instead) must not receive one."""
    fake_adapter.supports_client_event_id = False
    fake_adapter.supports_transaction_id = True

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
    mapping = CalendarEventMapping(
        appointment_id=appt.id,
        connection_id=connection.id,
        clinic_id=test_clinic.id,
        sync_status="pending",
    )
    db_session.add(mapping)
    await db_session.commit()

    await CalendarSyncService.dispatch_pending(db_session)

    assert fake_adapter.last_transaction_id == str(mapping.id)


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


@pytest.mark.asyncio
async def test_dispatch_reconciles_calendar_selection_change(db_session, test_clinic, fake_adapter):
    """Phase 2 closure (calendar-selection-change gap): a connection's
    external_calendar_id changing after an event was created against the
    old one must never be targeted with update_event (which would send
    the new calendar an id that belongs to the old one). The old event
    must be deleted from the OLD calendar, and a fresh one created
    against the NEW calendar — verified across two dispatch ticks (the
    reconciliation tick, then the create tick)."""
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
            # Confirmed precondition gap (disclosed in the closure-pass
            # report, not silently worked around): no existing endpoint
            # lets a user change a connection's selected calendar after
            # initial connect, so nothing in the live app would actually
            # re-open a `synced` mapping to `pending` today. This test
            # exercises the dispatcher's own reconciliation logic in
            # isolation by constructing the row a future "change
            # calendar" feature would need to produce — `pending` +
            # the stale event id + the OLD synced_calendar_id — rather
            # than relying on dispatch_pending's claim query to find a
            # `synced` row (it never selects `synced` rows by design).
            sync_status="pending",
            external_event_id="ext-on-old-calendar",
            synced_calendar_id="old-calendar-id",
        )
    )
    await db_session.commit()

    # The user picked a different calendar in settings (today: no real
    # code path does this — simulated directly, see comment above).
    connection.external_calendar_id = "new-calendar-id"
    await db_session.commit()

    # Tick 1: reconciliation — old event deleted, mapping reset to pending.
    await CalendarSyncService.dispatch_pending(db_session)
    assert fake_adapter.deleted == ["ext-on-old-calendar"]
    assert fake_adapter.updated == [], "must never update with the new calendar's id"

    mapping = (await db_session.execute(select(CalendarEventMapping))).scalar_one()
    assert mapping.sync_status == "pending"
    assert mapping.external_event_id is None
    assert mapping.synced_calendar_id is None

    # Tick 2: fresh create against the new calendar.
    await CalendarSyncService.dispatch_pending(db_session)
    assert len(fake_adapter.created) == 1
    await db_session.refresh(mapping)
    assert mapping.sync_status == "synced"
    assert mapping.synced_calendar_id == "new-calendar-id"
    assert mapping.external_event_id == fake_adapter.created[0][0]


@pytest.mark.asyncio
async def test_calendar_selection_change_cleanup_failure_preserves_the_stale_reference(
    db_session, test_clinic, fake_adapter
):
    """GitHub #106 (DF-105): a transient failure deleting the stale event
    on the FORMER calendar must not discard the only record needed to
    retry that cleanup. Before the fix, the failure was caught and
    logged, then `external_event_id`/`synced_calendar_id` were cleared
    and the mapping marked `pending` anyway — the next tick created a
    SECOND event on the new calendar while the first one stayed
    orphaned on the old one (two visible visits for one appointment)."""
    from app.modules.calendar_sync.adapters.base import CalendarProviderAdapterError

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
    mapping = CalendarEventMapping(
        appointment_id=appt.id,
        connection_id=connection.id,
        clinic_id=test_clinic.id,
        sync_status="pending",
        external_event_id="ext-on-old-calendar",
        synced_calendar_id="old-calendar-id",
    )
    db_session.add(mapping)
    await db_session.commit()

    connection.external_calendar_id = "new-calendar-id"
    await db_session.commit()

    async def flaky_delete(*, access_token, calendar_id, external_event_id):
        raise CalendarProviderAdapterError("Google Calendar returned HTTP 503: temporary")

    fake_adapter.delete_event = flaky_delete

    await CalendarSyncService.dispatch_pending(db_session)

    await db_session.refresh(mapping)
    assert mapping.sync_status == "failed"
    assert "503" in mapping.last_error
    # The only record of the stale event must survive the failure —
    # nothing to clean up or retry against otherwise.
    assert mapping.external_event_id == "ext-on-old-calendar"
    assert mapping.synced_calendar_id == "old-calendar-id"
    assert fake_adapter.created == [], "must never create a second event while cleanup is pending"

    # A later successful retry completes the reconciliation normally.
    fake_adapter.delete_event = FakeAdapter.delete_event.__get__(fake_adapter)
    mapping.attempts = 0  # the sole failure above must not exhaust the retry budget for this test
    await db_session.commit()
    await CalendarSyncService.dispatch_pending(db_session)
    await db_session.refresh(mapping)
    assert mapping.sync_status == "pending"
    assert mapping.external_event_id is None
    assert mapping.synced_calendar_id is None
    assert fake_adapter.deleted == ["ext-on-old-calendar"]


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
            # Set like a real synced mapping always would be (create_event's
            # own path always pairs external_event_id with the calendar it
            # was created on, see test below for why this specific field
            # matters — GitHub #27, DF-26).
            synced_calendar_id=connection.external_calendar_id,
        )
    )
    await db_session.commit()

    await CalendarSyncService.dispatch_pending(db_session)

    assert fake_adapter.deleted == ["ext-to-delete"]
    mapping = (await db_session.execute(select(CalendarEventMapping))).scalar_one()
    assert mapping.sync_status == "skipped"


@pytest.mark.asyncio
async def test_cancellation_deletes_from_the_calendar_the_event_actually_lives_on(
    db_session, test_clinic, fake_adapter
):
    """GitHub #27 (DF-26): if the connection's selected calendar changed
    AFTER the event was created, cancelling (or reassigning) must still
    delete it from the calendar it was actually created on
    (``mapping.synced_calendar_id``) -- never from
    ``connection.external_calendar_id``, today's active selection. Before
    the fix, a cancellation landing after a calendar-selection change
    tried to delete an id that only ever existed on the OLD calendar, by
    asking the NEW one for it -- the real stale event stayed visible on
    the original calendar."""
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
            external_event_id="ext-on-old-calendar",
            synced_calendar_id="old-calendar-id",
        )
    )
    await db_session.commit()

    # The user picked a different calendar in settings since the event
    # was created -- the active selection now differs from where the
    # event actually lives.
    connection.external_calendar_id = "new-calendar-id"
    await db_session.commit()

    deleted_against: list[str] = []

    async def _tracking_delete(*, access_token, calendar_id, external_event_id):
        deleted_against.append(calendar_id)

    fake_adapter.delete_event = _tracking_delete

    await CalendarSyncService.dispatch_pending(db_session)

    assert deleted_against == ["old-calendar-id"], (
        "must delete from the calendar the event was actually created on, "
        "never from the connection's current calendar selection"
    )
    mapping = (await db_session.execute(select(CalendarEventMapping))).scalar_one()
    assert mapping.sync_status == "skipped"
    assert mapping.external_event_id is None
    assert mapping.synced_calendar_id is None


# --------------------------------------------------------------------------- #
# Bug A4 — professional reassignment left a stale, never-deleted mapping in
# the original professional's calendar. The originally-proposed fix (carry
# the previous professional_id through the event payload) was confirmed
# insufficient: without reconciling the OLD mapping back to `pending`, the
# dispatcher's query (`status IN (pending, failed)`) never re-selects an
# already-`synced` row at all, payload or no payload. The corrected fix is
# two-part: mark_pending_for_appointment reconciles every existing mapping
# for the appointment (not only the new professional's), and _dispatch_one
# compares connection.user_id against the appointment's CURRENT
# professional_id on every tick.
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_reassignment_deletes_old_professionals_event_not_update(
    db_session, test_clinic, fake_adapter
):
    """The old professional's already-synced external event must be
    DELETED on reassignment, never updated with the new professional's
    patient data — updating would actively leak the reassigned
    appointment's current details into a calendar it no longer belongs
    to, which is worse than merely leaving it stale."""
    prof_a = await _make_user(db_session, test_clinic.id)
    prof_b = await _make_user(db_session, test_clinic.id)
    conn_a = await CalendarSyncService.complete_connect(
        db_session,
        "google",
        clinic_id=test_clinic.id,
        user_id=prof_a.id,
        code="c",
        state=sign_state(clinic_id=test_clinic.id, user_id=prof_a.id, provider="google"),
    )
    conn_b = await CalendarSyncService.complete_connect(
        db_session,
        "google",
        clinic_id=test_clinic.id,
        user_id=prof_b.id,
        code="c",
        state=sign_state(clinic_id=test_clinic.id, user_id=prof_b.id, provider="google"),
    )
    appt = await _make_appointment(db_session, test_clinic.id, prof_a.id)

    # Appointment originally synced to professional A's calendar.
    await CalendarSyncService.mark_pending_for_appointment(
        db_session, clinic_id=test_clinic.id, professional_id=prof_a.id, appointment_id=appt.id
    )
    await db_session.commit()
    await CalendarSyncService.dispatch_pending(db_session)
    assert len(fake_adapter.created) == 1
    mapping_a = (
        await db_session.execute(
            select(CalendarEventMapping).where(CalendarEventMapping.connection_id == conn_a.id)
        )
    ).scalar_one()
    assert mapping_a.sync_status == "synced"
    assert mapping_a.external_event_id is not None

    # Reassign to professional B — the appointment row itself changes
    # first (the real trigger), then the event handler's reconciliation
    # runs against that already-updated row (mirrors agenda/service.py's
    # actual order: the write commits, then appointment.updated fires).
    appt.professional_id = prof_b.id
    await db_session.commit()
    await CalendarSyncService.mark_pending_for_appointment(
        db_session, clinic_id=test_clinic.id, professional_id=prof_b.id, appointment_id=appt.id
    )
    await db_session.commit()

    deleted_event_id = mapping_a.external_event_id
    attempted = await CalendarSyncService.dispatch_pending(db_session)
    assert attempted == 2  # A's stale mapping + B's new one, same tick

    await db_session.refresh(mapping_a)
    assert mapping_a.sync_status == "skipped"
    assert fake_adapter.deleted == [deleted_event_id]
    assert fake_adapter.updated == [], "must never update the old professional's event"
    # GitHub #72 (DF-71): must not keep pointing at an event the provider
    # has already discarded — a later return to professional A would
    # otherwise try to update it and fail forever instead of creating a
    # fresh one.
    assert mapping_a.external_event_id is None
    assert mapping_a.synced_calendar_id is None

    mapping_b = (
        await db_session.execute(
            select(CalendarEventMapping).where(CalendarEventMapping.connection_id == conn_b.id)
        )
    ).scalar_one()
    assert mapping_b.sync_status == "synced"
    assert len(fake_adapter.created) == 2  # A's original create + B's new one


@pytest.mark.asyncio
async def test_return_to_previous_professional_creates_a_fresh_event(
    db_session, test_clinic, fake_adapter
):
    """GitHub #72 (DF-71): A -> B -> A. Before the fix, A's mapping kept
    its now-deleted `external_event_id`/`synced_calendar_id` across the
    skip, so reopening it on the return to A fell into the `update`
    branch against an id the provider had already discarded — permanently
    `failed`, never falling back to `create`, so the appointment was never
    restored on A's calendar."""
    prof_a = await _make_user(db_session, test_clinic.id)
    prof_b = await _make_user(db_session, test_clinic.id)
    conn_a = await CalendarSyncService.complete_connect(
        db_session,
        "google",
        clinic_id=test_clinic.id,
        user_id=prof_a.id,
        code="c",
        state=sign_state(clinic_id=test_clinic.id, user_id=prof_a.id, provider="google"),
    )
    await CalendarSyncService.complete_connect(
        db_session,
        "google",
        clinic_id=test_clinic.id,
        user_id=prof_b.id,
        code="c",
        state=sign_state(clinic_id=test_clinic.id, user_id=prof_b.id, provider="google"),
    )
    appt = await _make_appointment(db_session, test_clinic.id, prof_a.id)

    # A -> B: A's event is created, then deleted on reassignment.
    await CalendarSyncService.mark_pending_for_appointment(
        db_session, clinic_id=test_clinic.id, professional_id=prof_a.id, appointment_id=appt.id
    )
    await db_session.commit()
    await CalendarSyncService.dispatch_pending(db_session)

    appt.professional_id = prof_b.id
    await db_session.commit()
    await CalendarSyncService.mark_pending_for_appointment(
        db_session, clinic_id=test_clinic.id, professional_id=prof_b.id, appointment_id=appt.id
    )
    await db_session.commit()
    await CalendarSyncService.dispatch_pending(db_session)

    mapping_a = (
        await db_session.execute(
            select(CalendarEventMapping).where(CalendarEventMapping.connection_id == conn_a.id)
        )
    ).scalar_one()
    assert mapping_a.sync_status == "skipped"
    assert mapping_a.external_event_id is None, "must not keep pointing at the deleted event"
    created_before_return = len(fake_adapter.created)

    # B -> A: reopen A's mapping and dispatch again.
    appt.professional_id = prof_a.id
    await db_session.commit()
    await CalendarSyncService.mark_pending_for_appointment(
        db_session, clinic_id=test_clinic.id, professional_id=prof_a.id, appointment_id=appt.id
    )
    await db_session.commit()
    await CalendarSyncService.dispatch_pending(db_session)

    await db_session.refresh(mapping_a)
    assert mapping_a.sync_status == "synced", mapping_a.last_error
    assert mapping_a.external_event_id is not None
    assert len(fake_adapter.created) == created_before_return + 1
    assert fake_adapter.updated == [], "must never try to update the discarded old event"


@pytest.mark.asyncio
async def test_two_workers_interleaved_after_first_commit_never_double_dispatch(
    db_session, test_clinic, fake_adapter
):
    """GitHub #73 (DF-72): the old code claimed a WHOLE batch with one
    ``FOR UPDATE SKIP LOCKED`` SELECT, then committed per row inside the
    loop. The first commit ends that transaction — releasing the lock on
    EVERY row in the batch, not just the one just processed — while the
    loop still holds the other rows as plain Python objects with no lock
    at all and would go on to dispatch them regardless of what a second
    worker did with them in the meantime.

    Drives two real, independent sessions against two real rows. Worker 1
    is paused (via a monkeypatched seam) right after it finishes row 1 —
    the exact window the old code's lock was already released in but had
    not yet reached row 2. Worker 2 runs its own full dispatch_pending in
    that window and claims row 2 to completion. Worker 1 then resumes and
    reaches row 2 itself: with the fix, it must re-claim (and find
    nothing left to claim — worker 2 already resolved it), not blindly
    dispatch its stale, unlocked reference and create a duplicate event.
    """
    import asyncio

    from app.database import async_session_maker

    user1 = await _make_user(db_session, test_clinic.id)
    user2 = await _make_user(db_session, test_clinic.id)
    conn1 = await CalendarSyncService.complete_connect(
        db_session,
        "google",
        clinic_id=test_clinic.id,
        user_id=user1.id,
        code="c",
        state=sign_state(clinic_id=test_clinic.id, user_id=user1.id, provider="google"),
    )
    conn2 = await CalendarSyncService.complete_connect(
        db_session,
        "google",
        clinic_id=test_clinic.id,
        user_id=user2.id,
        code="c",
        state=sign_state(clinic_id=test_clinic.id, user_id=user2.id, provider="google"),
    )
    appt1 = await _make_appointment(db_session, test_clinic.id, user1.id)
    appt2 = await _make_appointment(db_session, test_clinic.id, user2.id)
    mapping1 = CalendarEventMapping(
        appointment_id=appt1.id,
        connection_id=conn1.id,
        clinic_id=test_clinic.id,
        sync_status="pending",
    )
    mapping2 = CalendarEventMapping(
        appointment_id=appt2.id,
        connection_id=conn2.id,
        clinic_id=test_clinic.id,
        sync_status="pending",
    )
    db_session.add_all([mapping1, mapping2])
    await db_session.commit()

    real_claim = CalendarSyncService._claim_and_dispatch_one
    worker1_paused_after_row1 = asyncio.Event()
    worker2_done = asyncio.Event()
    already_paused = False

    async def patched_claim(db, mapping_id):
        nonlocal already_paused
        claimed = await real_claim(db, mapping_id)
        if claimed and not already_paused:
            # Just finished and committed the FIRST row this worker
            # claimed — pause here, before this worker's loop reaches its
            # next candidate, so worker 2 can run its own full dispatch
            # in this window. Deliberately not tied to a specific
            # mapping id: which row sorts first is a DB tie-break detail
            # (both share the same commit timestamp), not something this
            # test should depend on.
            already_paused = True
            worker1_paused_after_row1.set()
            await worker2_done.wait()
        return claimed

    CalendarSyncService._claim_and_dispatch_one = staticmethod(patched_claim)
    session2 = async_session_maker()
    try:

        async def run_worker1():
            async with async_session_maker() as session1:
                return await CalendarSyncService.dispatch_pending(session1, limit=2)

        async def run_worker2():
            await worker1_paused_after_row1.wait()
            attempted = await CalendarSyncService.dispatch_pending(session2, limit=2)
            worker2_done.set()
            return attempted

        attempted1, attempted2 = await asyncio.gather(run_worker1(), run_worker2())
    finally:
        CalendarSyncService._claim_and_dispatch_one = real_claim
        await session2.close()

    # Worker 2 claimed row 2 entirely on its own; worker 1's own re-claim
    # attempt for row 2 (after resuming) correctly found nothing left.
    assert attempted1 == 1
    assert attempted2 == 1

    await db_session.refresh(mapping1)
    await db_session.refresh(mapping2)
    assert mapping1.sync_status == "synced"
    assert mapping2.sync_status == "synced"
    # The real bug symptom: exactly one create_event call per mapping,
    # never two for the same one.
    assert len(fake_adapter.created) == 2


@pytest.mark.asyncio
async def test_repeated_reassignment_converges_correctly(db_session, test_clinic, fake_adapter):
    """A -> B -> C: each step's reconciliation must be idempotent and
    correct regardless of how many times it has already run."""
    prof_a = await _make_user(db_session, test_clinic.id)
    prof_b = await _make_user(db_session, test_clinic.id)
    prof_c = await _make_user(db_session, test_clinic.id)
    for prof in (prof_a, prof_b, prof_c):
        await CalendarSyncService.complete_connect(
            db_session,
            "google",
            clinic_id=test_clinic.id,
            user_id=prof.id,
            code="c",
            state=sign_state(clinic_id=test_clinic.id, user_id=prof.id, provider="google"),
        )
    appt = await _make_appointment(db_session, test_clinic.id, prof_a.id)

    for prof in (prof_a, prof_b, prof_c):
        appt.professional_id = prof.id
        await db_session.commit()
        await CalendarSyncService.mark_pending_for_appointment(
            db_session, clinic_id=test_clinic.id, professional_id=prof.id, appointment_id=appt.id
        )
        await db_session.commit()
        await CalendarSyncService.dispatch_pending(db_session)

    mappings = (await db_session.execute(select(CalendarEventMapping))).scalars().all()
    by_status = {}
    for m in mappings:
        by_status.setdefault(m.sync_status, 0)
        by_status[m.sync_status] += 1
    # A and B's mappings end up skipped (deleted externally); only C's
    # (the current owner) is synced.
    assert by_status.get("synced") == 1
    assert by_status.get("skipped") == 2
    assert len(fake_adapter.deleted) == 2


@pytest.mark.asyncio
async def test_dispatch_marks_failed_on_provider_error(db_session, test_clinic, fake_adapter):
    from app.modules.calendar_sync.adapters.base import CalendarProviderAdapterError

    async def boom(*, access_token, calendar_id, event, event_id=None, transaction_id=None):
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
