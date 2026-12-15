"""Communications Repair Program Stage 2: POST /templates/preview.

Preview must render exactly like a real send (active override, else the
file-backed default) and must never persist, activate, enqueue, or send
anything.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.modules.notifications.models import CommunicationMessage, NotificationTemplate

PREVIEW_URL = "/api/v1/notifications/templates/preview"


async def _message_count(db_session: AsyncSession) -> int:
    return (
        await db_session.execute(select(func.count()).select_from(CommunicationMessage))
    ).scalar_one()


@pytest.mark.asyncio
async def test_preview_with_no_context_uses_sample_data(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    resp = await client.post(
        PREVIEW_URL,
        json={"template_key": "welcome", "locale": "en"},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["template_key"] == "welcome"
    assert data["locale"] == "en"
    assert "{{" not in data["html"]
    assert data["missing_variables"] == []


@pytest.mark.asyncio
async def test_preview_never_enqueues_or_persists(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, db_session: AsyncSession
) -> None:
    before_messages = await _message_count(db_session)
    before_templates = (
        await db_session.execute(select(func.count()).select_from(NotificationTemplate))
    ).scalar_one()

    resp = await client.post(
        PREVIEW_URL,
        json={
            "template_key": "invoice_sent",
            "locale": "en",
            "unsaved_html": "<p>draft {{ patient_name }}</p>",
            "unsaved_subject": "draft subject",
        },
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text

    after_messages = await _message_count(db_session)
    after_templates = (
        await db_session.execute(select(func.count()).select_from(NotificationTemplate))
    ).scalar_one()
    assert after_messages == before_messages
    assert after_templates == before_templates


@pytest.mark.asyncio
async def test_preview_renders_unsaved_draft_without_touching_real_override(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, db_session: AsyncSession
) -> None:
    override = NotificationTemplate(
        clinic_id=test_clinic.id,
        channel="email",
        template_key="welcome",
        locale="en",
        subject="Saved subject",
        body_html="<p>Saved body for {{ patient_name }}</p>",
        is_system=False,
        is_active=True,
    )
    db_session.add(override)
    await db_session.commit()
    await db_session.refresh(override)

    resp = await client.post(
        PREVIEW_URL,
        json={
            "template_key": "welcome",
            "locale": "en",
            "unsaved_html": "<p>DRAFT CONTENT {{ patient_name }}</p>",
        },
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert "DRAFT CONTENT" in data["html"]
    # The saved row on disk must be completely untouched.
    await db_session.refresh(override)
    assert override.body_html == "<p>Saved body for {{ patient_name }}</p>"


@pytest.mark.asyncio
async def test_preview_with_no_unsaved_fields_resolves_active_override(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, db_session: AsyncSession
) -> None:
    override = NotificationTemplate(
        clinic_id=test_clinic.id,
        channel="email",
        template_key="treatment_completed",
        locale="en",
        subject="Custom subject {{ patient_name }}",
        body_html="<p>Custom override body</p>",
        is_system=False,
        is_active=True,
    )
    db_session.add(override)
    await db_session.commit()

    resp = await client.post(
        PREVIEW_URL,
        json={"template_key": "treatment_completed", "locale": "en"},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert "Custom override body" in data["html"]


@pytest.mark.asyncio
async def test_preview_isolated_across_clinics(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, db_session: AsyncSession
) -> None:
    other_clinic = Clinic(
        id=uuid4(),
        name="Other Clinic",
        tax_id="B99999998",
        address={"street": "x", "city": "y"},
        settings={},
    )
    db_session.add(other_clinic)
    await db_session.commit()

    other_override = NotificationTemplate(
        clinic_id=other_clinic.id,
        channel="email",
        template_key="budget_accepted",
        locale="en",
        subject="Other clinic subject",
        body_html="<p>Other clinic's private override content</p>",
        is_system=False,
        is_active=True,
    )
    db_session.add(other_override)
    await db_session.commit()

    resp = await client.post(
        PREVIEW_URL,
        json={"template_key": "budget_accepted", "locale": "en"},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert "Other clinic's private override" not in data["html"]


@pytest.mark.asyncio
async def test_preview_reports_missing_required_variables(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    resp = await client.post(
        PREVIEW_URL,
        json={"template_key": "welcome", "locale": "en", "context": {}},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert "patient_name" in data["missing_variables"]


@pytest.mark.asyncio
async def test_preview_arabic_locale_renders_rtl(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    resp = await client.post(
        PREVIEW_URL,
        json={"template_key": "welcome", "locale": "ar"},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert 'dir="rtl"' in data["html"]


@pytest.mark.asyncio
async def test_preview_custom_template_key_with_no_catalog_entry(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, db_session: AsyncSession
) -> None:
    """Arbitrary custom template keys (not one of the 22 catalog keys)
    must stay previewable -- binding requirement #2."""
    custom = NotificationTemplate(
        clinic_id=test_clinic.id,
        channel="email",
        template_key="my_custom_clinic_announcement",
        locale="en",
        subject="Custom announcement",
        body_html="<p>Custom clinic-specific content, no catalog entry</p>",
        is_system=False,
        is_active=True,
    )
    db_session.add(custom)
    await db_session.commit()

    resp = await client.post(
        PREVIEW_URL,
        json={"template_key": "my_custom_clinic_announcement", "locale": "en"},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert "Custom clinic-specific content" in data["html"]


@pytest.mark.asyncio
async def test_preview_unknown_template_key_with_no_override_is_404(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    resp = await client.post(
        PREVIEW_URL,
        json={"template_key": "totally_unknown_key_xyz", "locale": "en"},
        headers=auth_headers,
    )
    assert resp.status_code == 404
