"""Recoverable, idempotent domain create/delete (SUB-K task 3).

The create/delete flow writes a local row first (before calling
Resend), so a crash between the API call and the local write is always
detectable: ``reconcile_stuck_domain_operations`` cross-references
Resend's own ``list()`` by hostname to adopt an orphaned domain our
local row never learned about, or to confirm a creation genuinely
failed and mark it so.
"""

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.email.resend_domains import (
    ResendDomainsAmbiguousError,
    ResendDomainsClient,
    ResendDomainsError,
)

from .models import OrganizationEmailDomain, OrganizationEmailQuota

logger = logging.getLogger(__name__)

_DEFAULT_STUCK_AFTER_MINUTES = 30


class DomainNotEntitledError(Exception):
    """Raised when the organization has no custom-domain entitlement."""


class DomainCapacityError(Exception):
    """Raised when organization or platform domain capacity is exhausted.

    ``scope`` is ``"organization"`` or ``"platform"`` — the router
    translates each to its own 409 message without naming the other
    tenant.
    """

    def __init__(self, scope: str) -> None:
        self.scope = scope
        super().__init__(f"{scope} domain capacity exhausted")


def build_resend_domains_client() -> ResendDomainsClient:
    from app.config import settings

    return ResendDomainsClient(
        domains_api_key=settings.RESEND_DOMAINS_API_KEY.get_secret_value() or None,
        sending_api_key=settings.RESEND_API_KEY.get_secret_value(),
    )


# Platform-wide total-domain cap (SUB-K task 6's own concern, defined
# here so Task 4's own entitlement check — which needs this value
# before Task 6's admin-editable endpoint exists — and Task 6's
# endpoint share exactly one definition of the key and its default,
# never two). Reuses the existing PlatformSetting(key, value,
# updated_by_user_id) table directly — no new table.
PLATFORM_MAX_TOTAL_DOMAINS_KEY = "email.max_total_domains"
# This plan's own proposed default, flagged for the coordinator rather
# than silently invented (matches Resend's lowest paid-tier domain
# limit as of this plan's own 2026-12-10 investigation) — not yet
# independently re-confirmed against live Resend pricing docs in this
# environment.
DEFAULT_PLATFORM_MAX_TOTAL_DOMAINS = 100


async def get_platform_max_total_domains(db: AsyncSession) -> int:
    """Read fresh on every check — no caching, matching ``PlatformSetting``'s
    own documented convention (a platform admin's edit via Task 6's
    endpoint is live on the very next request)."""
    from app.core.auth.models import PlatformSetting

    setting = await db.get(PlatformSetting, PLATFORM_MAX_TOTAL_DOMAINS_KEY)
    if setting is None:
        return DEFAULT_PLATFORM_MAX_TOTAL_DOMAINS
    try:
        return int(setting.value["limit"])
    except (KeyError, TypeError, ValueError):
        return DEFAULT_PLATFORM_MAX_TOTAL_DOMAINS


async def set_platform_max_total_domains(db: AsyncSession, limit: int, *, actor_user_id) -> int:
    from app.core.auth.models import PlatformSetting

    existing = await db.get(PlatformSetting, PLATFORM_MAX_TOTAL_DOMAINS_KEY)
    if existing is None:
        db.add(
            PlatformSetting(
                key=PLATFORM_MAX_TOTAL_DOMAINS_KEY,
                value={"limit": limit},
                updated_by_user_id=actor_user_id,
            )
        )
    else:
        existing.value = {"limit": limit}
        existing.updated_by_user_id = actor_user_id
    await db.commit()
    return limit


async def reserve_and_create_domain(
    db: AsyncSession, organization_id, hostname: str, region: str = "us-east-1"
) -> OrganizationEmailDomain:
    """Entitlement + capacity-checked domain creation (GitHub #100,
    DF-99) — the single chokepoint ``create_email_domain``
    (router_organizations.py) delegates to.

    Two concurrent requests used to each count existing domains, both
    see a free slot, and both insert — exceeding the configured limit.
    Serialized here, before either count or the Resend API call:
    ``OrganizationEmailQuota``'s own row (``organization_id`` is its
    primary key) is locked for the organization-scoped cap; a Postgres
    advisory transaction lock stands in for the platform-wide cap,
    which has no single row to lock. Both locks are held for the
    duration of this transaction, so a second racing call — for the
    same organization or a different one — blocks here until the first
    commits or rolls back, and its own count queries then see the
    first call's result rather than stale state.

    GitHub #98 (DF-97): a "failed" row is a confirmed rejection —
    nothing was ever created, locally or at Resend — so it must not
    permanently occupy a capacity slot; only non-failed rows count
    against either limit.
    """
    quota = (
        await db.execute(
            select(OrganizationEmailQuota)
            .where(OrganizationEmailQuota.organization_id == organization_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if quota is None or not quota.custom_domains_enabled:
        raise DomainNotEntitledError()

    # Platform-wide serialization — no single row always exists to
    # lock, so an advisory lock keyed by a fixed namespace stands in.
    await db.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended("email_domain_create:platform", 0)))
    )

    own_count = await db.scalar(
        select(func.count())
        .select_from(OrganizationEmailDomain)
        .where(
            OrganizationEmailDomain.organization_id == organization_id,
            OrganizationEmailDomain.status != "failed",
        )
    )
    if own_count >= quota.max_domains:
        raise DomainCapacityError("organization")

    total_count = await db.scalar(
        select(func.count())
        .select_from(OrganizationEmailDomain)
        .where(OrganizationEmailDomain.status != "failed")
    )
    max_total = await get_platform_max_total_domains(db)
    if total_count >= max_total:
        raise DomainCapacityError("platform")

    return await create_domain_with_recovery(db, organization_id, hostname, region=region)


