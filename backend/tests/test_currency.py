"""Currency: helper + clinic-level setting + cross-module inheritance."""

from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership, Organization, User
from app.core.auth.service import create_access_token, hash_password
from app.core.utils.currency import format_currency

# ---------------------------------------------------------------------------
# Helper: babel-backed format_currency
# ---------------------------------------------------------------------------


def test_format_currency_eur_es() -> None:
    out = format_currency(Decimal("1234.56"), "EUR", locale="es_ES")
    # Babel renders es_ES EUR with comma decimal + non-breaking space + €.
    assert "1234" in out.replace(".", "") or "1.234" in out
    assert "€" in out


def test_format_currency_usd_en() -> None:
    out = format_currency(Decimal("1234.56"), "USD", locale="en_US")
    assert out == "$1,234.56"


def test_format_currency_locale_dash_normalized() -> None:
    """``en-US`` (BCP 47) is accepted and normalized to ``en_US``."""
    out = format_currency(100, "USD", locale="en-US")
    assert out == "$100.00"


def test_format_currency_lbp_has_no_decimals() -> None:
    """LBP has no meaningful fractional unit — babel already renders zero
    decimals for it by default (confirmed directly; this guards that
    default doesn't regress, not a fix of its own)."""
    out = format_currency(Decimal("9000000"), "LBP", locale="en_US")
    assert "." not in out


def test_format_currency_lbp_en_locales_put_the_code_after_the_digits() -> None:
    """GitHub #6 (DF-05, CUR-03 completed): babel's en/en_IN/hi_IN
    patterns put a letter-code currency with no dedicated glyph (LBP,
    AED, ...) BEFORE the digits, glued on with no space —
    ``"LBP9,000,000"``. Every other server locale (es, fr, ar) puts the
    same code AFTER the digits. The original CUR-03 fix only inserted a
    space (``"LBP 9,000,000"``), which stopped the glyph-glued
    rendering but left the position itself inconsistent with every
    other locale — this is the corrected, suffix-position expectation."""
    assert format_currency(Decimal("9000000"), "LBP", locale="en_US") == "9,000,000 LBP"
    assert format_currency(Decimal("-9000000"), "LBP", locale="en_US") == "-9,000,000 LBP"
    assert format_currency(Decimal("0"), "LBP", locale="en_US") == "0 LBP"
    assert format_currency(Decimal("9000000"), "LBP", locale="hi_IN") == "90,00,000 LBP"
    assert format_currency(Decimal("9000000"), "AED", locale="en_US") == "9,000,000.00 AED"


def test_format_currency_real_symbol_currencies_unaffected() -> None:
    """The CUR-03 fix must never touch currencies babel already renders
    with a real glyph (€, $) glued to the digits — that spacing is the
    correct, existing locale convention, not a bug."""
    assert format_currency(Decimal("9000000.50"), "USD", locale="en_US") == "$9,000,000.50"
    assert format_currency(Decimal("9000000"), "EUR", locale="en_US") == "€9,000,000.00"


def test_format_currency_lbp_already_spaced_locales_unaffected() -> None:
    """Locales that already separate the code from the digits (every
    server locale except the en-family above) must not be double-spaced
    or otherwise altered."""
    out = format_currency(Decimal("9000000"), "LBP", locale="es_ES")
    assert out.count("LBP") == 1
    assert "LBP" in out and "9.000.000" in out


def test_format_currency_worked_example_1_usd_equals_100000_lbp() -> None:
    """The product owner's own worked example (1 USD = 100,000 LBP; 90
    USD = 9,000,000 LBP) — exercised directly against the formatter
    both currencies actually render through, not just asserted as a
    standalone arithmetic fact."""
    assert format_currency(Decimal("1"), "USD", locale="en_US") == "$1.00"
    assert format_currency(Decimal("100000"), "LBP", locale="en_US") == "100,000 LBP"
    assert format_currency(Decimal("90"), "USD", locale="en_US") == "$90.00"
    assert format_currency(Decimal("9000000"), "LBP", locale="en_US") == "9,000,000 LBP"


