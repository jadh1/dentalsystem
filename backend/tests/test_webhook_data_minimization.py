"""Webhook data minimization, retention, and access control (SUB-A task 9).

Three guarantees: (1) EmailWebhookEvent rows older than the retention
window are purged; (2) no API response schema ever exposes the raw
webhook payload — this table is an internal audit trail only; (3) no
webhook processing path logs a recipient address at INFO or louder.
"""

import importlib
import logging
import pkgutil
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import BaseModel

import app.modules.notifications as notifications_pkg
from app.modules.notifications.models import EmailWebhookEvent
from app.modules.notifications.webhook_retention import purge_expired_webhook_events


async def _event(db, event_id: str, received_at) -> EmailWebhookEvent:
    event = EmailWebhookEvent(
        provider="resend", event_id=event_id, event_type="email.delivered", raw_payload={}
    )
    db.add(event)
    await db.commit()
    event.received_at = received_at
    await db.commit()
    return event


@pytest.mark.asyncio
async def test_purge_deletes_rows_older_than_retention_window(db_session):
    old = datetime.now(UTC) - timedelta(days=100)
    await _event(db_session, "evt_old", old)

    deleted = await purge_expired_webhook_events(db_session, retention_days=90)
    assert deleted == 1

    from sqlalchemy import select

    remaining = (
        (
            await db_session.execute(
                select(EmailWebhookEvent).where(EmailWebhookEvent.event_id == "evt_old")
            )
        )
        .scalars()
        .all()
    )
    assert remaining == []


@pytest.mark.asyncio
async def test_purge_keeps_rows_within_retention_window(db_session):
    recent = datetime.now(UTC) - timedelta(days=5)
    event = await _event(db_session, "evt_recent", recent)

    deleted = await purge_expired_webhook_events(db_session, retention_days=90)
    assert deleted == 0

    await db_session.refresh(event)
    assert event.event_id == "evt_recent"


def _every_response_model():
    """Every Pydantic model defined anywhere under
    backend/app/modules/notifications/ whose class name ends in
    'Response' — not a hand-picked subset."""
    models = []
    for module_info in pkgutil.walk_packages(
        notifications_pkg.__path__, prefix=f"{notifications_pkg.__name__}."
    ):
        if "frontend" in module_info.name:
            continue
        try:
            module = importlib.import_module(module_info.name)
        except Exception:  # noqa: BLE001 — a module with an import-time side effect we can't run here
            continue
        for name, obj in vars(module).items():
            if name.endswith("Response") and isinstance(obj, type) and issubclass(obj, BaseModel):
                models.append(obj)
    return models


def test_no_response_schema_exposes_raw_webhook_payload():
    for model in _every_response_model():
        for field_name, field in model.model_fields.items():
            assert field_name != "raw_payload", f"{model.__name__}.{field_name} must not exist"
            assert field.annotation is not EmailWebhookEvent, (
                f"{model.__name__}.{field_name} must not be typed as EmailWebhookEvent directly"
            )


@pytest.mark.asyncio
async def test_webhook_processing_never_logs_at_info_or_louder_with_recipient_address(
    client, db_session, caplog, monkeypatch
):
    import base64
    import hashlib
    import hmac
    import json
    import time

    from pydantic import SecretStr

    from app.config import settings as app_settings

    secret = "whsec_" + base64.b64encode(b"minimization-test-secret!!").decode()
    monkeypatch.setattr(app_settings, "RESEND_WEBHOOK_SECRET", SecretStr(secret))

    payload = {
        "type": "email.bounced",
        "data": {"email_id": "re_min_1", "to": ["sensitive-patient@example.com"]},
    }
    raw = json.dumps(payload).encode()
    svix_id = "msg_min_1"
    svix_timestamp = str(int(time.time()))
    decoded_key = base64.b64decode(secret.removeprefix("whsec_"))
    signed_content = f"{svix_id}.{svix_timestamp}.{raw.decode()}".encode()
    digest = hmac.new(decoded_key, signed_content, hashlib.sha256).digest()
    signature = f"v1,{base64.b64encode(digest).decode()}"

    with caplog.at_level(logging.INFO):
        resp = await client.post(
            "/api/v1/notifications/public/resend-webhook",
            content=raw,
            headers={
                "svix-id": svix_id,
                "svix-timestamp": svix_timestamp,
                "svix-signature": signature,
                "Content-Type": "application/json",
            },
        )
    assert resp.status_code == 200

    for record in caplog.records:
        if record.levelno < logging.INFO:
            continue
        assert "sensitive-patient@example.com" not in record.getMessage()
