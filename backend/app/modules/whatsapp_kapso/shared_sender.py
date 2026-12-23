"""Shared Dentisflow-owned WhatsApp sender (GitHub #389, approved 2026-12-23).

**Status: fully implemented, dormant by design.** Three independent gates
must all agree before a shared-sender send is even attempted — a missing
platform number row, ``settings.WHATSAPP_KAPSO_SHARED_SENDER_ENABLED``
left at its default ``False``, or no row at all mean this entire
mechanism stays completely inert in every environment until a platform
owner deliberately provisions a number and flips every gate. See
``WhatsappKapsoPlatformNumber``'s own docstring (``models.py``) for the
full schema rationale.

**Why this is a separate module, not more of ``service.py``**: the
dedicated-number path (``KapsoService``, the existing, heavily-tested
~2800-line file) must see zero behavioral change from this work. Keeping
the shared-sender mechanism in its own file makes that boundary visible
in the diff, not just in intent.

**Provider confirmation record (not re-litigated here — see GitHub #389's
own comment thread for the full exchange)**: Kapso confirmed in writing
that its own Terms of Service permit this architecture (one Dentisflow-
owned number serving multiple independent, separately-disclosed clinics).
**Meta's own specific policy position remains unconfirmed** — real
enforcement risk (a Meta-side account action against the shared number)
is accepted knowingly by the product owner, not resolved by this code.
Never describe Kapso's confirmation as Meta approval anywhere in this
module's docs, UI copy, or responses.

**Reply attribution, precisely**: Meta's button-tap/quoted-reply webhook
carries ``context.id`` (the wamid of the message being replied to) only
through Kapso's ``kind: "meta"`` raw-forwarding webhook (the currently
configured ``kind: "kapso"`` webhook strips it — see the module CLAUDE.md's
webhook-architecture investigation). A free-form, unprompted reply with
no ``context.id`` is **never** attributable on a shared number — there is
no clinic-identifying signal below the phone-number level for it — and is
always quarantined, never guessed. A secure, signed action link (the same
JWT convention ``budget.public_router`` already uses for patient-facing
links) is the other supported attribution path: its own payload names the
clinic/patient directly, so tapping it needs no webhook correlation at
all.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import jwt
from sqlalchemy import select

from app.config import settings
from app.core.auth.models import PlatformAuditLog
from app.core.email.encryption import decrypt_password, encrypt_password
from app.modules.notifications.gateway import NotificationGateway
from app.modules.notifications.models import CommunicationMessage

from .models import (
    WhatsappKapsoPlatformNumber,
    WhatsappSharedSenderInboundEvent,
    WhatsappSharedSenderParticipation,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

_INBOUND_BATCH = 20
#: Disclosure prefix prepended to every shared-sender outbound message —
#: "Require Dentisflow and the relevant clinic identified in every
#: shared-sender message," per the approved architecture. ``{clinic}`` is
#: substituted with the clinic's own ``disclosure_name``.
DISCLOSURE_TEMPLATE = "Dentisflow, on behalf of {clinic}:\n{body}"


class SharedSenderNotConfiguredError(Exception):
    """No enabled platform number, or the clinic is not an authorized,
    active shared-sender participant."""


# --------------------------------------------------------------------------- #
# Platform-admin: registering and enabling/disabling the platform number.
# --------------------------------------------------------------------------- #


class KapsoPlatformNumberAdmin:
    """Platform-admin-only management of the shared platform number.

    Deliberately does NOT call Kapso's own provisioning API (no
    ``create_setup_link``/customer-creation here) — per the standing
    instruction, this phase does not purchase capacity or provision a new
    live number. A platform owner registers a number's already-known
    connection details here (mirroring how a self-managed clinic's own
    credentials are entered today via ``PUT /settings``) once one
    actually exists.
    """

    @staticmethod
    async def get_number(
        db: AsyncSession, purpose: str = "production_shared"
    ) -> WhatsappKapsoPlatformNumber | None:
        return (
            await db.execute(
                select(WhatsappKapsoPlatformNumber).where(
                    WhatsappKapsoPlatformNumber.purpose == purpose
                )
            )
        ).scalar_one_or_none()

    @staticmethod
    async def register_number(
        db: AsyncSession,
        *,
        phone_number_id: str,
        business_account_id: str | None,
        display_phone_number: str | None,
        webhook_secret: str,
        purpose: str,
        actor_user_id: UUID,
        kapso_customer_id: str | None = None,
        webhook_kind: str = "kapso",
    ) -> WhatsappKapsoPlatformNumber:
        if purpose not in ("qa", "production_shared"):
            raise ValueError("purpose must be 'qa' or 'production_shared'")
        existing = await KapsoPlatformNumberAdmin.get_number(db, purpose)
        if existing is not None:
            raise ValueError(f"a platform number with purpose={purpose!r} already exists")

        row = WhatsappKapsoPlatformNumber(
            phone_number_id=phone_number_id,
            business_account_id=business_account_id,
            display_phone_number=display_phone_number,
            kapso_customer_id=kapso_customer_id,
            webhook_secret_encrypted=encrypt_password(webhook_secret),
            webhook_kind=webhook_kind,
            purpose=purpose,
            connection_status="connected",
            is_enabled=False,
        )
        db.add(row)
        db.add(
            PlatformAuditLog(
                id=uuid4(),
                actor_user_id=actor_user_id,
                action="whatsapp_kapso.shared_sender.number_registered",
                details={"phone_number_id": phone_number_id, "purpose": purpose},
            )
        )
        await db.commit()
        await db.refresh(row)
        return row

    @staticmethod
    async def set_enabled(
        db: AsyncSession,
        platform_number_id: UUID,
        *,
        enabled: bool,
        actor_user_id: UUID,
        reason: str | None = None,
    ) -> WhatsappKapsoPlatformNumber:
        """The activation flag AND the emergency kill switch — same
        column, same code path. Flipping to ``False`` takes effect on the
        very next send attempt (``KapsoAdapter`` reads this fresh, no
        caching) — an operator does not need to wait for anything to
        "drain"."""
        row = await db.get(WhatsappKapsoPlatformNumber, platform_number_id)
        if row is None:
            raise ValueError("platform number not found")
        old_enabled = row.is_enabled
        row.is_enabled = enabled
        if not enabled:
            row.disabled_reason = reason
            row.disabled_at = datetime.now(UTC)
            row.disabled_by_user_id = actor_user_id
        else:
            row.disabled_reason = None
            row.disabled_at = None
            row.disabled_by_user_id = None
        db.add(
            PlatformAuditLog(
                id=uuid4(),
                actor_user_id=actor_user_id,
                action="whatsapp_kapso.shared_sender.number_enabled_changed",
                details={"old": old_enabled, "new": enabled, "reason": reason},
            )
        )
        await db.commit()
        await db.refresh(row)
        return row

    @staticmethod
    def resolve_credentials(platform_number: WhatsappKapsoPlatformNumber) -> str:
        """The shared number's own webhook secret — decrypted, never
        logged. Outbound credentials (the API key) always come from the
        deployment's own central ``KAPSO_API_KEY``: the whole point of a
        Dentisflow-owned number is that it lives inside Dentisflow's own
        Kapso project, never a clinic's."""
        return decrypt_password(platform_number.webhook_secret_encrypted)


