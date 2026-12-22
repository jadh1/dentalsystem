"""Locale-aware currency formatting and currency resolution.

Formatting: a single helper used by every server-rendered surface
(PDFs, emails, report exports) so the format is consistent and never
reinvents symbols, separators, or decimal places. Wraps
``babel.numbers`` — the standard for ICU-quality formatting in Python.

Resolution (financial architecture program F2, CUR-01): this module is
also the **one** authoritative place that resolves "what currency
applies here" — ``Organization.base_currency`` is the authoritative
value; ``Clinic.currency`` is an optional override (NULL = inherit).
Same shape as ``core/utils/dates.py``'s ``effective_timezone``/
``effective_clinic_timezone`` for the identical reason: before this
program, every consumer read ``Clinic.currency`` directly (several with
their own ad-hoc ``or "EUR"`` fallback), so promoting currency to the
organization level would have silently changed what every one of them
resolved to. Every consumer now calls one of the two functions below
instead. ``test_currency_resolver_convention.py`` structurally enforces
this — it fails CI if a future commit reintroduces a direct
``Clinic.currency``/``Organization.base_currency`` read outside the
allowlist.
"""

import re
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from babel.numbers import format_currency as _babel_format_currency
from babel.numbers import get_currency_precision
from sqlalchemy import ARRAY, String, bindparam, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, Organization, OrganizationExchangeRateHistory

#: The one ultimate fallback when nothing resolves at all (corrupt/
#: missing configuration, or a clinic with no organization_id at all —
#: a test fixture, or legacy data). In practice close to unreachable:
#: ``Organization.base_currency`` is ``NOT NULL`` with a real default.
#: USD, not EUR — this product's actual default market is Lebanon
#: (country_presets.py defaults "LB" to USD, not the local LBP, given
#: its instability), never assume EUR as the generic fallback.
_ULTIMATE_FALLBACK = "USD"

# CUR-03 (GitHub #6, DF-05 — order corrected 2026-12-18): babel's
# en/en_IN/hi_IN patterns put a letter-code currency with no dedicated
# glyph (LBP, AED, ...) BEFORE the digits, glued on with no separating
# space -- "LBP9,000,000". Every other server locale (es, fr, ar, ...)
# puts the same code AFTER the digits -- "9.000.000 LBP" / "9 000 000
# £LB" / "٩٬٠٠٠٬٠٠٠ ل.ل." -- confirmed directly against the installed
# babel version, and JS's Intl.NumberFormat (the frontend's own
# formatter) has the identical en-only prefix quirk, not just a missing
# space. The original CUR-03 fix only inserted a space
# ("LBP 9,000,000"), which stopped the glyph-glued rendering but left
# the position itself inconsistent with every other locale -- this
# finishes the fix by moving the code to the suffix position en matches
# everywhere else, instead of merely spacing the wrong position. Matches
# only a leading ASCII letter-code (2-5 letters, optionally after a
# minus sign) immediately followed by a digit or an Arabic-Indic digit
# -- never a real currency symbol (€, $, £), which babel already
# positions correctly per locale convention.
_PREFIX_CODE_NO_SPACE = re.compile(r"^(-?)([A-Z]{2,5})(?=[\d٠-٩])(.*)$", re.DOTALL)


def format_currency(
    amount: Decimal | float | int,
    currency: str,
    locale: str = "es_ES",
) -> str:
    """Render ``amount`` as a localized currency string.

    ``locale`` accepts both BCP 47 (``en-US``) and POSIX (``en_US``);
    babel only accepts the latter, so we normalize.
    """
    text = _babel_format_currency(amount, currency, locale=locale.replace("-", "_"))
    return _PREFIX_CODE_NO_SPACE.sub(r"\1\3 \2", text)


def format_currency_amount(
    amount: Decimal | float | int,
    currency: str,
    locale: str = "es_ES",
) -> str:
    """The number only, no symbol/code — for a template that renders the
    currency as its own separate placeholder (e.g. WhatsApp's
    ``payment_recorded``: ``"{{amount}} {{currency}}"``). Still respects
    the currency's own decimal precision and the locale's grouping (LBP
    renders ``9,000,000``, not ``9,000,000.00`` — same precision Babel
    already applies inside ``format_currency`` above, just without the
    symbol this caller's template places separately).
    """
    text = _babel_format_currency(
        amount, currency, locale=locale.replace("-", "_"), format_type="standard"
    )
    # Babel's "standard" format is still symbol+number; strip the parts
    # that aren't digits/separators (the currency code the template's own
    # {{currency}} placeholder already carries) rather than reimplementing
    # precision/grouping rules a second time.
    return re.sub(r"[^\d.,\s٠-٩-]", "", text).strip()


