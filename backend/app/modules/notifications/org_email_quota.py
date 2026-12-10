"""Idempotent, concurrency-safe organization email quota reservation
(SUB-J task 6).

Mirrors ``whatsapp_kapso.service.OrganizationWhatsappQuotaGuard``'s
``SELECT ... FOR UPDATE`` + lazy-roll-period shape, with one deliberate
correction: reservation is keyed by the outbox message's own id
(``OrganizationEmailQuotaReservation``), not a bare increment — a
retry of the same logical send must never double-count against the
organization's allowance.
"""

from datetime import UTC, date, datetime
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .models import OrganizationEmailQuota, OrganizationEmailQuotaReservation

# No platform-wide, admin-editable default exists for email quota (unlike
# WhatsApp's own PlatformSetting-backed default) — this plan does not ask
# for one. A conservative, documented constant applies whenever an
# organization's own monthly_allowance_override is unset.
_DEFAULT_MONTHLY_ALLOWANCE = 1000


def _first_of_month() -> date:
    return datetime.now(UTC).date().replace(day=1)


class OrganizationEmailQuotaGuard:
    """Enforces (or tracks, for ``is_unlimited``) an organization's
    monthly email allowance. Every write happens under the quota row's
    own ``SELECT ... FOR UPDATE`` lock — safe under genuine concurrency,
    not just against a single caller."""

    @staticmethod
    async def _get_or_create_row(db: AsyncSession, organization_id: UUID) -> OrganizationEmailQuota:
        row = await db.get(OrganizationEmailQuota, organization_id, with_for_update=True)
        if row is None:
            row = OrganizationEmailQuota(
                organization_id=organization_id, period_start=_first_of_month()
            )
            db.add(row)
            try:
                await db.flush()
            except IntegrityError:
                # Lost a create race against a concurrent first-send for
                # this same organization — re-fetch under the lock this
                # time so the winner's row is what we actually use.
                await db.rollback()
                row = await db.get(OrganizationEmailQuota, organization_id, with_for_update=True)
                if row is None:
                    raise
        return OrganizationEmailQuotaGuard._roll_period(row)

    @staticmethod
    def _roll_period(row: OrganizationEmailQuota) -> OrganizationEmailQuota:
        """Reset the period's counters when the calendar month has
        changed — lazy-on-read, no cron dependency."""
        first = _first_of_month()
        if row.period_start != first:
            row.period_start = first
            row.emails_sent_this_period = 0
            row.bonus_allowance_this_period = 0
        return row

    @staticmethod
    def _effective_limit(row: OrganizationEmailQuota) -> int | None:
        """``None`` means unlimited."""
        if row.is_unlimited:
            return None
        base = (
            row.monthly_allowance_override
            if row.monthly_allowance_override is not None
            else _DEFAULT_MONTHLY_ALLOWANCE
        )
        return base + row.bonus_allowance_this_period

    @staticmethod
    async def check_and_reserve(
        db: AsyncSession, organization_id: UUID, communication_message_id: UUID
    ) -> bool:
        """``True`` if the send may proceed (and is now reserved against
        the organization's quota); ``False`` if the organization is at
        its limit. Idempotent: calling this again with the SAME
        ``communication_message_id`` (an outbox retry) returns ``True``
        without incrementing a second time, as long as the first
        reservation already succeeded.
        """
        row = await OrganizationEmailQuotaGuard._get_or_create_row(db, organization_id)

        existing = await db.get(OrganizationEmailQuotaReservation, communication_message_id)
        if existing is not None:
            return True

        if not row.is_unlimited:
            limit = OrganizationEmailQuotaGuard._effective_limit(row)
            if limit is not None and row.emails_sent_this_period >= limit:
                return False

        db.add(
            OrganizationEmailQuotaReservation(
                communication_message_id=communication_message_id,
                organization_id=organization_id,
                period_start=row.period_start,
            )
        )
        try:
            await db.flush()
        except IntegrityError:
            # Lost a race against a concurrent retry of the SAME
            # message — the winner already reserved it; proceed without
            # incrementing a second time.
            await db.rollback()
            return True

        row.emails_sent_this_period += 1
        return True
