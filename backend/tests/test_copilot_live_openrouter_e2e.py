"""Real, authenticated, full-stack Copilot verification (Stage 1, §2).

A provider-level "PONG" is not proof the *feature* works — the investigation
explicitly called that out (an earlier pass closed "OpenRouter" on the
strength of a balance check alone). This test drives the actual HTTP+SSE
endpoints a real clinic admin hits: session creation → provider/key
resolution → a real, low-cost OpenRouter completion → SSE streaming →
conversation/message persistence → token-usage recording → tenant
isolation. Synthetic prompt, no patient data, a tiny token ceiling.

Skipped entirely when this environment has no OpenRouter credential — it
must never fail CI/dev machines that simply haven't configured one, and it
must never be mistaken for the mocked bridge/router tests above, which
cover the same wiring without spending anything or touching the network.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings as app_settings
from app.core.auth.models import Clinic, ClinicMembership, User
from app.core.auth.service import create_access_token, hash_password
from app.modules.copilot.models import CopilotConversation, CopilotMessage

pytestmark = pytest.mark.skipif(
    not app_settings.OPENROUTER_API_KEY,
    reason="no OPENROUTER_API_KEY configured in this environment — nothing to verify against",
)

SESSIONS = "/api/v1/copilot/sessions"


async def _other_clinic_admin_headers(db_session: AsyncSession) -> dict[str, str]:
    clinic = Clinic(
        id=uuid4(),
        name="Other Clinic (tenant isolation check)",
        tax_id=f"B{uuid4().hex[:8]}",
        address={"street": "Otra", "city": "Madrid"},
        settings={"slot_duration_min": 15},
    )
    db_session.add(clinic)
    await db_session.flush()
    user = User(
        email=f"other-admin-{uuid4().hex[:8]}@test.clinic",
        password_hash=hash_password("TestPass1234"),
        first_name="Other",
        last_name="Admin",
    )
    db_session.add(user)
    await db_session.flush()
    db_session.add(ClinicMembership(user_id=user.id, clinic_id=clinic.id, role="admin"))
    await db_session.commit()
    token = create_access_token(user.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_real_chat_turn_through_the_full_authenticated_stack(
    client: AsyncClient,
    auth_headers: dict,
    db_session: AsyncSession,
    test_clinic,
    monkeypatch,
) -> None:
    # Minimal cost: a tiny ceiling, not the 4096 default.
    monkeypatch.setattr(app_settings, "COPILOT_MAX_TOKENS", 20)

    settings_resp = await client.get("/api/v1/copilot/settings", headers=auth_headers)
    assert settings_resp.json()["data"]["provider"] == "openrouter", (
        "a fresh clinic must auto-resolve OpenRouter with no manual configuration (Stage 1)"
    )

    session_resp = await client.post(SESSIONS, headers=auth_headers, json={"context": {}})
    assert session_resp.status_code == 201
    conversation_id = session_resp.json()["data"]["id"]

    msg_resp = await client.post(
        f"{SESSIONS}/{conversation_id}/messages",
        headers=auth_headers,
        json={
            "content": (
                "This is a synthetic diagnostic message, not a real patient request. "
                "Do not call any tool. Reply with exactly one word: PONG."
            )
        },
    )
    assert msg_resp.status_code == 200
    body = msg_resp.text
    assert "event: error" not in body, body
    assert "event: budget_exceeded" not in body, body
    assert "event: done" in body
    assert "event: usage" in body

    conv = await db_session.get(CopilotConversation, conversation_id)
    assert conv is not None
    assert conv.clinic_id == test_clinic.id
    assert conv.provider == "openrouter"
    # Real usage was recorded from the provider's own reported counts —
    # not fabricated, not left at zero.
    assert conv.total_input_tokens > 0
    assert conv.total_output_tokens > 0

    messages = (
        await db_session.scalars(
            select(CopilotMessage)
            .where(CopilotMessage.conversation_id == conv.id)
            .order_by(CopilotMessage.seq)
        )
    ).all()
    roles = [m.role for m in messages]
    assert "user" in roles and "assistant" in roles

    # Tenant isolation: a different clinic's admin must never see this
    # conversation, even knowing its id.
    other_headers = await _other_clinic_admin_headers(db_session)
    other_resp = await client.get(
        f"{SESSIONS}/{conversation_id}/messages", headers=other_headers
    )
    assert other_resp.status_code == 404