# --------------------------------------------------------------------------- #
# Clinic participation — contractual authorization + the active/migrated
# toggles. Patient-level consent lives on notifications.NotificationPreference
# (whatsapp_shared_sender_opt_in) — deliberately NOT duplicated here.
# --------------------------------------------------------------------------- #


class SharedSenderParticipationAdmin:
    @staticmethod
    async def get_participation(
        db: AsyncSession, clinic_id: UUID
    ) -> WhatsappSharedSenderParticipation | None:
        return (
            await db.execute(
                select(WhatsappSharedSenderParticipation).where(
                    WhatsappSharedSenderParticipation.clinic_id == clinic_id
                )
            )
        ).scalar_one_or_none()

    @staticmethod
    async def authorize(
        db: AsyncSession,
        clinic_id: UUID,
        platform_number_id: UUID,
        *,
        actor_user_id: UUID,
        disclosure_name: str | None = None,
    ) -> WhatsappSharedSenderParticipation:
        """Records the clinic's contractual authorization to participate.
        Idempotent: re-authorizing an existing row updates it in place
        rather than erroring, so re-running this after e.g. a disclosure
        name correction doesn't need a separate update path."""
        row = await SharedSenderParticipationAdmin.get_participation(db, clinic_id)
        if row is None:
            row = WhatsappSharedSenderParticipation(
                clinic_id=clinic_id, platform_number_id=platform_number_id
            )
            db.add(row)
        row.platform_number_id = platform_number_id
        row.contractually_authorized = True
        row.authorized_at = datetime.now(UTC)
        row.authorized_by_user_id = actor_user_id
        if disclosure_name is not None:
            row.disclosure_name = disclosure_name
        await db.commit()
        await db.refresh(row)
        return row

    @staticmethod
    async def set_active(
        db: AsyncSession, clinic_id: UUID, *, is_active: bool
    ) -> WhatsappSharedSenderParticipation:
        row = await SharedSenderParticipationAdmin.get_participation(db, clinic_id)
        if row is None:
            raise ValueError("clinic has no shared-sender participation to activate")
        if is_active and not row.contractually_authorized:
            raise ValueError("clinic is not contractually authorized for the shared sender")
        row.is_active = is_active
        await db.commit()
        await db.refresh(row)
        return row

    @staticmethod
    async def migrate_to_dedicated(
        db: AsyncSession, clinic_id: UUID
    ) -> WhatsappSharedSenderParticipation:
        """Safe shared→dedicated migration: deactivates shared-sender
        routing for this clinic (consent/participation history is
        preserved, not deleted — ``migrated_to_dedicated_at`` records
        when) so ``KapsoAdapter`` falls through to a dedicated
        ``WhatsappKapsoSettings`` row the clinic sets up next via the
        existing, unchanged ``onboard_clinic``/``POST /onboard`` flow.
        Does not itself call ``onboard_clinic`` — the clinic (or an
        admin on its behalf) still goes through that flow explicitly, the
        same as any other dedicated-number connection."""
        row = await SharedSenderParticipationAdmin.get_participation(db, clinic_id)
        if row is None:
            raise ValueError("clinic has no shared-sender participation to migrate")
        row.is_active = False
        row.migrated_to_dedicated_at = datetime.now(UTC)
        await db.commit()
        await db.refresh(row)
        return row


