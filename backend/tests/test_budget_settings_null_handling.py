"""Regression for GitHub #383/#384 (Schemathesis finding): PATCH
/auth/clinic/settings/budget crashed with a raw 500 - int() argument
must be a string, a bytes-like object or a real number, not 'NoneType'
- the moment clinic.settings held an explicit ``null`` for
budget_expiry_days/plan_auto_close_days_after_expiry.

Two independent fixes, both covered here:
1. The PATCH handler now drops explicit-null values from the payload
   before merging into clinic.settings, so a client can never persist
   one in the first place (the field's own ge=7/le=180 constraint is
   never applied by Pydantic to the None branch of ``int | None``, so
   validation alone can't catch this).
2. _read_budget_settings defends against a value that is ALREADY
   stored as null (e.g. from data written before this fix shipped)
   falling back to the documented default instead of crashing.
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient

from app.core.auth.models import Clinic

BUDGET_SETTINGS = "/api/v1/auth/clinic/settings/budget"


@pytest.mark.asyncio
async def test_explicit_null_is_ignored_not_persisted(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    # A real client omitting a field is already safe (exclude_unset);
    # this proves an *explicit* null for a constrained field is treated
    # the same way, not persisted verbatim.
    resp = await client.patch(
        BUDGET_SETTINGS,
        json={"budget_expiry_days": None, "budget_reminders_enabled": True},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["budget_expiry_days"] == 30
    assert data["budget_reminders_enabled"] is True


@pytest.mark.asyncio
async def test_pre_existing_null_in_settings_falls_back_to_default(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, db_session
) -> None:
    # Simulate data already corrupted by the pre-fix bug (or written by
    # any other path) directly, bypassing the now-guarded PATCH handler.
    test_clinic.settings = {
        **(test_clinic.settings or {}),
        "budget_expiry_days": None,
        "plan_auto_close_days_after_expiry": None,
    }
    db_session.add(test_clinic)
    await db_session.commit()

    resp = await client.get(BUDGET_SETTINGS, headers=auth_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["budget_expiry_days"] == 30
    assert data["plan_auto_close_days_after_expiry"] == 30


@pytest.mark.asyncio
async def test_a_real_value_still_persists_and_round_trips(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    resp = await client.patch(
        BUDGET_SETTINGS,
        json={"budget_expiry_days": 45},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["budget_expiry_days"] == 45

    again = await client.get(BUDGET_SETTINGS, headers=auth_headers)
    assert again.json()["data"]["budget_expiry_days"] == 45
