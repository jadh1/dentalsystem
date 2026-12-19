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


def is_pending_removal(row: OrganizationEmailDomain) -> bool:
    """GitHub #97 (DF-96): a row mid-deletion is a committed local
    intent, not a Resend-reported state — every writer that applies a
    status update from Resend (the refresh sweep, a webhook event, a
    manual verify call) must check this first and skip the write
    entirely rather than letting a stale or late-arriving "the domain
    is actually fine" response resurrect a domain the organization
    already asked to remove."""
    return row.status == "deleting"


def apply_domain_status_evidence(
    row: OrganizationEmailDomain, new_status: str | None, now: datetime
) -> None:
    """GitHub #101 (DF-100): the one place every writer (refresh sweep,
    webhook handler, manual verify) applies a Resend status response to
    a row, so the "only genuine evidence advances verification" rule
    can't drift between call sites.

    ``last_checked_at`` always advances — reaching this call means
    Resend was genuinely contacted, whatever it answered. ``status``
    (and, when the new value is itself ``"verified"``, the separate
    ``last_verified_at``) only advance when ``new_status`` is not
    ``None`` — a status-free response or a metadata-only webhook event
    must never silently re-confirm the row's existing status, which is
    exactly what happens if the caller falls back to the row's own
    current value before calling this function. Callers must therefore
    pass the *raw* value read from the provider response/payload
    (``dict.get("status")`` with no fallback), never
    ``dict.get("status", row.status)``.
    """
    row.last_checked_at = now
    if new_status is None:
        return
    row.status = new_status
    if new_status == "verified":
        row.last_verified_at = now


async def refresh_domains(db: AsyncSession, limit: int = 50) -> dict[str, int]:
    counts = {"checked": 0, "updated": 0}
    now = datetime.now(UTC)

    # GitHub #97 (DF-96): a "deleting" row is a local intent, never a
    # Resend-reported state — polling it and writing back whatever
    # Resend still reports (stale data if the delete hasn't landed
    # there yet, or simply hasn't been retried after a failure) would
    # resurrect a domain the organization already asked to remove.
    non_verified = (
        (
            await db.execute(
                select(OrganizationEmailDomain)
                .where(
                    OrganizationEmailDomain.status.notin_(("verified", "deleting")),
                    OrganizationEmailDomain.resend_domain_id.is_not(None),
                )
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )

    # GitHub #101 (DF-100): staleness is judged by last_verified_at
    # (genuine evidence), not last_checked_at (mere contact) — a row
    # whose status is still "verified" only by a stale local record
    # must be re-checked on the usual schedule even if something else
    # bumped last_checked_at in between without actually reconfirming it.
    stale_cutoff = now - _VERIFIED_RECHECK_AFTER
    verified_stale = (
        (
            await db.execute(
                select(OrganizationEmailDomain)
                .where(
                    OrganizationEmailDomain.status == "verified",
                    or_(
                        OrganizationEmailDomain.last_verified_at.is_(None),
                        OrganizationEmailDomain.last_verified_at < stale_cutoff,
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
        if is_pending_removal(row):
            # Deletion was initiated by a concurrent request between
            # this sweep's own SELECT above and reaching this row.
            continue
        try:
            result = await client.get(row.resend_domain_id)
        except ResendDomainsError:
            logger.warning(f"Resend Domains API get() failed during refresh for {row.id}")
            continue

        counts["checked"] += 1
        new_status = result.get("status")
        if new_status is not None and new_status != row.status:
            counts["updated"] += 1
        apply_domain_status_evidence(row, new_status, now)
        row.dns_records = {"records": result.get("records", [])}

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
    elif is_pending_removal(row):
        # GitHub #97 (DF-96): a late-arriving or out-of-order status
        # update for a domain already mid-deletion must never resurrect
        # it — "domain.deleted" above is the only event type allowed to
        # touch a "deleting" row.
        logger.info(
            f"domain webhook {event_type!r} for {resend_domain_id!r} ignored — "
            "local row is pending removal"
        )
    else:
        # GitHub #101 (DF-100): raw value, no fallback to row.status —
        # a metadata-only event (no "status" key at all) must not be
        # treated as fresh re-confirmation of whatever status already
        # happened to be stored.
        apply_domain_status_evidence(row, data.get("status"), datetime.now(UTC))
        if "records" in data:
            row.dns_records = {"records": data["records"]}

    await db.commit()
