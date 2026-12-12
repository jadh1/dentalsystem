"""Continuous domain monitoring (SUB-K task 5).

Two mechanisms, both closing Review Focus #1 (a verified domain
silently un-verifying at Resend between polls must never go
undetected):

1. ``refresh_domains`` — a scheduled sweep with two passes. Non-
   ``verified`` domains are checked every cycle (the original design's
   only pass). ``verified`` domains are now ALSO re-checked, on a
   longer interval (``_VERIFIED_RECHECK_AFTER`` — this plan's own
   proposed 24h, flagged for the coordinator, not sourced from an
   existing policy).
2. ``handle_domain_webhook_event`` — real-time, independent of the
   next poll cycle, registered as SUB-A's one shared webhook
   endpoint's injectable ``domain_event_handler``.
"""

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.email.resend_domains import ResendDomainsError

from .domain_reconciliation import build_resend_domains_client
from .models import OrganizationEmailDomain, OrganizationEmailSettings

logger = logging.getLogger(__name__)

_VERIFIED_RECHECK_AFTER = timedelta(hours=24)
# This task's own flagged default (not named in the plan's own list of
# proposed constants) — a domain sitting unverified this long almost
# certainly means the organization never finished configuring its DNS
# records, surfaced to the frontend (Task 8) as a visible "stuck" badge
# rather than silently polled forever with nothing to show for it.
_LONG_PENDING_AFTER = timedelta(days=7)


def is_domain_stuck(row: OrganizationEmailDomain) -> bool:
    """Computed, never persisted — a domain still not ``verified`` a
    long time after it was created."""
    if row.status == "verified":
        return False
    age = datetime.now(UTC) - row.created_at
    return age > _LONG_PENDING_AFTER


async def refresh_domains(db: AsyncSession, limit: int = 50) -> dict[str, int]:
    counts = {"checked": 0, "updated": 0}
    now = datetime.now(UTC)

    non_verified = (
        (
            await db.execute(
                select(OrganizationEmailDomain)
                .where(
                    OrganizationEmailDomain.status != "verified",
                    OrganizationEmailDomain.resend_domain_id.is_not(None),
                )
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )

    stale_cutoff = now - _VERIFIED_RECHECK_AFTER
    verified_stale = (
        (
            await db.execute(
                select(OrganizationEmailDomain)
                .where(
                    OrganizationEmailDomain.status == "verified",
                    or_(
                        OrganizationEmailDomain.last_checked_at.is_(None),
                        OrganizationEmailDomain.last_checked_at < stale_cutoff,
                    ),
                )
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )

    rows = [*non_verified, *verified_stale]
    if not rows:
        return counts

    client = build_resend_domains_client()
    for row in rows:
        try:
            result = await client.get(row.resend_domain_id)
        except ResendDomainsError:
            logger.warning(f"Resend Domains API get() failed during refresh for {row.id}")
            continue

        counts["checked"] += 1
        new_status = result.get("status", row.status)
        if new_status != row.status:
            counts["updated"] += 1
        row.status = new_status
        row.dns_records = {"records": result.get("records", [])}
        row.last_checked_at = now

    await db.commit()
    return counts


async def handle_domain_webhook_event(event_type: str, payload: dict, db: AsyncSession) -> None:
    """Registered as SUB-A's ``domain_event_handler`` injection point
    (``public_router.py``) — never a second webhook endpoint.

    An unrecognized ``resend_domain_id`` (a domain this backend never
    created a local row for, or already removed) is acknowledged and
    logged, never a crash — the webhook route's own caller already
    treats this call as "applied" regardless.
    """
    data = payload.get("data", {}) if isinstance(payload, dict) else {}
    resend_domain_id = data.get("id") if isinstance(data, dict) else None
    if not resend_domain_id:
        logger.info(f"domain webhook {event_type!r} missing data.id, ignoring")
        return

    row = (
        await db.execute(
            select(OrganizationEmailDomain).where(
                OrganizationEmailDomain.resend_domain_id == resend_domain_id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        logger.info(
            f"domain webhook {event_type!r} for unknown resend_domain_id="
            f"{resend_domain_id!r}, ignoring"
        )
        return

    if event_type == "domain.deleted":
        org_settings = await db.get(OrganizationEmailSettings, row.organization_id)
        if org_settings is not None and org_settings.active_domain_id == row.id:
            # Cleared in the same commit as the row's own removal below
            # — never left dangling until the next send-time defensive
            # check happens to catch it.
            org_settings.active_domain_id = None
        await db.delete(row)
    else:
        row.status = data.get("status", row.status)
        if "records" in data:
            row.dns_records = {"records": data["records"]}
        row.last_checked_at = datetime.now(UTC)

    await db.commit()