# --------------------------------------------------------------------------- #
# Messaging limits + quality monitoring (platform-number-scoped, distinct
# from WhatsappOrganizationQuota, which is per-organization).
# --------------------------------------------------------------------------- #


class SharedSenderLimitGuard:
    @staticmethod
    async def check_and_reserve(
        db: AsyncSession, platform_number: WhatsappKapsoPlatformNumber
    ) -> bool:
        """Simple calendar-day counter — mirrors notifications' own
        ``sms_daily_limit`` reset-at-day-boundary convention rather than
        inventing a second shape. Resets the counter the first time a
        send is attempted on a new day; never resets mid-day. Returns
        False (never raises) when the limit is exhausted, matching every
        other quota guard in this codebase's own "refuse the send, don't
        crash it" convention."""
        today = datetime.now(UTC).date()
        if platform_number.daily_count_date != today:
            platform_number.daily_count_date = today
            platform_number.daily_message_count = 0
        if platform_number.daily_message_count >= platform_number.daily_message_limit:
            return False
        platform_number.daily_message_count += 1
        await db.commit()
        return True

    @staticmethod
    async def record_quality(
        db: AsyncSession,
        platform_number: WhatsappKapsoPlatformNumber,
        *,
        quality_rating: str | None,
    ) -> None:
        """Best-effort cache of Meta's own health-check rating — never
        fabricated when unknown. Callers are expected to source this from
        a live Kapso health check (e.g. the same mechanism
        ``check_whatsapp_number_health`` exposes) on their own schedule;
        this function only persists the result."""
        platform_number.quality_rating = quality_rating
        platform_number.quality_checked_at = datetime.now(UTC)
        await db.commit()


