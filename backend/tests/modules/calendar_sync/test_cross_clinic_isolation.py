"""Cross-clinic isolation for CalendarConnection / CalendarEventMapping.

Mirrors the style of the cross-clinic isolation tests elsewhere in this
suite (e.g. `tests/modules/payroll/test_payroll.py`): a connection and its
tokens created in one clinic must never be visible to a caller scoped to
another clinic, whether queried directly through the service layer or
through the HTTP API.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.core.auth.models import Clinic, ClinicMembership, User
from app.core.auth.service import hash_password
from app.modules.calendar_sync.models import CalendarConnection
from app.modules.calendar_sync.service import CalendarSyncService


async def _make_clinic(db) -> Clinic:
    clinic = Clinic(
        id=uuid4(),
        name="Other Clinic",
        tax_id=f"B{uuid4().hex[:8]}",
        address={"street": "Otra", "city": "Madrid"},
        settings={"slot_duration_min": 15},
    )
    db.add(clinic)
    await db.commit()
    return clinic


async def _make_user_with_membership(db, clinic_id, role="admin") -> User:
    user = User(
        email=f"other-{uuid4().hex[:8]}@test.clinic",
        password_hash=hash_password("TestPass1234"),
        first_name="Other",
        last_name="User",
    )
    db.add(user)
    await db.flush()
    db.add(ClinicMembership(user_id=user.id, clinic_id=clinic_id, role=role))
    await db.commit()
    return user


@pytest.mark.asyncio
async def test_service_layer_scopes_connection_by_clinic(db_session, test_clinic):
    other_clinic = await _make_clinic(db_session)
    user = await _make_user_with_membership(db_session, other_clinic.id)

    connection = CalendarConnection(
        clinic_id=other_clinic.id,
        user_id=user.id,
        provider="google",
        status="connected",
        access_token_encrypted="secret-access-token",
        refresh_token_encrypted="secret-refresh-token",
    )
    db_session.add(connection)
    await db_session.commit()

    # Same user id, but looked up under test_clinic (the WRONG clinic) —
    # must find nothing, even though a row for that user id exists.
    found = await CalendarSyncService.get_connection(db_session, test_clinic.id, user.id, "google")
    assert found is None

    # Looked up under the correct clinic, it's there.
    found_correctly = await CalendarSyncService.get_connection(
        db_session, other_clinic.id, user.id, "google"
    )
    assert found_correctly is not None


@pytest.mark.asyncio
async def test_http_settings_never_leaks_another_clinics_connection(
    client, auth_headers, test_clinic, db_session
):
    other_clinic = await _make_clinic(db_session)
    other_user = await _make_user_with_membership(db_session, other_clinic.id)

    db_session.add(
        CalendarConnection(
            clinic_id=other_clinic.id,
            user_id=other_user.id,
            provider="google",
            status="connected",
            access_token_encrypted="secret-access-token",
            refresh_token_encrypted="secret-refresh-token",
            external_calendar_id="other-clinic-calendar",
        )
    )
    await db_session.commit()

    resp = await client.get("/api/v1/calendar_sync/settings", headers=auth_headers)
    assert resp.status_code == 200
    body = resp.text
    assert "other-clinic-calendar" not in body
    assert "secret-access-token" not in body

    google = {p["provider"]: p for p in resp.json()["data"]["providers"]}["google"]
    assert google["connection"] is None


@pytest.mark.asyncio
async def test_disconnect_cannot_touch_another_clinics_connection(
    client, auth_headers, test_clinic, db_session
):
    other_clinic = await _make_clinic(db_session)
    other_user = await _make_user_with_membership(db_session, other_clinic.id)

    connection = CalendarConnection(
        clinic_id=other_clinic.id,
        user_id=other_user.id,
        provider="google",
        status="connected",
        access_token_encrypted="secret-access-token",
        refresh_token_encrypted="secret-refresh-token",
    )
    db_session.add(connection)
    await db_session.commit()

    # The requesting user (test_clinic's admin) has no connection of their
    # own — the endpoint must 404, never touch the other clinic's row.
    resp = await client.delete("/api/v1/calendar_sync/google/connection", headers=auth_headers)
    assert resp.status_code == 404

    await db_session.refresh(connection)
    assert connection.status == "connected"
