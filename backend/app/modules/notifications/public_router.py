"""Public push-subscribe endpoints (no staff auth, token-bound).

Patient browser flow (T6): staff mints a single-use token
(``POST /api/v1/notifications/push/subscribe-tokens``); the patient
opens ``/p/push/<token>`` and the browser redeems it here with its
subscription. The random token (24 h, single use) is the auth — same
shape as budget public links (ADR 0006).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from limits import parse as parse_rate_limit
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.router import limiter
from app.core.email.webhook_verify import verify_resend_signature
from app.core.schemas import ApiResponse
from app.database import get_db

from .gateway import NotificationGateway
from .models import CommunicationMessage, EmailSuppression, EmailWebhookEvent
from .schemas import (
    PushPatientRedeem,
    PushSubscribed,
    PushSubscribeTokenValidate,
)
from .webhook_support import normalize_email_address

logger = logging.getLogger(__name__)

public_router = APIRouter(prefix="/public/push")


@public_router.get(
    "/subscribe/{token}",
    response_model=ApiResponse[PushSubscribeTokenValidate],
)
@limiter.limit("60/minute")
async def validate_push_subscribe_token(
    token: UUID,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PushSubscribeTokenValidate]:
    """Validate a subscribe token without consuming it (consent screen)."""
    from .channels.vapid import vapid_public_key
    from .push import PushSubscribeTokenService

    info = await PushSubscribeTokenService.validate(db, token)
    if info is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Invalid or expired subscribe token"
        )
    public_key = vapid_public_key()
    if not public_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="WebPush is not configured (DENTISFLOW_VAPID_PRIVATE_KEY)",
        )
    return ApiResponse(
        data=PushSubscribeTokenValidate(
            valid=True,
            clinic_name=info["clinic_name"],
            expires_at=info["expires_at"],
            public_key=public_key,
        )
    )


@public_router.post(
    "/subscribe/{token}",
    response_model=ApiResponse[PushSubscribed],
    status_code=status.HTTP_201_CREATED,
)
@limiter.limit("5/15minute", key_func=lambda request: str(request.path_params.get("token")))
@limiter.limit("20/hour")
async def redeem_push_subscribe_token(
    token: UUID,
    data: PushPatientRedeem,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PushSubscribed]:
    """Redeem a subscribe token with a browser subscription (no auth).

    Returns ``{subscribed: true}`` only — no ids leak to the token
    holder. Single-use is enforced atomically in the UPDATE itself.
    """
    from .push import PushSubscribeTokenService

    try:
        await PushSubscribeTokenService.redeem(
            db, token, data.endpoint, data.keys.model_dump(), user_agent=data.user_agent
        )
    except LookupError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Invalid or expired subscribe token"
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    return ApiResponse(data=PushSubscribed(subscribed=True))


# --------------------------------------------------------------------------- #
# PUBLIC Resend webhook (SUB-A task 3) — signed, idempotent, timestamp-fresh.
# No staff auth; verified by Svix-format HMAC signature.
#
# A separate router, not ``public_router`` above: that one is hardcoded to
# the push-specific prefix ``/public/push``, and this route needs a plain
# ``/public`` prefix to land at ``/api/v1/notifications/public/resend-webhook``.
# Both routers are included together in ``NotificationsModule.get_router()``.
# --------------------------------------------------------------------------- #
resend_webhook_router = APIRouter(prefix="/public")

# Generic, non-entity-specific, IP-keyed flood-protection floor, checked
# before the body is even read — mirrors whatsapp_kapso's own webhook
# rate-limit precedent exactly (its own comment explains why a per-sender
# throughput check does not belong at this layer: an authenticated
# delivery must never be refused here, only flood-protected). Reimplemented
# locally rather than imported — importing from whatsapp_kapso would be a
# cross-module dependency this module's manifest does not declare.
_WEBHOOK_IP_FLOOR = parse_rate_limit("1000/minute")

#: Injectable handler for `domain.*` events, registered by SUB-K once it
#: ships (its own domain-management plan). Kept as a plain module-level
#: variable + setter rather than a direct import so this file never
#: imports SUB-K's module (dependency-order safety) — if SUB-K hasn't
#: shipped yet, `domain.*` events are acknowledged and logged exactly
#: like any other unrecognized type.
DomainEventHandler = Callable[[str, dict, AsyncSession], Awaitable[None]]
_domain_event_handler: DomainEventHandler | None = None


def register_domain_event_handler(handler: DomainEventHandler) -> None:
    """Called by SUB-K's own module setup to receive `domain.*` events."""
    global _domain_event_handler
    _domain_event_handler = handler