# --------------------------------------------------------------------------- #
# Webhook: resolution, signature verification, staging.
# --------------------------------------------------------------------------- #


async def resolve_platform_number_by_phone_number_id(
    db: AsyncSession, phone_number_id: str
) -> WhatsappKapsoPlatformNumber | None:
    """Webhook tenant resolution for the shared number — mirrors
    ``KapsoService.resolve_by_phone_number_id``'s own "never trust a
    payload clinic_id" rule, one level up: here there IS no clinic to
    trust or distrust yet, only a platform number."""
    return (
        await db.execute(
            select(WhatsappKapsoPlatformNumber).where(
                WhatsappKapsoPlatformNumber.phone_number_id == phone_number_id
            )
        )
    ).scalar_one_or_none()


def verify_platform_number_signature(
    platform_number: WhatsappKapsoPlatformNumber, raw_body: bytes, signature: str
) -> bool:
    secret = KapsoPlatformNumberAdmin.resolve_credentials(platform_number)
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature, expected)


def _extract_context_id(payload: dict) -> str | None:
    """Meta's raw webhook shape (``kind: "meta"``) carries
    ``message.context.id`` on a button-tap/quoted-reply. Kapso's default
    ``kind: "kapso"`` wrapper strips this — if it's ever absent, that's
    expected, not a parsing bug (see module docstring)."""
    message = payload.get("message") or {}
    context = message.get("context") or {}
    context_id = context.get("id")
    return str(context_id) if context_id else None


def _extract_from_address(payload: dict) -> str | None:
    message = payload.get("message") or {}
    frm = message.get("from")
    return str(frm) if frm else None


async def stage_inbound_event(
    db: AsyncSession, platform_number_id: UUID, raw_body: bytes, headers: dict[str, str]
) -> WhatsappSharedSenderInboundEvent:
    try:
        import json

        payload = json.loads(raw_body)
    except (ValueError, TypeError):
        payload = {}
    event = WhatsappSharedSenderInboundEvent(
        platform_number_id=platform_number_id,
        raw_body=raw_body,
        headers={k.lower(): v for k, v in headers.items()},
        from_address=_extract_from_address(payload),
        context_id=_extract_context_id(payload),
        received_at=datetime.now(UTC),
    )
    db.add(event)
    await db.flush()
    return event


# --------------------------------------------------------------------------- #
# Attribution + quarantine (the staged-event processor).
# --------------------------------------------------------------------------- #


async def _attribute_by_context_id(
    db: AsyncSession, context_id: str
) -> tuple[UUID, UUID | None] | None:
    """Resolves a reply's clinic (and patient, when known) via Meta's own
    ``context.id`` — the wamid of the outbound message being replied to —
    matched against ``CommunicationMessage.provider_message_id``. This is
    deterministic attribution, never a guess: if no matching WhatsApp
    message exists, this returns ``None`` and the caller quarantines
    rather than falling back to anything approximate."""
    row = (
        await db.execute(
            select(CommunicationMessage.clinic_id, CommunicationMessage.patient_id).where(
                CommunicationMessage.provider_message_id == context_id,
                CommunicationMessage.channel == "whatsapp",
            )
        )
    ).first()
    if row is None:
        return None
    return row.clinic_id, row.patient_id