def effective_currency(clinic: Clinic) -> str:
    """The resolved, effective ISO 4217 currency for an already-loaded
    ``Clinic`` — its own explicit override if set, else its
    organization's authoritative value.

    Requires ``clinic.organization`` to already be eager-loaded (e.g.
    via ``selectinload(Clinic.organization)`` — ``ClinicContext``'s own
    fetch does this) — this is a **sync** function, so it cannot lazy-
    load across an async session itself. Prefer
    ``effective_clinic_currency`` (below) when only a bare ``clinic_id``
    is available; it resolves via one indexed join query instead.
    """
    if clinic.currency:
        return clinic.currency
    org = clinic.organization
    return (org.base_currency if org is not None else None) or _ULTIMATE_FALLBACK


async def effective_clinic_currency(db: AsyncSession, clinic_id: UUID) -> str:
    """The resolved, effective ISO 4217 currency for a clinic known only
    by id — its own explicit override (``Clinic.currency``) if set,
    else its organization's authoritative value
    (``Organization.base_currency``) — in one indexed join query, no
    relationship eager-loading needed.

    Returns the ultimate fallback (never ``None``) even for a clinic
    with no ``organization_id`` at all (a test fixture, or legacy data)
    — callers can treat this as always returning a usable string.
    """
    row = (
        await db.execute(
            select(Clinic.currency, Organization.base_currency)
            .outerjoin(Organization, Organization.id == Clinic.organization_id)
            .where(Clinic.id == clinic_id)
        )
    ).first()
    if row is None:
        return _ULTIMATE_FALLBACK
    clinic_currency, org_currency = row
    return clinic_currency or org_currency or _ULTIMATE_FALLBACK


async def organization_currency_pair(
    db: AsyncSession, organization_id: UUID
) -> tuple[str, str | None]:
    """``(base_currency, secondary_currency)`` for an organization id —
    CUR-04 (financial architecture program F4)'s one entry point for
    "which two currencies can this organization actually collect in."
    ``secondary_currency`` is ``None`` when the organization hasn't
    configured one yet.
    """
    row = (
        await db.execute(
            select(Organization.base_currency, Organization.secondary_currency).where(
                Organization.id == organization_id
            )
        )
    ).first()
    if row is None:
        return _ULTIMATE_FALLBACK, None
    return row[0], row[1]


