"""Server-side "today" is the clinic's calendar date (#718).

``date.today()`` is the server's date (UTC in the images). Every check
below uses a zone whose date differs from the server's at the moment the
test runs — UTC+14 and UTC-12 are 26 hours apart, so one of them always
does — so the server's answer and the clinic's always disagree.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, User
from app.core.utils import dates as dates_module
from app.core.utils.dates import clinic_day_bounds, clinic_today_for, usage_period_start_utc
from app.modules.billing.models import Invoice
from app.modules.billing.service import InvoiceSeriesService, InvoiceService
from app.modules.notifications import gateway as gateway_module
from app.modules.notifications.gateway import NotificationGateway
from app.modules.notifications.models import CommunicationMessage
from app.modules.patients.models import Patient


def _zone_off_server_date() -> str:
    for zone in ("Pacific/Kiritimati", "Etc/GMT+12"):
        if datetime.now(ZoneInfo(zone)).date() != date.today():
            return zone
    raise AssertionError("unreachable: the two zones are 26 hours apart")


@pytest.mark.asyncio
async def test_clinic_today_for_reads_the_clinic_zone(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    zone = _zone_off_server_date()
    test_clinic.timezone = zone
    await db_session.commit()

    assert await clinic_today_for(db_session, test_clinic.id) == datetime.now(ZoneInfo(zone)).date()


@pytest.mark.asyncio
async def test_overdue_invoices_are_judged_by_the_clinic_date(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    zone = _zone_off_server_date()
    test_clinic.timezone = zone
    user_id = (await db_session.execute(select(User))).scalars().first().id
    patient = Patient(id=uuid4(), clinic_id=test_clinic.id, first_name="Ana", last_name="Pérez")
    db_session.add(patient)
    clinic_date = datetime.now(ZoneInfo(zone)).date()
    server_date = date.today()
    # Overdue for exactly one of the two clocks: past due for a clinic
    # that is a day ahead, not yet due for one a day behind.
    due = min(clinic_date, server_date)
    db_session.add(
        Invoice(
            id=uuid4(),
            clinic_id=test_clinic.id,
            patient_id=patient.id,
            status="issued",
            invoice_number="FAC-T-0001",
            issue_date=due,
            due_date=due,
            subtotal=Decimal("10.00"),
            total=Decimal("10.00"),
            created_by=user_id,
        )
    )
    await db_session.commit()

    _, total = await InvoiceService.list_invoices(db_session, test_clinic.id, overdue=True)

    assert total == (1 if due < clinic_date else 0)


def _freeze_dates_module(monkeypatch: pytest.MonkeyPatch, instant: datetime, *modules) -> None:
    """Freeze "now" to a fixed UTC instant in ``app.core.utils.dates``
    and any additional modules given, so a test can land deterministically
    on either side of a day/year boundary regardless of when it actually
    runs — and so a future regression that reintroduces a raw, unresolved
    ``datetime.now(UTC)`` call directly in a caller module (bypassing the
    clinic-aware helper) still gets exercised under the frozen clock,
    instead of silently matching nothing against real "now"."""

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):  # noqa: ANN001
            return instant.astimezone(tz) if tz else instant

    for module in (dates_module, *modules):
        monkeypatch.setattr(module, "datetime", _FrozenDatetime)


def test_clinic_day_bounds_is_dst_correct() -> None:
    """A local day isn't always 24 real UTC hours — the bounds must be
    built from two independent wall-clock instants, not start+24h, or a
    DST transition silently gets the wrong window (timezone
    architecture review finding)."""
    # Spain's clocks go back (fall) on the last Sunday of October — 2026-10-25
    # is 25 real UTC hours long.
    start, end = clinic_day_bounds("Europe/Madrid", date(2026, 10, 25))
    assert end - start == timedelta(hours=25)

    # Spain's clocks go forward (spring) on the last Sunday of March — 2026-03-29
    # is 23 real UTC hours long.
    start, end = clinic_day_bounds("Europe/Madrid", date(2026, 3, 29))
    assert end - start == timedelta(hours=23)

    # An ordinary day is a plain 24h window either side of a transition.
    start, end = clinic_day_bounds("Europe/Madrid", date(2026, 6, 15))
    assert end - start == timedelta(hours=24)


@pytest.mark.asyncio
async def test_invoice_series_seeds_the_clinic_local_year_not_utc(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A series created near the clinic's own New Year's local midnight
    must seed `last_reset_year` with the clinic's year, not the
    server's UTC year (confirmed production defect #1, timezone
    architecture review)."""
    test_clinic.timezone = "Asia/Beirut"  # UTC+2 in winter
    await db_session.commit()
    # 2026-12-31 23:30 UTC: still Dec 31 in UTC, already Jan 1 in Beirut.
    _freeze_dates_module(monkeypatch, datetime(2026, 12, 31, 23, 30, tzinfo=UTC))

    series = await InvoiceSeriesService.create_series(
        db_session, test_clinic.id, {"prefix": "TZ1", "series_type": "invoice"}
    )

    assert series.last_reset_year == 2027, "must be Beirut's year, not UTC's 2026"