async def _apply_delivery_status(
    db: AsyncSession, provider_message_id: str | None, new_status: str
) -> CommunicationMessage | None:
    """Resolve the clinic_id for ``record_delivery_status`` by looking up
    the message via ``provider_message_id`` first — the webhook payload
    itself carries no clinic context, so clinic identity is never decoded
    from it directly."""
    if not provider_message_id:
        return None
    msg = (
        await db.execute(
            select(CommunicationMessage).where(
                CommunicationMessage.provider_message_id == provider_message_id
            )
        )
    ).scalar_one_or_none()
    if msg is None:
        return None
    return await NotificationGateway.record_delivery_status(
        db, msg.clinic_id, provider_message_id, new_status, commit=False
    )


async def _upsert_suppression(db: AsyncSession, email_address: str | None, reason: str) -> None:
    if not email_address:
        return
    normalized = normalize_email_address(email_address)
    existing = (
        await db.execute(
            select(EmailSuppression).where(
                EmailSuppression.provider == "resend",
                EmailSuppression.email_address == normalized,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        db.add(
            EmailSuppression(
                clinic_id=None, provider="resend", email_address=normalized, reason=reason
            )
        )
    else:
        existing.reason = reason


async def _remove_suppression(db: AsyncSession, email_address: str | None) -> None:
    if not email_address:
        return
    normalized = normalize_email_address(email_address)
    existing = (
        await db.execute(
            select(EmailSuppression).where(
                EmailSuppression.provider == "resend",
                EmailSuppression.email_address == normalized,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        await db.delete(existing)


def _recipient_from_payload(data: dict) -> str | None:
    """Best-effort extraction of the affected recipient address from a
    Resend webhook's ``data`` object. Resend's documented envelope for
    email.* events includes a ``to`` field (the original message's
    recipient list) — take the first entry. Defensive: returns ``None``
    (never raises) if the shape differs from what's documented, since an
    unrecognized shape must not crash webhook processing."""
    to_field = data.get("to")
    if isinstance(to_field, list) and to_field:
        return to_field[0]
    if isinstance(to_field, str):
        return to_field
    return None


@resend_webhook_router.post("/resend-webhook")
async def resend_webhook(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    if limiter.enabled and not limiter.limiter.hit(
        _WEBHOOK_IP_FLOOR,
        f"resend_webhook_ip:{request.client.host if request.client else 'unknown'}",
    ):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="rate limit exceeded"
        )

    raw = await request.body()
    svix_id = request.headers.get("svix-id", "")
    svix_timestamp = request.headers.get("svix-timestamp", "")
    svix_signature = request.headers.get("svix-signature", "")

    from app.config import settings as app_settings

    if not verify_resend_signature(
        app_settings.RESEND_WEBHOOK_SECRET.get_secret_value(),
        svix_id,
        svix_timestamp,
        raw,
        svix_signature,
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid signature")

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid json")

    event_type = payload.get("type", "") if isinstance(payload, dict) else ""
    data = payload.get("data", {}) if isinstance(payload, dict) else {}
    if not isinstance(data, dict):
        data = {}

    event = EmailWebhookEvent(
        provider="resend",
        event_id=svix_id,
        event_type=event_type,
        raw_payload=payload if isinstance(payload, dict) else {},
    )
    db.add(event)
    try:
        await db.flush()
    except IntegrityError:
        # Replayed delivery of an event this backend already recorded —
        # idempotent no-op, do not reprocess.
        await db.rollback()
        return {"ok": True}

    email_id = data.get("email_id")
    applied = False

    if event_type.startswith("domain."):
        if _domain_event_handler is not None:
            await _domain_event_handler(event_type, payload, db)
        else:
            logger.info(f"resend webhook: no domain event handler registered for {event_type!r}")
        applied = True
    elif event_type in ("email.delivered", "email.opened"):
        applied = (await _apply_delivery_status(db, email_id, "delivered")) is not None
    elif event_type == "email.bounced":
        msg = await _apply_delivery_status(db, email_id, "bounced")
        applied = msg is not None
        await _upsert_suppression(db, _recipient_from_payload(data), "bounce")
    elif event_type == "email.complained":
        msg = await _apply_delivery_status(db, email_id, "complained")
        applied = msg is not None
        await _upsert_suppression(db, _recipient_from_payload(data), "complaint")
    elif event_type in ("email.suppressed", "suppression.added"):
        # Resend's own auto-suppression (hard bounce/complaint) or a
        # manually-added entry — not necessarily preceded by a
        # bounced/complained event this backend already saw.
        await _upsert_suppression(db, _recipient_from_payload(data), "bounce")
        applied = True
    elif event_type == "suppression.removed":
        await _remove_suppression(db, _recipient_from_payload(data))
        applied = True
    else:
        # Unrecognized event, or a domain.* event with no handler yet —
        # acknowledged, logged, nothing crashes.
        logger.info(f"resend webhook: unrecognized event type {event_type!r}")
        applied = True

    event.applied = applied
    if applied:
        event.applied_at = datetime.now(UTC)
    else:
        # The early-arrival race: our own send() hasn't persisted
        # provider_message_id yet. Durably saved regardless — Task 5's
        # reconciliation sweep retries this.
        event.pending_reason = "communication_message_not_found"

    await db.commit()
    return {"ok": True}
