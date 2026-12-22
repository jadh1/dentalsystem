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

from .models import EmailSuppression, EmailWebhookEvent
from .schemas import (
    PushPatientRedeem,
    PushSubscribed,
    PushSubscribeTokenValidate,
)
from .webhook_support import apply_delivery_status, normalize_email_address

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


def _locked_suppression_query(normalized: str):
    return (
        select(EmailSuppression)
        .where(
            EmailSuppression.provider == "resend",
            EmailSuppression.email_address == normalized,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def _upsert_suppression(
    db: AsyncSession, email_address: str | None, reason: str, event_at: datetime
) -> None:
    """Apply a bounce/complaint/suppression event — but only if it is not
    OLDER than whatever this recipient's row already reflects (GitHub
    #93, DF-92). Resend/Svix webhook deliveries are not guaranteed to
    arrive in the order the underlying events actually happened; without
    this check, a delayed event could silently reverse a chronologically
    newer decision (e.g. un-suppressing an address a later, already-
    processed complaint had suppressed).

    Row-locked (``with_for_update``) once the row exists, so two
    concurrent deliveries for the *same* recipient serialize instead of
    racing a lost update. A brand-new recipient instead risks a genuine
    unique-constraint race between two concurrent first-events — handled
    with this codebase's standard optimistic-insert-or-recover shape
    (CLAUDE.md "Backend patterns": ``add()`` inside ``begin_nested()``,
    no extra ``rollback()``), then re-fetched *with* the lock to apply
    the same ordering check as the normal path.
    """
    if not email_address:
        return
    normalized = normalize_email_address(email_address)
    existing = (await db.execute(_locked_suppression_query(normalized))).scalar_one_or_none()
    if existing is None:
        try:
            async with db.begin_nested():
                db.add(
                    EmailSuppression(
                        clinic_id=None,
                        provider="resend",
                        email_address=normalized,
                        reason=reason,
                        active=True,
                        last_event_at=event_at,
                    )
                )
            return
        except IntegrityError:
            existing = (await db.execute(_locked_suppression_query(normalized))).scalar_one()

    if existing.last_event_at is not None and event_at < existing.last_event_at:
        logger.info(
            "resend webhook: stale suppression event (%s) ignored, a newer decision is already recorded",
            reason,
        )
        return
    existing.reason = reason
    existing.active = True
    existing.last_event_at = event_at


async def _remove_suppression(
    db: AsyncSession, email_address: str | None, event_at: datetime
) -> None:
    """Lift a suppression — same ordering guard as ``_upsert_suppression``.

    Never hard-deletes the row (GitHub #93, DF-92): the row is the
    tombstone a later-arriving-but-chronologically-older event needs in
    order to be correctly rejected. An address never suppressed in the
    first place has no row and nothing to retain, so that case stays a
    true no-op.
    """
    if not email_address:
        return
    normalized = normalize_email_address(email_address)
    existing = (await db.execute(_locked_suppression_query(normalized))).scalar_one_or_none()
    if existing is None:
        return
    if existing.last_event_at is not None and event_at < existing.last_event_at:
        logger.info(
            "resend webhook: stale removal event ignored, a newer decision is already recorded"
        )
        return
    existing.active = False
    existing.last_event_at = event_at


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

    # The webhook's own event timestamp (GitHub #93, DF-92) — Svix's
    # already-verified svix-timestamp, not our receipt time, so two
    # suppression-affecting events can be ordered correctly even when
    # they arrive at this endpoint out of sequence.
    try:
        event_at = datetime.fromtimestamp(int(svix_timestamp), tz=UTC)
    except (TypeError, ValueError):
        event_at = datetime.now(UTC)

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
        applied = (await apply_delivery_status(db, email_id, "delivered")) is not None
    elif event_type == "email.bounced":
        msg = await apply_delivery_status(db, email_id, "bounced")
        applied = msg is not None
        await _upsert_suppression(db, _recipient_from_payload(data), "bounce", event_at)
    elif event_type == "email.complained":
        msg = await apply_delivery_status(db, email_id, "complained")
        applied = msg is not None
        await _upsert_suppression(db, _recipient_from_payload(data), "complaint", event_at)
    elif event_type in ("email.suppressed", "suppression.added"):
        # Resend's own auto-suppression (hard bounce/complaint) or a
        # manually-added entry — not necessarily preceded by a
        # bounced/complained event this backend already saw.
        await _upsert_suppression(db, _recipient_from_payload(data), "bounce", event_at)
        applied = True
    elif event_type == "suppression.removed":
        await _remove_suppression(db, _recipient_from_payload(data), event_at)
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
