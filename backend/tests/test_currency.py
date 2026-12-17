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


def test_format_currency_lbp_en_locales_separate_code_from_digits() -> None:
    """CUR-03: babel's en/en_IN/hi_IN patterns glue a letter-code currency
    with no dedicated glyph (LBP, AED, ...) directly onto the digits —
    ``"LBP9,000,000"`` instead of ``"LBP 9,000,000"``. Every other server
    locale and the frontend's own Intl.NumberFormat already separate them;
    this is a babel/CLDR en-family quirk, confirmed directly against the
    installed babel version before writing the fix."""
    assert format_currency(Decimal("9000000"), "LBP", locale="en_US") == "LBP 9,000,000"
    assert format_currency(Decimal("-9000000"), "LBP", locale="en_US") == "-LBP 9,000,000"
    assert format_currency(Decimal("0"), "LBP", locale="en_US") == "LBP 0"
    assert format_currency(Decimal("9000000"), "LBP", locale="hi_IN") == "LBP 90,00,000"
    assert format_currency(Decimal("9000000"), "AED", locale="en_US") == "AED 9,000,000.00"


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
