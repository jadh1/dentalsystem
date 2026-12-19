"""Local email usage accounting, distinguished from provider-reported
quota (SUB-A task 8).

``local_counts`` (this module's own query against ``communication_messages``)
is always available, for any active provider. ``provider_reported`` is
explicitly best-effort and process-local — see its own field docstring
below — never a guarantee of the account's true current quota.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import CommunicationMessage


@dataclass
class EmailUsageSummary:
    """Two clearly-separated sources of "how much email has this clinic
    sent" — never conflated.

    local_counts: per-status counts from our own database, scoped to one
        clinic, always available regardless of which provider is active.
    provider_reported: the most recent Resend response headers captured
        on an EmailResult.provider_metadata (SUB-A task 1), if any send
        has happened in this process since it started. ``None`` whenever
        the active provider isn't Resend, or no send has happened yet —
        this field is explicitly best-effort and process-local, not a
        guarantee of the account's true current quota (a second backend
        process, or Resend's dashboard, may show a different number).
    """

    local_counts: dict[str, int]
    provider_reported: dict | None = None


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

    # provider_reported is process-local best-effort (see the field's own
    # docstring) — this read-only accounting query has no access to an
    # in-flight EmailResult.provider_metadata from some other request;
    # None is the correct, honest answer here. A future caller with
    # direct access to the most recent send's EmailResult may populate
    # this; nothing in this codebase currently retains that value past
    # the request that produced it.
    return EmailUsageSummary(local_counts=local_counts, provider_reported=None)
