"""Clinic-local calendar dates and timezone resolution.

The server runs on UTC (no ``TZ`` in the images), so ``date.today()`` is
the UTC date — a day ahead of a UTC-6 clinic from 18:00 local, a day
behind a UTC+2 clinic until 02:00. Anything that stamps a *calendar*
date a clinic will read (an invoice's issue date, the year in its
number) must ask the clinic's clock instead.

2026-12-08 (date/time architecture program, product decision — Option
1): this module is the **one** authoritative place that resolves "what
timezone applies here" — ``Organization.timezone`` is the authoritative
value; ``Clinic.timezone`` is an optional override (NULL = inherit).
Every consumer that used to read ``Clinic.timezone`` directly, or
re-implement this same resolve-with-a-fallback logic locally
(``agenda/tz.py``, ``payment_gateways/service.py``, ``copilot/tasks.py``,
``staff_attendance/service.py``, ``treasury/service.py``,
``leads/recall_routing.py``, ``schedules/services/clinic_hours.py`` all
had their own copy before this pass), now calls one of the functions
below instead. ``test_timezone_resolver_convention.py`` structurally
enforces this — it fails CI if a future commit reintroduces a
competing resolver.

The *storage* layer this module sits on top of is unchanged by this
program: timestamps are ``TIMESTAMPTZ`` (UTC-normalized) throughout,
and wall-clock/DST handling goes through ``zoneinfo`` exactly as
before — this module only changes *where the timezone string comes
from*, never how a date/datetime is computed once it has one.
"""

from datetime import UTC, date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, Organization

#: The one ultimate fallback when nothing resolves at all (corrupt/
#: missing configuration) — never a specific business timezone like the
#: retired "Europe/Madrid" fallbacks. In practice this path is close to
#: unreachable: ``Organization.timezone`` is ``NOT NULL`` with a real
#: default, so only a clinic whose ``organization_id`` itself is
#: missing (a test fixture, or data predating Phase 2's NOT NULL
#: migration) would ever reach it.
_ULTIMATE_FALLBACK = "UTC"


def clinic_zone(timezone: str | None) -> ZoneInfo:
    """A resolved IANA ``timezone`` string as a zone (UTC if unknown).

    Pure — takes a string already resolved by one of the ``_for``/
    ``effective_*`` functions below (or a caller's own already-loaded
    value); does not itself know about ``Clinic``/``Organization``.
    """
    try:
        return ZoneInfo(timezone) if timezone else ZoneInfo(_ULTIMATE_FALLBACK)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo(_ULTIMATE_FALLBACK)


def clinic_today(timezone: str | None) -> date:
    """Today's date in the given IANA ``timezone`` (UTC if unknown)."""
    return datetime.now(clinic_zone(timezone)).date()


def clinic_day_bounds(timezone: str | None, day: date | None = None) -> tuple[datetime, datetime]:
    """UTC instants bounding one local calendar day in the given
    timezone (today's, unless ``day`` is given).

    Each bound is built as its own wall-clock instant in the zone — not
    by adding a fixed 24h to the start — so a day that is 23 or 25 real
    UTC hours long on a DST transition date still gets the correct
    bounds.
    """
    zone = clinic_zone(timezone)
    local_day = day or datetime.now(zone).date()
    next_day = local_day + timedelta(days=1)
    start = datetime(local_day.year, local_day.month, local_day.day, tzinfo=zone)
    end = datetime(next_day.year, next_day.month, next_day.day, tzinfo=zone)
    return start.astimezone(UTC), end.astimezone(UTC)


def as_utc(dt: datetime, tz: ZoneInfo) -> datetime:
    """Naive → attach ``tz`` (clinic wall-clock convention); aware → keep
    the instant as-is. Always returns a UTC-normalized ``datetime``.

    Consolidated 2026-12-08 — this exact adapter was previously
    duplicated in ``agenda/tz.py``, ``staff_attendance/service.py``, and
    ``treasury/service.py``.
    """
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(UTC)


def effective_timezone(clinic: Clinic) -> str:
    """The resolved, effective IANA timezone for an already-loaded
    ``Clinic`` — its own explicit override if set, else its
    organization's authoritative value.

    Requires ``clinic.organization`` to already be eager-loaded (e.g.
    via ``selectinload(Clinic.organization)`` — ``ClinicContext``'s own
    fetch does this) — this is a **sync** function, so it cannot lazy-
    load across an async session itself. Prefer
    ``effective_clinic_timezone`` (below) when only a bare ``clinic_id``
    is available; it resolves via one indexed join query instead.
    """
    if clinic.timezone:
        return clinic.timezone
    org = clinic.organization
    return (org.timezone if org is not None else None) or _ULTIMATE_FALLBACK


async def effective_clinic_timezone(db: AsyncSession, clinic_id: UUID) -> str:
    """The resolved, effective IANA timezone for a clinic known only by
    id — its own explicit override (``Clinic.timezone``) if set, else
    its organization's authoritative value (``Organization.timezone``)
    — in one indexed join query, no relationship eager-loading needed.

    Returns the ultimate fallback (never ``None``) even for a clinic
    with no ``organization_id`` at all (a test fixture, or legacy data)
    — callers can treat this as always returning a usable string.
    """
    row = (
        await db.execute(
            select(Clinic.timezone, Organization.timezone)
            .outerjoin(Organization, Organization.id == Clinic.organization_id)
            .where(Clinic.id == clinic_id)
        )
    ).first()
    if row is None:
        return _ULTIMATE_FALLBACK
    clinic_tz, org_tz = row
    return clinic_tz or org_tz or _ULTIMATE_FALLBACK


async def clinic_zone_for(db: AsyncSession, clinic_id: UUID) -> ZoneInfo:
    """``clinic_zone`` for a clinic known only by id — resolves the
    effective (org-inherited-or-overridden) timezone first."""
    return clinic_zone(await effective_clinic_timezone(db, clinic_id))


async def clinic_today_for(db: AsyncSession, clinic_id: UUID) -> date:
    """``clinic_today`` for a clinic known only by id."""
    return datetime.now(await clinic_zone_for(db, clinic_id)).date()


async def clinic_day_bounds_for(db: AsyncSession, clinic_id: UUID) -> tuple[datetime, datetime]:
    """``clinic_day_bounds`` for a clinic known only by id."""
    return clinic_day_bounds(await effective_clinic_timezone(db, clinic_id))


def usage_period_start_utc() -> date:
    """The UTC-anchored first-of-month for monthly usage/quota-allowance
    accounting shared identically by every organization (WhatsApp
    message quota, email send quota) — deliberately NOT a clinic-local
    calendar day. Same "UTC by design" choice already established for
    Copilot's own LLM usage period (``app/modules/copilot/service.py``):
    an organization's allowance resets on the same instant regardless of
    its own or its clinics' timezone, so no two organizations' reset
    times drift apart based on configuration.

    Centralizing the previously-duplicated inline expression here (was
    ``datetime.now(UTC).date().replace(day=1)`` at each call site) is
    what lets ``test_no_server_calendar_day.py`` continue to flag any
    *other* raw UTC-day read as a real defect — this module is the one
    file that guard already exempts.
    """
    return datetime.now(UTC).date().replace(day=1)