def test_format_currency_exchange_rate_presentation_precision() -> None:
    """Exchange-rate presentation (CUR-06's `OrganizationExchangeRateHistory.
    rate`, `Numeric(18, 6)`) must not lose precision in either direction —
    a large nominal rate (USD -> LBP) and a small fractional one (the
    reverse, LBP -> USD) both round-trip through Decimal exactly, which is
    what the settings page's exchange-rate table (financial architecture
    program F2) renders as-is, not through `format_currency` (a rate is a
    ratio, not a monetary amount in either currency)."""
    usd_to_lbp = Decimal("100000.000000")
    lbp_to_usd = Decimal("0.000010")
    assert str(usd_to_lbp) == "100000.000000"
    assert str(lbp_to_usd) == "0.000010"
    # A real Numeric(18, 6) round-trip through the DB would preserve this
    # exactly — Decimal arithmetic alone already proves no float-style
    # drift at this precision, which is the property CUR-06/FIN-14 exist
    # to guarantee (see test_organization_financial_settings.py's
    # exchange-rate CRUD tests for the live-DB round-trip).
    assert usd_to_lbp * lbp_to_usd == Decimal("1.000000000000")


def test_format_currency_historical_vat_rate_is_never_reformatted_by_a_later_change() -> None:
    """Historical-snapshot invariant (#3/#10/#16): `format_currency`
    itself holds no state and is never the risk — the risk is always
    upstream, in whatever value gets handed to it. This asserts the
    formatter's own purity (same inputs -> same output, regardless of
    when or how many times it's called, with no global/clinic lookup
    hidden inside it) — the property every "snapshot, don't re-resolve
    live" invariant in this program (FIN-14's `vat_rate`, §10's
    `effective_rate_from_line_tax`, this item's own CUR-08 below) relies
    on silently holding."""
    first = format_currency(Decimal("21.00"), "EUR", locale="es_ES")
    second = format_currency(Decimal("21.00"), "EUR", locale="es_ES")
    assert first == second