async def process_staged_events(db: AsyncSession, limit: int = _INBOUND_BATCH) -> int:
    """Drain due shared-sender inbound events: attribute via
    ``context_id`` when present, else quarantine — never guess. Mirrors
    ``KapsoService.process_staged_events``'s SAVEPOINT-per-row isolation
    and ``FOR UPDATE SKIP LOCKED`` batch-claim shape (safe across
    multiple app instances by construction), simplified to a single row
    per tick's worth of work since there is no per-clinic fairness
    concern here — clinic identity is exactly what this function exists
    to determine, not something already known at staging time."""
    rows = (
        (
            await db.execute(
                select(WhatsappSharedSenderInboundEvent)
                .where(
                    WhatsappSharedSenderInboundEvent.status.in_(("pending", "failed")),
                    WhatsappSharedSenderInboundEvent.attempts
                    < WhatsappSharedSenderInboundEvent.max_attempts,
                )
                .order_by(WhatsappSharedSenderInboundEvent.received_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )

    attempted = 0
    for event in rows:
        attempted += 1
        event.attempts += 1
        try:
            async with db.begin_nested():
                if not event.context_id:
                    event.status = "quarantined"
                    event.quarantine_reason = (
                        "no context_id — free-text replies are not attributable on a shared sender"
                    )
                    event.processed_at = datetime.now(UTC)
                    continue

                attribution = await _attribute_by_context_id(db, event.context_id)
                if attribution is None:
                    event.status = "quarantined"
                    event.quarantine_reason = (
                        f"context_id {event.context_id!r} did not match any known "
                        "outbound WhatsApp message"
                    )
                    event.processed_at = datetime.now(UTC)
                    continue

                clinic_id, patient_id = attribution
                event.resolved_clinic_id = clinic_id
                event.resolved_patient_id = patient_id
                event.resolution_method = "context_id"

                message = (payload_from(event.raw_body) or {}).get("message") or {}
                body = (message.get("text") or {}).get("body") or ""
                wamid = message.get("id")
                await NotificationGateway.record_inbound_reply(
                    db,
                    clinic_id,
                    channel="whatsapp",
                    from_address=event.from_address or "",
                    body=body,
                    patient_id=patient_id,
                    provider_message_id=wamid,
                    dedup_key=f"shared_sender_inbound:{event.id}",
                    commit=False,
                )
                event.status = "done"
                event.processed_at = datetime.now(UTC)
        except Exception as exc:  # noqa: BLE001 — isolate one poisoned row
            logger.error(
                "processing failed for shared-sender inbound event %s: %s",
                event.id,
                exc,
                exc_info=True,
            )
            event.error_message = str(exc)[:2000]
            if event.attempts >= event.max_attempts:
                event.status = "failed"

    await db.commit()
    return attempted


def payload_from(raw_body: bytes) -> dict | None:
    try:
        import json

        return json.loads(raw_body)
    except (ValueError, TypeError):
        return None


# --------------------------------------------------------------------------- #
# Secure action links — the other supported attribution path. Same signed-
# JWT convention budget.public_router already uses for patient-facing links
# (BUDGET_PUBLIC_SECRET_KEY's sibling here is
# WHATSAPP_KAPSO_SHARED_ACTION_SECRET_KEY).
# --------------------------------------------------------------------------- #


def _action_link_secret() -> str:
    key = settings.WHATSAPP_KAPSO_SHARED_ACTION_SECRET_KEY or ""
    if key.strip():
        return key
    if settings.ENVIRONMENT == "production":
        raise RuntimeError(
            "WHATSAPP_KAPSO_SHARED_ACTION_SECRET_KEY is required in production: refusing "
            "to sign shared-sender action links with the staff-JWT key."
        )
    return settings.SECRET_KEY


def generate_action_link_token(
    *, clinic_id: UUID, patient_id: UUID, action: str, resource_id: UUID, ttl_hours: int = 72
) -> str:
    """A secure action link's own payload names the clinic/patient
    directly — tapping it needs no webhook `context.id` correlation at
    all. ``action``/``resource_id`` are free-form (e.g.
    action="confirm_appointment", resource_id=appointment.id) — this
    module does not interpret them; the caller's own endpoint does."""
    payload = {
        "clinic_id": str(clinic_id),
        "patient_id": str(patient_id),
        "action": action,
        "resource_id": str(resource_id),
        "jti": secrets.token_urlsafe(16),
        "exp": int(datetime.now(UTC).timestamp()) + ttl_hours * 3600,
    }
    return jwt.encode(payload, _action_link_secret(), algorithm=settings.ALGORITHM)


def decode_action_link_token(token: str) -> dict | None:
    """Returns the decoded payload, or ``None`` on any invalid/expired/
    tampered token — never raises into a caller that hasn't opted into
    handling the specific JWT exception types."""
    try:
        return jwt.decode(token, _action_link_secret(), algorithms=[settings.ALGORITHM])
    except jwt.PyJWTError:
        return None
