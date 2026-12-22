"""Local email usage accounting, distinguished from provider-reported
quota (SUB-A task 8; persistence fixed GitHub #38, DF-37).

``local_counts`` (this module's own query against ``communication_messages``)
is always available, for any active provider. ``provider_reported`` is
now backed by ``PlatformEmailProviderUsageService`` — a persistent,
multi-worker-safe, platform-wide cache (see that class's own docstring
and ``models.PlatformEmailProviderUsage`` for why this is singleton/
account-wide rather than per-clinic) — never a guarantee of the
account's true current quota (Resend's own dashboard may show a more
current number between syncs), but no longer silently ``None`` the way
the pre-fix version always was.
"""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from .models import CommunicationMessage, PlatformEmailProviderUsage

logger = logging.getLogger(__name__)

#: Enforced at the application layer (see PlatformEmailProviderUsage's
#: own docstring) — there is exactly one row, always this id.
_SINGLETON_ID = 1


@dataclass
class EmailUsageSummary:
    """Two clearly-separated sources of "how much email has this clinic
    sent" — never conflated.

    local_counts: per-status counts from our own database, scoped to one
        clinic, always available regardless of which provider is active.
    provider_reported: the current email provider's own real, platform-
        wide usage/rate-limit figures (``PlatformEmailProviderUsageService
        .get``) — ``None`` whenever the active provider isn't Resend, or
        no send has happened yet anywhere on this deployment. Explicitly
        **not** this clinic's own number — every clinic on this
        deployment shares one Resend account (see the model's own
        docstring) — callers must present it labeled as platform-wide.
    """

    local_counts: dict[str, int]
    provider_reported: dict | None = None


class PlatformEmailProviderUsageService:
    """Persists the sending email provider's own quota/rate-limit
    headers into the singleton ``platform_email_provider_usage`` row —
    the fix for GitHub #38 (DF-37): the previous design
    (``EmailResult.provider_metadata``, read back only within the same
    process that made the send) could never survive a worker restart or
    be seen by a sibling worker process, and in practice was never even
    read back anywhere — this is real, DB-backed, multi-worker-safe
    persistence instead.
    """

    @staticmethod
    async def record(db: AsyncSession, provider: str, headers: dict[str, str]) -> None:
        """Upsert the singleton row from a provider's raw response
        headers. Never raises — a persistence failure here must not
        fail the email send it's piggybacking on; log and swallow."""
        if not headers:
            return
        try:
            values = {
                "id": _SINGLETON_ID,
                "provider": provider,
                "daily_quota": _int_or_none(headers.get("x-resend-daily-quota")),
                "monthly_quota": _int_or_none(headers.get("x-resend-monthly-quota")),
                "rate_limit_limit": _int_or_none(headers.get("ratelimit-limit")),
                "rate_limit_remaining": _int_or_none(headers.get("ratelimit-remaining")),
                "synced_at": datetime.now(UTC),
            }
            stmt = pg_insert(PlatformEmailProviderUsage).values(**values)
            stmt = stmt.on_conflict_do_update(
                index_elements=["id"],
                set_={k: v for k, v in values.items() if k != "id"},
            )
            await db.execute(stmt)
            await db.flush()
        except Exception:
            logger.warning("Failed to persist platform email provider usage", exc_info=True)

    @staticmethod
    async def get(db: AsyncSession) -> dict | None:
        """The last-synced platform-wide usage snapshot, or ``None`` if
        no send has ever been recorded on this deployment."""
        row = await db.get(PlatformEmailProviderUsage, _SINGLETON_ID)
        if row is None:
            return None
        return {
            "provider": row.provider,
            "daily_quota": row.daily_quota,
            "monthly_quota": row.monthly_quota,
            "rate_limit_limit": row.rate_limit_limit,
            "rate_limit_remaining": row.rate_limit_remaining,
            "synced_at": row.synced_at,
        }


def _int_or_none(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None


async def get_local_email_usage(
    db: AsyncSession, clinic_id: UUID, since: datetime
) -> EmailUsageSummary:
    """Per-status email send counts for one clinic since ``since``.

    Scoped by ``clinic_id`` (CLAUDE.md: every query filters by clinic_id)
    — a cross-tenant row never contributes to the count.
    """
    rows = (
        await db.execute(
            select(CommunicationMessage.status, func.count())
            .where(
                CommunicationMessage.clinic_id == clinic_id,
                CommunicationMessage.channel == "email",
                CommunicationMessage.created_at >= since,
                # GitHub #91 (DF-90): this query didn't exclude template
                # test-sends, while NotificationService.message_counts_
                # by_status (the exact same table, feeding integration
                # health) already does — the same test email inflated
                # GET /email-usage's sent/failed counts without moving
                # the integration-health picture at all. Same exclusion,
                # same reasoning: a test-send is real provider traffic
                # but must never inflate operational usage reporting.
                CommunicationMessage.is_test_send.is_(False),
            )
            .group_by(CommunicationMessage.status)
        )
    ).all()
    local_counts = {status: count for status, count in rows}

    provider_reported = await PlatformEmailProviderUsageService.get(db)
    return EmailUsageSummary(local_counts=local_counts, provider_reported=provider_reported)