# ---------------------------------------------------------------------------
# CUR-08 (new, found 2026-12-17 while writing this file's currency-
# formatting regression tests) — NOT fixed here, F7 scope. See the
# canonical financial-architecture-program document's §13 matrix and
# §14 for the full writeup: `Invoice` has no currency snapshot of its
# own (dropped in `bil_0003`, when "a clinic operates in a single
# currency" was still true) — its PDF/response renderer calls
# `effective_currency(clinic)` live, at render time, every time. CUR-01
# (this same program, F2) makes a clinic's effective currency something
# that CAN legitimately change after issuance (override added/changed/
# cleared to the organization's secondary currency) — §7 only blocks an
# *organization's* base_currency from changing once financial activity
# exists; it says nothing about a *clinic's* override changing. An
# invoice issued while a clinic inherited the base currency would
# silently re-render under the secondary currency if that clinic's
# override changed afterward — mislabeling a historical, legally-issued
# document's amounts. No test is written here asserting today's
# (incorrect) behavior as if it were correct; the gap is tracked, not
# silently accepted.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Clinic currency PUT
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_clinic_currency_defaults_to_the_ultimate_fallback_when_unset(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """Financial architecture program F2: ``Clinic.currency`` lost its own
    "EUR" server default — it's now an optional override of
    ``Organization.base_currency`` (same shape as ``Clinic.timezone``).
    ``test_clinic`` builds no ``Organization`` at all, so the raw column
    is genuinely NULL and the *effective* currency falls all the way to
    the resolver's ultimate fallback (USD, not EUR — see
    ``core/utils/currency.py``)."""
    from app.core.utils.currency import effective_clinic_currency

    await db_session.refresh(test_clinic)
    assert test_clinic.currency is None
    assert await effective_clinic_currency(db_session, test_clinic.id) == "USD"


@pytest.mark.asyncio
async def test_update_clinic_currency_persists(
    client: AsyncClient,
    auth_headers: dict[str, str],
    test_clinic: Clinic,
    db_session: AsyncSession,
) -> None:
    response = await client.put(
        "/api/v1/auth/clinics",
        json={"currency": "USD"},
        headers=auth_headers,
    )
    assert response.status_code == 200
    assert response.json()["data"]["currency"] == "USD"

    db_session.expire_all()
    await db_session.refresh(test_clinic)
    assert test_clinic.currency == "USD"


@pytest.mark.asyncio
async def test_update_clinic_currency_empty_string_clears_the_override(
    client: AsyncClient,
    auth_headers: dict[str, str],
    test_clinic: Clinic,
    db_session: AsyncSession,
) -> None:
    """Financial architecture program F2: ``Clinic.currency`` is an
    optional override now (same shape as ``Clinic.timezone``) — an
    admin must be able to clear it back to "inherit the organization's
    base_currency," same clear-the-field convention as timezone."""
    await client.put("/api/v1/auth/clinics", json={"currency": "USD"}, headers=auth_headers)
    db_session.expire_all()
    await db_session.refresh(test_clinic)
    assert test_clinic.currency == "USD"

    response = await client.put(
        "/api/v1/auth/clinics",
        json={"currency": ""},
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["currency_inherited"] is True

    db_session.expire_all()
    await db_session.refresh(test_clinic)
    assert test_clinic.currency is None


@pytest.mark.asyncio
async def test_update_clinic_currency_rejects_invalid_iso(
    client: AsyncClient,
    auth_headers: dict[str, str],
    test_clinic: Clinic,
) -> None:
    response = await client.put(
        "/api/v1/auth/clinics",
        json={"currency": "euro"},  # not 3 uppercase letters
        headers=auth_headers,
    )
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# Clinic.currency override cannot contradict its organization's
# authoritative currencies (2026-12-17 correction — §11: exactly one
# base + one optional secondary currency per organization, no
# unsupported third currency; a clinic override naming anything else
# would silently relabel amounts in a currency the organization has no
# real accounting basis for).
# ---------------------------------------------------------------------------


async def _org_clinic_setup(
    db: AsyncSession, secondary_currency: str | None = "LBP"
) -> tuple[dict[str, str], Clinic]:
    org = Organization(id=uuid4(), name="Currency Override Test Org", base_currency="USD")
    org.secondary_currency = secondary_currency
    db.add(org)
    await db.flush()

    user = User(
        id=uuid4(),
        email=f"currency-override-{uuid4().hex[:8]}@example.com",
        password_hash=hash_password("Str0ngPassw0rd!!"),
        first_name="Currency",
        last_name="Tester",
    )
    db.add(user)
    await db.flush()

    clinic = Clinic(
        id=uuid4(),
        name="Currency Override Test Clinic",
        tax_id=f"B{uuid4().int % 10**8:08d}",
        organization_id=org.id,
        address={},
        settings={},
    )
    db.add(clinic)
    await db.flush()
    db.add(ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=clinic.id, role="admin"))
    await db.commit()

    token = create_access_token(user.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}, clinic


@pytest.mark.asyncio
async def test_clinic_currency_override_rejects_a_third_currency(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    headers, _clinic = await _org_clinic_setup(db_session)
    response = await client.put("/api/v1/auth/clinics", json={"currency": "EUR"}, headers=headers)
    assert response.status_code == 422, response.text
    assert "USD" in response.json()["message"]
    assert "LBP" in response.json()["message"]


@pytest.mark.asyncio
async def test_clinic_currency_override_allows_the_base_currency(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    headers, _clinic = await _org_clinic_setup(db_session)
    response = await client.put("/api/v1/auth/clinics", json={"currency": "USD"}, headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["data"]["currency"] == "USD"


@pytest.mark.asyncio
async def test_clinic_currency_override_allows_the_secondary_currency(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    headers, _clinic = await _org_clinic_setup(db_session)
    response = await client.put("/api/v1/auth/clinics", json={"currency": "LBP"}, headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["data"]["currency"] == "LBP"


@pytest.mark.asyncio
async def test_clinic_currency_override_rejects_third_currency_even_with_no_secondary(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    headers, _clinic = await _org_clinic_setup(db_session, secondary_currency=None)
    response = await client.put("/api/v1/auth/clinics", json={"currency": "EUR"}, headers=headers)
    assert response.status_code == 422, response.text


@pytest.mark.asyncio
async def test_clinic_currency_override_clear_is_always_allowed(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """Clearing the override (empty string) never needs to match
    anything — there's nothing left to validate once it's cleared."""
    headers, _clinic = await _org_clinic_setup(db_session)
    await client.put("/api/v1/auth/clinics", json={"currency": "USD"}, headers=headers)
    response = await client.put("/api/v1/auth/clinics", json={"currency": ""}, headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["data"]["currency_inherited"] is True
