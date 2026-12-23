"""Built-in WebPush adapter (browser push notifications).

Delivers the ``push`` channel via the Web Push protocol (``pywebpush``,
async path so one stalled push service never freezes the dispatcher):
each of the patient's active subscriptions gets ``{"title", "body"}``.
Endpoints answering 410/404 are pruned inline — dead browsers clean
themselves up with no operator action. Contract: never raises for
delivery failures, only for programmer errors.
"""

from __future__ import annotations

import json
import logging
from uuid import UUID

from pywebpush import WebPushException, webpush_async
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.notifications.models import PushSubscription

from . import vapid as vapid_config
from .base import AdapterResult, Channel, OutboundMessage, SendStatus

logger = logging.getLogger(__name__)

PUSH_TTL_SECONDS = 24 * 3600
# Wire-format cap: aes128gcm adds ~100 bytes over the JSON, so cap the
# plaintext at 3990 to stay under the 4 KB push-service limit.
PUSH_MAX_BYTES = 3990
PUSH_TIMEOUT_SECONDS = 10.0


class PushAdapter:
    """Delivers the ``push`` channel to registered browser subscriptions."""

    channel = Channel.PUSH
    adapter_name = "webpush"

    async def supports(self, db: AsyncSession, clinic_id: UUID) -> bool:
        # No per-clinic setup: one VAPID pair per deployment. Unconfigured
        # or unparsable deployments resolve no push channel (the public
        # key derivation is the capability check — a non-empty but broken
        # string must not mark us supported).
        return vapid_config.vapid_public_key() is not None

    async def send(self, db: AsyncSession, msg: OutboundMessage) -> AdapterResult:
        # B35a-dep.multichannel: a staff recipient (patient_id is None)
        # resolves by `user_id` instead — `to_address` alone (e.g. a
        # staff email, the WhatsApp/SMS fallback shape) is not enough
        # for push, which needs the actual subscriber to fan out to.
        if msg.patient_id is None and msg.user_id is None:
            return AdapterResult(
                status=SendStatus.FAILED,
                provider="webpush",
                error_message="push needs a patient or staff recipient with subscriptions",
            )
        body = msg.body_text or ""
        if not body.strip():
            return AdapterResult(
                status=SendStatus.SKIPPED,
                provider="webpush",
                error_message="empty body — nothing to push",
            )
        recipient_filter = (
            PushSubscription.patient_id == msg.patient_id
            if msg.patient_id is not None
            else PushSubscription.user_id == msg.user_id
        )
        subs = list(
            (
                await db.execute(
                    select(PushSubscription).where(
                        PushSubscription.clinic_id == msg.clinic_id,
                        recipient_filter,
                    )
                )
            )
            .scalars()
            .all()
        )
        if not subs:
            return AdapterResult(
                status=SendStatus.FAILED,
                provider="webpush",
                error_message=(
                    "patient has no push subscriptions"
                    if msg.patient_id is not None
                    else "staff recipient has no push subscriptions"
                ),
            )
        vapid = vapid_config.vapid_instance()
        if vapid is None:
            return AdapterResult(
                status=SendStatus.FAILED,
                provider="webpush",
                error_message="WebPush is not configured (DENTISFLOW_VAPID_PRIVATE_KEY)",
            )
        # Staff-push-infra follow-up (GitHub #59): the wire payload grows a
        # generic "data" envelope (id, notification type, an internal
        # destination path) the service worker's notificationclick handler
        # reads to navigate — additive, so a {"title","body"}-only consumer
        # (none exist today, but nothing is removed) keeps working.
        # `destination_path` is caller-supplied via `context` (never a raw
        # external URL — see `_internal_destination` in the handler that
        # sets it), so the click target is always an internal app route,
        # never something the payload itself could turn into an open
        # redirect.
        payload = json.dumps(
            {
                "title": msg.subject or msg.template_key,
                "body": body,
                "data": {
                    "id": str(msg.id) if msg.id else None,
                    "notification_type": msg.template_key,
                    "destination_path": (msg.context or {}).get("destination_path"),
                },
            },
            ensure_ascii=False,
        )
        payload = _fit_payload(payload)
        sent, pruned = 0, 0
        for sub in subs:
            try:
                await webpush_async(
                    subscription_info={
                        "endpoint": sub.endpoint,
                        "keys": dict(sub.keys or {}),
                    },
                    data=payload,
                    vapid_private_key=vapid,
                    vapid_claims={"sub": vapid_config.vapid_subject()},
                    ttl=PUSH_TTL_SECONDS,
                    timeout=PUSH_TIMEOUT_SECONDS,
                )
                sent += 1
            except WebPushException as exc:
                if _is_gone(exc):
                    await db.delete(sub)
                    pruned += 1
                else:
                    logger.warning("webpush send failed for %s: %s", sub.id, exc)
            except Exception as exc:  # noqa: BLE001 — per-subscription best-effort
                logger.warning("webpush send failed for %s: %s", sub.id, exc)
        await db.flush()
        if sent:
            return AdapterResult(status=SendStatus.SENT, provider="webpush")
        if pruned:
            return AdapterResult(
                status=SendStatus.FAILED,
                provider="webpush",
                error_message="all subscriptions expired and were pruned",
            )
        return AdapterResult(
            status=SendStatus.FAILED, provider="webpush", error_message="push send failed"
        )


def _fit_payload(payload: str) -> str:
    """Cap the payload under 4 KB (push-service limit); truncate the body."""
    raw = payload.encode("utf-8")
    if len(raw) <= PUSH_MAX_BYTES:
        return payload
    data = json.loads(payload)
    overflow = len(raw) - PUSH_MAX_BYTES
    body = data.get("body", "")
    cut = max(0, len(body.encode("utf-8")) - overflow - 3)
    truncated = body.encode("utf-8")[:cut].decode("utf-8", "ignore") + "..."
    data["body"] = truncated
    # ensure_ascii=False: the wire bytes are UTF-8, so re-serialising with
    # the default ASCII escaping would inflate accented bodies past the cap.
    return json.dumps(data, ensure_ascii=False)


def _is_gone(exc: BaseException) -> bool:
    """True for push-service responses meaning 'forget this subscription'."""
    return getattr(exc, "status_code", None) in (404, 410)