async def latest_exchange_rate(
    db: AsyncSession, organization_id: UUID, *, as_of: datetime | None = None
) -> OrganizationExchangeRateHistory | None:
    """The rate row in effect at ``as_of`` (default: now) — the most
    recent row with ``effective_from`` at or before it. ``None`` if the
    organization has never recorded one. Same "newest effective row
    wins" rule as ``list_organization_exchange_rates``
    (``core/auth/router_organizations.py``) — this is the read side
    other modules (payments' CUR-04 checkout) use instead of duplicating
    that query.
    """
    as_of = as_of or datetime.now(UTC)
    return (
        await db.execute(
            select(OrganizationExchangeRateHistory)
            .where(
                OrganizationExchangeRateHistory.organization_id == organization_id,
                OrganizationExchangeRateHistory.effective_from <= as_of,
            )
            .order_by(OrganizationExchangeRateHistory.effective_from.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


def minor_unit(currency: str) -> Decimal:
    """The smallest representable amount for ``currency`` — 1 cent for a
    2-decimal currency, 1 unit for a zero-decimal currency like LBP, etc.
    D7 (financial architecture program F4, §11): the rounding tolerance
    for a mixed-currency checkout's aggregate base-currency equivalent is
    exactly one of these, in the organization's base currency — see
    ``payments.workflow``'s own D7 note for why this specific tolerance
    was chosen (the original D1-D10 decision wasn't recovered with the
    rest of the canonical program document).
    """
    return Decimal(1).scaleb(-get_currency_precision(currency))


async def lock_organization_currency_change(db: AsyncSession, organization_id: UUID) -> None:
    """Serializes a ``base_currency`` change against every write this
    program's base-currency protection (§7) must see atomically —
    nothing else in this codebase takes this exact lock, so it only ever
    contends with a second, concurrent base-currency change for the same
    organization. Same idiom as ``PatientService.create_patient``'s
    per-clinic advisory lock (``patients/service.py``). Call this
    *before* ``organization_has_financial_activity`` so the
    check-then-change sequence below can't race a write that lands
    between the check and the change.
    """
    await db.execute(
        select(
            func.pg_advisory_xact_lock(
                func.hashtextextended(f"organization_currency_change:{organization_id}", 0)
            )
        )
    )


#: (table, clinic_id-join-column, extra WHERE clause on that table's own
#: alias) for every table this check considers. ``patient_earned_entries``/
#: ``payments``/``invoices``/``budgets`` belong to non-removable modules
#: (payments, billing, budget — always installed); ``expenses``/
#: ``treasury_entries`` belong to optional, removable modules
#: (``removable=True``, not auto-installed) whose tables may not exist
#: in a given deployment at all — checked for existence below before
#: being added to the query, never assumed present.
_FINANCIAL_ACTIVITY_TABLES: tuple[tuple[str, str | None], ...] = (
    ("patient_earned_entries", None),
    ("payments", None),
    ("invoices", "x.status <> 'draft'"),
    ("budgets", "x.status IN ('accepted', 'completed')"),
    ("expenses", None),
    ("treasury_entries", None),
    # GitHub #195: a treasury account's opening_balance is real funded
    # money (balance()/balances() include it in the account's total) but
    # no TreasuryEntry is ever posted for it — an account funded only at
    # creation, with zero *movements* since, was invisible to this check
    # even though a base-currency change would reinterpret that figure
    # in the new currency with no conversion at all.
    ("treasury_accounts", "x.opening_balance <> 0"),
)


async def organization_has_financial_activity(db: AsyncSession, organization_id: UUID) -> bool:
    """Whether any clinic under this organization has recorded real
    financial activity — the base-currency protection gate (§7): once
    true, ``base_currency`` must never change again for this
    organization. Deliberately broad, not narrowed to "this org's
    *current* clinics only" vs. historical ones — any clinic that was
    ever under this organization counts, since the whole point is that
    historical money is denominated in the currency that was
    authoritative when it was recorded.

    Raw SQL against the table names directly (not ORM model imports):
    this module is `core`, and the seven tables checked belong to five
    different modules (payments, billing, budget, expenses, treasury) —
    importing their models here would invert the module dependency
    direction those modules declare on `core`, risking an import cycle.
    Same reasoning as the raw-SQL queries already established elsewhere
    in this program (``budget/public_router.py``, ``nav_online/hook.py``).

    ``expenses``/``treasury_entries`` are **optional, removable module**
    tables (``removable=True``, not auto-installed) — a deployment that
    never installed either module has no such table at all. Checked via
    ``to_regclass`` (returns NULL for a table that doesn't exist, never
    raises) before being included in the query, so this never 500s on a
    deployment that simply hasn't installed every optional module — the
    correct answer there is "no activity from a module that was never
    installed," not an error.

    "Issued" invoices = any invoice that has ever left ``draft`` status.
    "Accepted" budgets = ``accepted`` or ``completed`` (completed implies
    it was accepted first in this module's status workflow) — a budget
    still in ``draft``/``rejected``/``expired``/``cancelled`` was never a
    real financial commitment.
    """
    existing = (
        await db.execute(
            text(
                "SELECT name FROM unnest(:names) AS name "
                "WHERE to_regclass('public.' || name) IS NOT NULL"
            ).bindparams(bindparam("names", type_=ARRAY(String))),
            {"names": [t[0] for t in _FINANCIAL_ACTIVITY_TABLES]},
        )
    ).scalars()
    present = set(existing)
    branches = [
        f"SELECT 1 FROM {table} x JOIN clinics c ON c.id = x.clinic_id "
        "WHERE c.organization_id = :org_id" + (f" AND ({extra_where})" if extra_where else "")
        for table, extra_where in _FINANCIAL_ACTIVITY_TABLES
        if table in present
    ]
    if not branches:
        return False
    query = "SELECT EXISTS (" + " UNION ALL ".join(branches) + ") AS has_activity"
    row = (await db.execute(text(query), {"org_id": str(organization_id)})).scalar_one()
    return bool(row)