@pytest.mark.asyncio
async def test_sms_daily_cap_uses_the_clinic_local_day_not_utc(
    db_session: AsyncSession, test_clinic: Clinic, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The SMS cap's "today" must be the clinic's own local day
    (confirmed production defect #2, timezone architecture review): a
    message sent during the clinic's *previous* local day must not
    count toward the clinic's *current* local day's cap, even though
    both happen to fall on the same UTC calendar day."""
    from app.modules.notifications.models import ClinicNotificationSettings

    test_clinic.timezone = "Pacific/Kiritimati"  # UTC+14
    db_session.add(ClinicNotificationSettings(clinic_id=test_clinic.id, sms_daily_limit=2))
    # Kiritimati local "now" = 2026-06-16 13:30 — today, locally, is the 16th.
    # Also freezes gateway_module's own clock: if a future change
    # reintroduced a raw datetime.now(UTC) day boundary directly in
    # gateway.py (bypassing clinic_day_bounds_for), this test must still
    # exercise it under the frozen instant, not real "now".
    _freeze_dates_module(monkeypatch, datetime(2026, 6, 15, 23, 30, tzinfo=UTC), gateway_module)

    # Sent 2026-06-15 05:00 UTC = Kiritimati-local 2026-06-15 19:00 — the
    # clinic's *previous* local day, even though it's the same UTC date
    # ("today", per the old, buggy UTC-day boundary) as the freeze point.
    db_session.add(
        CommunicationMessage(
            clinic_id=test_clinic.id,
            channel="sms",
            direction="outbound",
            to_address="+10000000000",
            template_key="recall_reminder",
            message_kind="session",
            status="sent",
            created_at=datetime(2026, 6, 15, 5, 0, tzinfo=UTC),
        )
    )
    # Sent 2026-06-15 23:00 UTC = Kiritimati-local 2026-06-16 13:00 — the
    # clinic's *current* local day.
    db_session.add(
        CommunicationMessage(
            clinic_id=test_clinic.id,
            channel="sms",
            direction="outbound",
            to_address="+10000000000",
            template_key="recall_reminder",
            message_kind="session",
            status="sent",
            created_at=datetime(2026, 6, 15, 23, 0, tzinfo=UTC),
        )
    )
    await db_session.commit()

    # With the fix: only the second message counts toward "today" (1 of
    # a limit of 2) — within limit. The old UTC-day-boundary code would
    # have wrongly counted both (2 of 2) and reported the clinic as
    # already at its cap.
    assert await NotificationGateway._sms_within_limit(db_session, test_clinic.id) is True


def test_usage_period_start_utc_is_the_utc_month_start(monkeypatch: pytest.MonkeyPatch) -> None:
    """Deliberately UTC, not clinic-local: shared by every organization
    alike for monthly usage/quota-allowance accounting (WhatsApp message
    quota, email send quota) — same "UTC by design" choice already
    established for Copilot's own LLM usage period
    (app/modules/copilot/service.py). Centralizing this in dates.py (the
    one module test_no_server_calendar_day.py's ALLOWED list exempts)
    is what lets the quota call sites avoid their own raw
    datetime.now(UTC) expression."""
    _freeze_dates_module(monkeypatch, datetime(2026, 6, 15, 23, 30, tzinfo=UTC))
    assert usage_period_start_utc() == date(2026, 6, 1)