async def create_domain_with_recovery(
    db: AsyncSession, organization_id, hostname: str, region: str = "us-east-1"
) -> OrganizationEmailDomain:
    """Step 1: write the local row (status="creating", no Resend id yet)
    before calling Resend at all — this is what makes a crash between
    the API call and this function's own second write detectable by
    the reconciliation sweep rather than silently orphaned.
    """
    row = OrganizationEmailDomain(
        organization_id=organization_id,
        hostname=hostname,
        region=region,
        status="creating",
        dns_records={},
    )
    db.add(row)
    await db.commit()

    client = build_resend_domains_client()
    try:
        result = await client.create(hostname, region=region)
    except ResendDomainsAmbiguousError:
        # GitHub #98 (DF-97): outcome unknown — Resend may have created
        # this domain before we lost the response. Leave the row in
        # "creating" (already committed above, pre-API-call) rather
        # than marking it "failed" — only reconcile_stuck_domain_
        # operations' own list()-by-hostname cross-reference can
        # authoritatively resolve this, once it's had time to.
        logger.warning(
            f"Resend domain creation outcome unknown (ambiguous error) for organization {organization_id}"
        )
        return row
    except ResendDomainsError:
        logger.error(f"Resend domain creation failed for organization {organization_id}")
        row.status = "failed"
        await db.commit()
        return row

    row.resend_domain_id = result.get("id")
    row.status = result.get("status", "not_started")
    row.dns_records = {"records": result.get("records", [])}
    row.last_checked_at = datetime.now(UTC)
    await db.commit()
    return row


async def delete_domain_with_recovery(db: AsyncSession, row: OrganizationEmailDomain) -> bool:
    """Step 1: mark the row "deleting" before calling Resend. On
    success, the row is removed entirely. On failure, the row stays
    "deleting" for the reconciliation sweep to retry — never removed
    locally before Resend itself confirms the domain is gone.
    """
    row.status = "deleting"
    await db.commit()

    client = build_resend_domains_client()
    try:
        if row.resend_domain_id:
            await client.delete(row.resend_domain_id)
    except ResendDomainsError:
        logger.warning(f"Resend domain deletion failed for {row.id}; will retry via reconciliation")
        return False

    await db.delete(row)
    await db.commit()
    return True


async def reconcile_stuck_domain_operations(
    db: AsyncSession, limit: int = 50, stuck_after_minutes: int = _DEFAULT_STUCK_AFTER_MINUTES
) -> dict[str, int]:
    """Retries/resolves domain rows stuck mid-operation.

    Rows stuck in "creating" with no ``resend_domain_id`` longer than
    ``stuck_after_minutes``: cross-referenced against Resend's own
    ``list()`` by hostname — found means our process crashed after the
    Resend call succeeded but before the local write landed (adopt its
    id/status); not found means the creation genuinely never happened
    at Resend (mark "failed").

    Rows stuck in "deleting" longer than the same window: retried.
    Success removes the row. A repeated failure past the window is
    logged loudly and left as "deleting" for the next sweep — the
    model's own fixed six-value status enum (Task 1) has no dedicated
    terminal "needs manual review" state the way SUB-A's webhook
    reconciliation does, so this never retries silently without a
    trace, but it also never invents a seventh status value outside
    this task's own scope.
    """
    cutoff = datetime.now(UTC) - timedelta(minutes=stuck_after_minutes)
    counts = {"adopted": 0, "failed": 0, "deleted": 0, "still_stuck": 0}

    stuck_creating = (
        (
            await db.execute(
                select(OrganizationEmailDomain)
                .where(
                    OrganizationEmailDomain.status == "creating",
                    OrganizationEmailDomain.resend_domain_id.is_(None),
                    OrganizationEmailDomain.updated_at < cutoff,
                )
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )

    if stuck_creating:
        client = build_resend_domains_client()
        try:
            resend_domains = await client.list()
        except ResendDomainsError:
            # GitHub #99 (DF-98): a failed list() call used to be
            # treated as an empty inventory — every stuck row then
            # failed to match and was marked "failed" permanently,
            # even though the real reason was "couldn't check", not
            # "confirmed this domain was never created". A later sweep
            # never got a second chance once the provider recovered,
            # since "failed" rows aren't selected by this query at
            # all. Authoritative absence (a real response whose data
            # genuinely has no matching hostname) is required before a
            # terminal failure — an unsuccessful or incomplete read
            # must leave rows in "creating" for the next sweep.
            logger.error("Resend Domains API list() failed during reconciliation sweep")
            resend_domains = None

        if resend_domains is not None:
            by_name = {d.get("name"): d for d in resend_domains}

            for row in stuck_creating:
                match = by_name.get(row.hostname)
                if match is not None:
                    row.resend_domain_id = match.get("id")
                    row.status = match.get("status", "not_started")
                    row.last_checked_at = datetime.now(UTC)
                    counts["adopted"] += 1
                else:
                    row.status = "failed"
                    counts["failed"] += 1
            await db.commit()
        else:
            counts["still_stuck"] += len(stuck_creating)

    stuck_deleting = (
        (
            await db.execute(
                select(OrganizationEmailDomain)
                .where(
                    OrganizationEmailDomain.status == "deleting",
                    OrganizationEmailDomain.updated_at < cutoff,
                )
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )

    if stuck_deleting:
        client = build_resend_domains_client()
        for row in stuck_deleting:
            try:
                if row.resend_domain_id:
                    await client.delete(row.resend_domain_id)
                await db.delete(row)
                counts["deleted"] += 1
            except ResendDomainsError:
                logger.error(
                    f"Domain {row.id} still failing deletion after {stuck_after_minutes} "
                    "minutes — needs manual review"
                )
                counts["still_stuck"] += 1
        await db.commit()

    return counts
