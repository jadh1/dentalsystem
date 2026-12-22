"""Organization financial-settings API (financial architecture program
F2, CUR-01/CUR-06/§7/§10) — GET/PUT /organizations/financial-settings,
GET/POST /organizations/exchange-rates, base-currency protection, and
the clinic metadata endpoint's currency inheritance-aware fields.

Fixture helpers mirror ``test_organization_regional_settings.py``
exactly (same Organization/Clinic/membership construction, same ADR
0048 RBAC surface).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import (
    Clinic,
    ClinicMembership,
    Organization,
    OrganizationExchangeRateHistory,
    OrganizationMembership,
    Role,
    User,
)
from app.core.auth.service import create_access_token, hash_password
from app.modules.activity_journal.models import ActivityJournalEntry


async def _org(db: AsyncSession, name: str = "Test Org") -> Organization:
    org = Organization(id=uuid4(), name=name)
    db.add(org)
    await db.flush()
    return org


async def _clinic(db: AsyncSession, organization_id, name: str = "Clinic") -> Clinic:
    clinic = Clinic(
        id=uuid4(),
        name=name,
        tax_id=f"B{uuid4().int % 10**8:08d}",
        organization_id=organization_id,
        address={},
        settings={},
    )
    db.add(clinic)
    await db.flush()
    return clinic


async def _user(db: AsyncSession, email: str) -> User:
    user = User(
        id=uuid4(),
        email=email,
        password_hash=hash_password("Str0ngPassw0rd!!"),
        first_name="Test",
        last_name="User",
    )
    db.add(user)
    await db.flush()
    return user


async def _org_member(db: AsyncSession, user_id, organization_id, role_name: str) -> None:
    role = (
        await db.execute(select(Role).where(Role.name == role_name, Role.scope == "organization"))
    ).scalar_one()
    db.add(
        OrganizationMembership(
            id=uuid4(), user_id=user_id, organization_id=organization_id, role_id=role.id
        )
    )
    await db.flush()


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(user.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}


async def _patient(db: AsyncSession, clinic_id):
    from app.modules.patients.models import Patient

    patient = Patient(id=uuid4(), clinic_id=clinic_id, first_name="Test", last_name="Patient")
    db.add(patient)
    await db.flush()
    return patient


async def _org_admin(db: AsyncSession, org: Organization, email: str) -> User:
    user = await _user(db, email)
    await _org_member(db, user.id, org.id, "org_admin")
    await db.commit()
    return user


# ---------------------------------------------------------------------------
# GET /financial-settings
# ---------------------------------------------------------------------------


async def test_get_financial_settings_returns_defaults_for_a_fresh_org(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    user = await _org_admin(db_session, org, "fin-admin-1@test.clinic")

    response = await client.get("/api/v1/organizations/financial-settings", headers=_headers(user))
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["organization_id"] == str(org.id)
    assert data["base_currency"] == "USD"
    assert data["secondary_currency"] is None
    # Corrected 2026-12-17: taxation is opt-in for a brand-new org
    # (migration 0023) — an org that never configured tax should never
    # silently start charging VAT it never set up. Existing orgs at
    # migration time were explicitly backfilled with `true`; this test
    # constructs its org fresh, after that migration, so it must see
    # the new off-by-default behavior.
    assert data["taxation_enabled"] is False


async def test_get_financial_settings_requires_organization_read_permission(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    user = await _user(db_session, "fin-viewer-1@test.clinic")
    await _org_member(db_session, user.id, org.id, "org_reporting_viewer")
    await db_session.commit()

    response = await client.get("/api/v1/organizations/financial-settings", headers=_headers(user))
    assert response.status_code == 403, response.text


async def test_financial_settings_tenant_isolation_across_organizations(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org_a = await _org(db_session, "Org A")
    org_b = await _org(db_session, "Org B")
    user = await _org_admin(db_session, org_a, "fin-org-a-admin@test.clinic")
    headers = _headers(user)

    denied_get = await client.get(
        "/api/v1/organizations/financial-settings",
        params={"organization_id": str(org_b.id)},
        headers=headers,
    )
    assert denied_get.status_code == 403, denied_get.text

    denied_put = await client.put(
        "/api/v1/organizations/financial-settings",
        params={"organization_id": str(org_b.id)},
        json={"taxation_enabled": False},
        headers=headers,
    )
    assert denied_put.status_code == 403, denied_put.text

    unaffected = (
        await db_session.execute(select(Organization).where(Organization.id == org_b.id))
    ).scalar_one()
    assert unaffected.base_currency == "USD"


# ---------------------------------------------------------------------------
# PUT /financial-settings — secondary_currency / taxation_enabled (no
# base-currency protection involved)
# ---------------------------------------------------------------------------


async def test_put_financial_settings_requires_write_not_just_read(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    user = await _user(db_session, "fin-viewer-2@test.clinic")
    await _org_member(db_session, user.id, org.id, "org_reporting_viewer")
    await db_session.commit()

    response = await client.put(
        "/api/v1/organizations/financial-settings",
        json={"taxation_enabled": False},
        headers=_headers(user),
    )
    assert response.status_code == 403, response.text


async def test_put_financial_settings_sets_secondary_currency_and_taxation_flag(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    user = await _org_admin(db_session, org, "fin-admin-2@test.clinic")

    response = await client.put(
        "/api/v1/organizations/financial-settings",
        json={"secondary_currency": "LBP", "taxation_enabled": False},
        headers=_headers(user),
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["secondary_currency"] == "LBP"
    assert data["taxation_enabled"] is False

    entry = (
        await db_session.execute(
            select(ActivityJournalEntry).where(
                ActivityJournalEntry.event_type == "organization.settings_updated"
            )
        )
    ).scalar_one()
    assert entry.actor_id == user.id
    assert entry.payload["changes"] == {
        "secondary_currency": "LBP",
        "taxation_enabled": False,
    }


async def test_put_financial_settings_clears_secondary_currency(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    user = await _org_admin(db_session, org, "fin-admin-3@test.clinic")
    headers = _headers(user)

    await client.put(
        "/api/v1/organizations/financial-settings",
        json={"secondary_currency": "LBP"},
        headers=headers,
    )
    response = await client.put(
        "/api/v1/organizations/financial-settings",
        json={"secondary_currency": ""},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["secondary_currency"] is None


async def test_put_financial_settings_rejects_secondary_equal_to_base(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    user = await _org_admin(db_session, org, "fin-admin-4@test.clinic")

    response = await client.put(
        "/api/v1/organizations/financial-settings",
        json={"secondary_currency": "USD"},  # org's own base_currency default
        headers=_headers(user),
    )
    assert response.status_code == 422, response.text


async def test_put_financial_settings_rejects_base_only_change_that_duplicates_secondary(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """DF-04 (GitHub #5): a request that only sends ``base_currency``
    must still be validated against the organization's existing,
    untouched ``secondary_currency`` — not just against whatever this
    same request happens to also send for ``secondary_currency``."""
    org = await _org(db_session)
    user = await _org_admin(db_session, org, "fin-admin-dup-pair@test.clinic")
    headers = _headers(user)

    setup = await client.put(
        "/api/v1/organizations/financial-settings",
        json={"secondary_currency": "LBP"},
        headers=headers,
    )
    assert setup.status_code == 200, setup.text

    response = await client.put(
        "/api/v1/organizations/financial-settings",
        json={"base_currency": "LBP"},
        headers=headers,
    )
    assert response.status_code == 422, response.text

    unchanged = await client.get("/api/v1/organizations/financial-settings", headers=headers)
    data = unchanged.json()["data"]
    assert data["base_currency"] == "USD"
    assert data["secondary_currency"] == "LBP"


# ---------------------------------------------------------------------------
# PUT /financial-settings — currency_display_mode (2026-12-17 correction):
# a display preference, independent of which currencies are accepted at
# checkout. Foundation only — full app-wide adoption is F7.
# ---------------------------------------------------------------------------


async def test_get_financial_settings_defaults_display_mode_to_single(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    user = await _org_admin(db_session, org, "fin-admin-display-1@test.clinic")

    response = await client.get("/api/v1/organizations/financial-settings", headers=_headers(user))
    assert response.status_code == 200, response.text
    assert response.json()["data"]["currency_display_mode"] == "single"


async def test_put_financial_settings_rejects_dual_display_without_secondary_currency(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    user = await _org_admin(db_session, org, "fin-admin-display-2@test.clinic")

    response = await client.put(
        "/api/v1/organizations/financial-settings",
        json={"currency_display_mode": "dual"},
        headers=_headers(user),
    )
    assert response.status_code == 422, response.text


async def test_put_financial_settings_accepts_dual_display_with_secondary_currency(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    user = await _org_admin(db_session, org, "fin-admin-display-3@test.clinic")

    response = await client.put(
        "/api/v1/organizations/financial-settings",
        json={"secondary_currency": "LBP", "currency_display_mode": "dual"},
        headers=_headers(user),
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["currency_display_mode"] == "dual"


async def test_put_financial_settings_clearing_secondary_currency_reverts_dual_to_single(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    user = await _org_admin(db_session, org, "fin-admin-display-4@test.clinic")
    headers = _headers(user)

    setup = await client.put(
        "/api/v1/organizations/financial-settings",
        json={"secondary_currency": "LBP", "currency_display_mode": "dual"},
        headers=headers,
    )
    assert setup.json()["data"]["currency_display_mode"] == "dual"

    response = await client.put(
        "/api/v1/organizations/financial-settings",
        json={"secondary_currency": ""},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["secondary_currency"] is None
    assert data["currency_display_mode"] == "single"


# ---------------------------------------------------------------------------
# PUT /financial-settings — base_currency protection (§7)
# ---------------------------------------------------------------------------


async def test_put_financial_settings_changes_base_currency_when_no_activity(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    user = await _org_admin(db_session, org, "fin-admin-5@test.clinic")

    response = await client.put(
        "/api/v1/organizations/financial-settings",
        json={"base_currency": "GBP"},
        headers=_headers(user),
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["base_currency"] == "GBP"

    await db_session.refresh(org)
    assert org.base_currency == "GBP"


async def test_put_financial_settings_blocks_base_currency_change_once_a_payment_exists(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """§7: an organization with any real financial activity (here: one
    payment row) must never be able to change its base currency again."""
    from app.modules.payments.models import Payment

    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id)
    patient = await _patient(db_session, clinic.id)
    user = await _org_admin(db_session, org, "fin-admin-6@test.clinic")

    db_session.add(
        Payment(
            id=uuid4(),
            clinic_id=clinic.id,
            patient_id=patient.id,
            amount=Decimal("50.00"),
            currency="USD",
            base_currency_equivalent=Decimal("50.00"),
            method="cash",
            payment_date=date.today(),
            recorded_by=user.id,
        )
    )
    await db_session.commit()

    response = await client.put(
        "/api/v1/organizations/financial-settings",
        json={"base_currency": "GBP"},
        headers=_headers(user),
    )
    assert response.status_code == 409, response.text

    await db_session.refresh(org)
    assert org.base_currency == "USD"


async def test_put_financial_settings_base_currency_unchanged_value_is_not_blocked(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """Sending the *current* base_currency is a no-op, not a change — the
    protection must never fire for it, even with financial activity."""
    from app.modules.payments.models import Payment

    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id)
    patient = await _patient(db_session, clinic.id)
    user = await _org_admin(db_session, org, "fin-admin-7@test.clinic")

    db_session.add(
        Payment(
            id=uuid4(),
            clinic_id=clinic.id,
            patient_id=patient.id,
            amount=Decimal("50.00"),
            currency="USD",
            base_currency_equivalent=Decimal("50.00"),
            method="cash",
            payment_date=date.today(),
            recorded_by=user.id,
        )
    )
    await db_session.commit()

    response = await client.put(
        "/api/v1/organizations/financial-settings",
        json={"base_currency": "USD", "taxation_enabled": False},
        headers=_headers(user),
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["taxation_enabled"] is False


# ---------------------------------------------------------------------------
# Exchange rate history (CUR-06)
# ---------------------------------------------------------------------------


async def test_create_and_list_exchange_rate_history(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    user = await _org_admin(db_session, org, "fx-admin-1@test.clinic")
    headers = _headers(user)

    created = await client.post(
        "/api/v1/organizations/exchange-rates",
        json={"base_currency": "USD", "secondary_currency": "LBP", "rate": "100000"},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    assert created.json()["data"]["set_by_user_id"] == str(user.id)

    listed = await client.get("/api/v1/organizations/exchange-rates", headers=headers)
    assert listed.status_code == 200, listed.text
    assert listed.json()["data"][0]["rate"] == "100000.000000"
    assert listed.json()["total"] == 1


async def test_exchange_rate_history_rejects_non_positive_rate(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    user = await _org_admin(db_session, org, "fx-admin-2@test.clinic")

    response = await client.post(
        "/api/v1/organizations/exchange-rates",
        json={"base_currency": "USD", "secondary_currency": "LBP", "rate": "0"},
        headers=_headers(user),
    )
    assert response.status_code == 422, response.text


async def test_exchange_rate_history_rejects_equal_currencies(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    user = await _org_admin(db_session, org, "fx-admin-3@test.clinic")

    response = await client.post(
        "/api/v1/organizations/exchange-rates",
        json={"base_currency": "USD", "secondary_currency": "USD", "rate": "1"},
        headers=_headers(user),
    )
    assert response.status_code == 422, response.text


async def test_exchange_rate_history_is_append_only_and_self_contained(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """A second rate row is a new row, not an edit — the first row's own
    currency pair and value stay exactly as recorded (CUR-06: every row
    is self-contained)."""
    org = await _org(db_session)
    user = await _org_admin(db_session, org, "fx-admin-4@test.clinic")
    headers = _headers(user)

    first = await client.post(
        "/api/v1/organizations/exchange-rates",
        json={"base_currency": "USD", "secondary_currency": "LBP", "rate": "90000"},
        headers=headers,
    )
    second = await client.post(
        "/api/v1/organizations/exchange-rates",
        json={"base_currency": "USD", "secondary_currency": "LBP", "rate": "100000"},
        headers=headers,
    )
    assert second.status_code == 201, second.text

    rows = (
        (
            await db_session.execute(
                select(OrganizationExchangeRateHistory).where(
                    OrganizationExchangeRateHistory.organization_id == org.id
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 2
    first_row = next(r for r in rows if str(r.id) == first.json()["data"]["id"])
    assert first_row.rate == Decimal("90000.000000")


# ---------------------------------------------------------------------------
# Clinic metadata — currency inheritance fields
# ---------------------------------------------------------------------------


async def test_clinic_metadata_shows_inherited_currency_from_organization(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    await db_session.execute(
        update(Organization).where(Organization.id == org.id).values(base_currency="GBP")
    )
    clinic = await _clinic(db_session, org.id)
    user = await _user(db_session, "clinic-fx-admin-1@test.clinic")
    db_session.add(ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=clinic.id, role="admin"))
    await db_session.commit()

    response = await client.get("/api/v1/auth/clinics", headers=_headers(user))
    assert response.status_code == 200, response.text
    data = response.json()["data"][0]
    assert data["currency"] == "GBP"
    assert data["currency_override"] is None
    assert data["currency_inherited"] is True


async def test_clinic_metadata_update_sets_and_clears_a_currency_override(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    # 2026-12-17 correction: a clinic override must name the organization's
    # base or secondary currency, never an arbitrary third one — set LBP
    # as the org's secondary currency first so overriding to it is legal.
    org.secondary_currency = "LBP"
    await db_session.commit()
    clinic = await _clinic(db_session, org.id)
    user = await _user(db_session, "clinic-fx-admin-2@test.clinic")
    db_session.add(ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=clinic.id, role="admin"))
    await db_session.commit()
    headers = _headers(user)

    response = await client.put("/api/v1/auth/clinics", json={"currency": "LBP"}, headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["currency"] == "LBP"
    assert data["currency_override"] == "LBP"
    assert data["currency_inherited"] is False

    response = await client.put("/api/v1/auth/clinics", json={"currency": ""}, headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["currency_override"] is None
    assert data["currency_inherited"] is True
    assert data["currency"] == "USD"  # the org's own default


# ---------------------------------------------------------------------------
# organization_has_financial_activity — direct unit coverage beyond
# payments, exercised via the HTTP endpoint above. Confirms the other
# table branches (invoices, expenses) and the invoice status filter
# ("issued" = anything that ever left draft) all behave correctly.
# ---------------------------------------------------------------------------


async def test_organization_has_financial_activity_ignores_a_draft_invoice(
    db_session: AsyncSession,
) -> None:
    from app.core.utils.currency import organization_has_financial_activity
    from app.modules.billing.models import Invoice

    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id)
    patient = await _patient(db_session, clinic.id)
    user = await _user(db_session, "invoice-draft-creator@test.clinic")
    db_session.add(
        Invoice(
            id=uuid4(),
            clinic_id=clinic.id,
            patient_id=patient.id,
            status="draft",
            created_by=user.id,
        )
    )
    await db_session.commit()

    assert await organization_has_financial_activity(db_session, org.id) is False


async def test_organization_has_financial_activity_detects_an_issued_invoice(
    db_session: AsyncSession,
) -> None:
    from app.core.utils.currency import organization_has_financial_activity
    from app.modules.billing.models import Invoice

    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id)
    patient = await _patient(db_session, clinic.id)
    user = await _user(db_session, "invoice-issued-creator@test.clinic")
    db_session.add(
        Invoice(
            id=uuid4(),
            clinic_id=clinic.id,
            patient_id=patient.id,
            status="issued",
            created_by=user.id,
        )
    )
    await db_session.commit()

    assert await organization_has_financial_activity(db_session, org.id) is True


async def test_organization_has_financial_activity_detects_an_expense(
    db_session: AsyncSession,
) -> None:
    from app.core.utils.currency import organization_has_financial_activity
    from app.modules.expenses.models import Expense

    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id)
    db_session.add(
        Expense(
            clinic_id=clinic.id,
            category="rent",
            amount=Decimal("100.00"),
            expense_date=date.today(),
        )
    )
    await db_session.commit()

    assert await organization_has_financial_activity(db_session, org.id) is True


async def test_organization_has_financial_activity_ignores_a_draft_budget(
    db_session: AsyncSession,
) -> None:
    from app.core.utils.currency import organization_has_financial_activity
    from app.modules.budget.models import Budget

    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id)
    patient = await _patient(db_session, clinic.id)
    user = await _user(db_session, "budget-draft-creator@test.clinic")
    db_session.add(
        Budget(
            id=uuid4(),
            clinic_id=clinic.id,
            patient_id=patient.id,
            budget_number="PRES-TEST-0001",
            status="draft",
            valid_from=date.today(),
            created_by=user.id,
        )
    )
    await db_session.commit()

    assert await organization_has_financial_activity(db_session, org.id) is False


async def test_organization_has_financial_activity_is_scoped_per_organization(
    db_session: AsyncSession,
) -> None:
    """An organization with zero clinics/activity never sees another
    organization's financial history."""
    from app.core.utils.currency import organization_has_financial_activity
    from app.modules.expenses.models import Expense

    org_with_activity = await _org(db_session, "Org With Activity")
    clinic = await _clinic(db_session, org_with_activity.id)
    other_org = await _org(db_session, "Other Org")
    db_session.add(
        Expense(
            clinic_id=clinic.id,
            category="rent",
            amount=Decimal("100.00"),
            expense_date=date.today(),
        )
    )
    await db_session.commit()

    assert await organization_has_financial_activity(db_session, org_with_activity.id) is True
    assert await organization_has_financial_activity(db_session, other_org.id) is False


async def test_organization_has_financial_activity_detects_a_funded_treasury_account(
    db_session: AsyncSession,
) -> None:
    """GitHub #195: a treasury account's opening_balance is real funded
    money — balance()/balances() include it in the account's total —
    but no TreasuryEntry is ever posted for it. An account funded only
    at creation, with zero *movements* since, was previously invisible
    to this check, letting a base-currency change reinterpret that
    figure in the new currency with no conversion at all."""
    from app.core.utils.currency import organization_has_financial_activity
    from app.modules.treasury.models import TreasuryAccount

    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id)
    db_session.add(
        TreasuryAccount(
            id=uuid4(),
            clinic_id=clinic.id,
            name="Caja inicial",
            kind="cash",
            opening_balance=Decimal("1000.00"),
        )
    )
    await db_session.commit()

    assert await organization_has_financial_activity(db_session, org.id) is True


async def test_organization_has_financial_activity_ignores_a_zero_balance_treasury_account(
    db_session: AsyncSession,
) -> None:
    """The common case (an account opened with no initial funding) must
    not block a base-currency change that would otherwise be legitimate —
    only a genuinely nonzero opening_balance counts as activity."""
    from app.core.utils.currency import organization_has_financial_activity
    from app.modules.treasury.models import TreasuryAccount

    org = await _org(db_session)
    clinic = await _clinic(db_session, org.id)
    db_session.add(
        TreasuryAccount(
            id=uuid4(),
            clinic_id=clinic.id,
            name="Caja vacía",
            kind="cash",
            opening_balance=Decimal("0.00"),
        )
    )
    await db_session.commit()

    assert await organization_has_financial_activity(db_session, org.id) is False
