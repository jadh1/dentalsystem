"""CUR-04 + D7/§11 (financial architecture program F4): payment-currency
selection and the mixed-currency checkout.

Fixture setup mirrors test_patient_receivable.py's own
Organization/User/Clinic/Patient recipe, extended with a configured
secondary currency and an exchange rate row.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy import select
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
from app.modules.patients.models import Patient


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(user.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}


async def _setup(db: AsyncSession, *, with_rate: bool = True) -> dict:
    org = Organization(
        id=uuid4(),
        name="Currency Selection Test Org",
        base_currency="USD",
        secondary_currency="LBP",
    )
    db.add(org)
    await db.flush()

    if with_rate:
        db.add(
            OrganizationExchangeRateHistory(
                id=uuid4(),
                organization_id=org.id,
                base_currency="USD",
                secondary_currency="LBP",
                rate=Decimal("100000"),
                effective_from=datetime.now(UTC),
            )
        )

    user = User(
        id=uuid4(),
        email=f"curfour-{uuid4().hex[:8]}@example.com",
        password_hash=hash_password("Str0ngPassw0rd!!"),
        first_name="CurFour",
        last_name="Tester",
    )
    db.add(user)
    await db.flush()

    role = (
        await db.execute(select(Role).where(Role.name == "org_admin", Role.scope == "organization"))
    ).scalar_one()
    db.add(
        OrganizationMembership(id=uuid4(), user_id=user.id, organization_id=org.id, role_id=role.id)
    )

    clinic = Clinic(
        id=uuid4(),
        name="Currency Selection Test Clinic",
        tax_id=f"B{uuid4().int % 10**8:08d}",
        organization_id=org.id,
        address={},
        settings={},
    )
    db.add(clinic)
    await db.flush()
    db.add(ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=clinic.id, role="admin"))

    patient = Patient(
        id=uuid4(),
        clinic_id=clinic.id,
        first_name="CurFour",
        last_name="Patient",
        billing_tax_id=f"X{uuid4().int % 10**7:07d}Z",
    )
    db.add(patient)
    await db.commit()

    return {
        "headers": _headers(user),
        "clinic_id": str(clinic.id),
        "patient_id": str(patient.id),
    }


async def _pay(client: AsyncClient, ctx: dict, payload: dict) -> dict:
    return await client.post(
        f"/api/v1/payments?clinic_id={ctx['clinic_id']}",
        headers=ctx["headers"],
        json={"patient_id": ctx["patient_id"], "payment_date": "2026-12-17", **payload},
    )


async def test_payment_in_secondary_currency_converts_to_base_equivalent(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    ctx = await _setup(db_session)
    resp = await _pay(
        client,
        ctx,
        {
            "amount": "4000000",
            "currency": "LBP",
            "method": "cash",
            "allocations": [{"target_type": "on_account", "amount": "40.00"}],
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()["data"]
    assert data["currency"] == "LBP"
    assert Decimal(data["amount"]) == Decimal("4000000")
    assert Decimal(data["fx_rate_applied"]) == Decimal("100000.000000")
    assert Decimal(data["base_currency_equivalent"]) == Decimal("40.00")


async def test_payment_in_base_currency_needs_no_conversion(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    ctx = await _setup(db_session)
    resp = await _pay(
        client,
        ctx,
        {
            "amount": "50.00",
            "currency": "USD",
            "method": "cash",
            "allocations": [{"target_type": "on_account", "amount": "50.00"}],
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()["data"]
    assert data["fx_rate_applied"] is None
    assert Decimal(data["base_currency_equivalent"]) == Decimal("50.00")


async def test_payment_in_unconfigured_currency_rejected(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    ctx = await _setup(db_session)
    resp = await _pay(
        client,
        ctx,
        {
            "amount": "50.00",
            "currency": "EUR",
            "method": "cash",
            "allocations": [{"target_type": "on_account", "amount": "50.00"}],
        },
    )
    assert resp.status_code == 422, resp.text


async def test_payment_in_secondary_currency_without_a_configured_rate_rejected(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    ctx = await _setup(db_session, with_rate=False)
    resp = await _pay(
        client,
        ctx,
        {
            "amount": "4000000",
            "currency": "LBP",
            "method": "cash",
            "allocations": [{"target_type": "on_account", "amount": "40.00"}],
        },
    )
    assert resp.status_code == 422, resp.text


async def test_reallocate_a_secondary_currency_payment_uses_base_equivalent(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """DF-01 (GitHub #2): reallocation must validate against
    ``base_currency_equivalent``, never the nominal foreign amount —
    4,000,000 LBP is USD 40, and a receptionist moving that same USD 40
    must not have to re-enter 4,000,000."""
    ctx = await _setup(db_session)
    created = await _pay(
        client,
        ctx,
        {
            "amount": "4000000",
            "currency": "LBP",
            "method": "cash",
            "allocations": [{"target_type": "on_account", "amount": "40.00"}],
        },
    )
    assert created.status_code == 201, created.text
    payment_id = created.json()["data"]["id"]

    # The correct reallocation: new allocations sum to the base
    # equivalent (40.00), not the nominal LBP amount.
    ok = await client.post(
        f"/api/v1/payments/{payment_id}/reallocate?clinic_id={ctx['clinic_id']}",
        headers=ctx["headers"],
        json={"allocations": [{"target_type": "on_account", "amount": "40.00"}]},
    )
    assert ok.status_code == 200, ok.text

    # The foreign nominal total must be rejected, and must not touch
    # the existing allocations.
    rejected = await client.post(
        f"/api/v1/payments/{payment_id}/reallocate?clinic_id={ctx['clinic_id']}",
        headers=ctx["headers"],
        json={"allocations": [{"target_type": "on_account", "amount": "4000000"}]},
    )
    assert rejected.status_code == 422, rejected.text

    from app.modules.payments.models import PaymentAllocation

    rows = (
        (
            await db_session.execute(
                select(PaymentAllocation).where(PaymentAllocation.payment_id == payment_id)
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1
    assert rows[0].amount == Decimal("40.00")


async def test_default_payment_currency_unaffected_by_cur04(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """Omitting `currency` entirely must behave exactly as before CUR-04,
    even for an organization with a secondary currency configured."""
    ctx = await _setup(db_session)
    resp = await _pay(
        client,
        ctx,
        {
            "amount": "50.00",
            "method": "cash",
            "allocations": [{"target_type": "on_account", "amount": "50.00"}],
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()["data"]
    assert data["currency"] == "USD"
    assert data["fx_rate_applied"] is None
    assert Decimal(data["base_currency_equivalent"]) == Decimal("50.00")


async def test_mixed_currency_checkout_worked_example(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """The canonical doc's §11 worked example: $50 USD cash + 4,000,000
    LBP cash (rate 100,000) for one $90 charge, one Collect Payment
    action, one shared collection_batch_id."""
    ctx = await _setup(db_session)
    resp = await client.post(
        f"/api/v1/payments/checkout?clinic_id={ctx['clinic_id']}",
        headers=ctx["headers"],
        json={
            "patient_id": ctx["patient_id"],
            "payment_date": "2026-12-17",
            "portions": [
                {
                    "amount": "50.00",
                    "currency": "USD",
                    "method": "cash",
                    "allocations": [{"target_type": "on_account", "amount": "50.00"}],
                },
                {
                    "amount": "4000000",
                    "currency": "LBP",
                    "method": "cash",
                    "allocations": [{"target_type": "on_account", "amount": "40.00"}],
                },
            ],
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()["data"]
    payments = data["payments"]
    assert len(payments) == 2
    batch_id = data["collection_batch_id"]
    assert all(p["collection_batch_id"] == batch_id for p in payments)

    usd_leg = next(p for p in payments if p["currency"] == "USD")
    lbp_leg = next(p for p in payments if p["currency"] == "LBP")
    assert Decimal(usd_leg["base_currency_equivalent"]) == Decimal("50.00")
    assert Decimal(lbp_leg["base_currency_equivalent"]) == Decimal("40.00")
    assert usd_leg["fx_rate_applied"] is None
    assert Decimal(lbp_leg["fx_rate_applied"]) == Decimal("100000.000000")


async def _checkout(client: AsyncClient, ctx: dict, portions: list[dict]) -> dict:
    return await client.post(
        f"/api/v1/payments/checkout?clinic_id={ctx['clinic_id']}",
        headers=ctx["headers"],
        json={
            "patient_id": ctx["patient_id"],
            "payment_date": "2026-12-17",
            "portions": portions,
        },
    )


async def _allocation_amounts(db: AsyncSession, payment_id: str) -> list[Decimal]:
    from app.modules.payments.models import PaymentAllocation

    rows = (
        (
            await db.execute(
                select(PaymentAllocation).where(PaymentAllocation.payment_id == payment_id)
            )
        )
        .scalars()
        .all()
    )
    return [r.amount for r in rows]


async def test_mixed_currency_checkout_zero_net_difference_is_accepted(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """D7, zero minor units of *net* difference: each portion's own
    allocations differ from its own base-equivalent by exactly one
    minor unit (within the per-portion tolerance — DF-02/GitHub #3),
    but in opposite directions, so the aggregate nets to zero."""
    ctx = await _setup(db_session)
    resp = await _checkout(
        client,
        ctx,
        [
            {
                "amount": "50.01",
                "currency": "USD",
                "method": "cash",
                "allocations": [{"target_type": "on_account", "amount": "50.00"}],
            },
            {
                "amount": "4000000",
                "currency": "LBP",
                "method": "cash",
                "allocations": [{"target_type": "on_account", "amount": "40.01"}],
            },
        ],
    )
    assert resp.status_code == 201, resp.text
    payments = resp.json()["data"]["payments"]
    usd_leg = next(p for p in payments if p["currency"] == "USD")
    lbp_leg = next(p for p in payments if p["currency"] == "LBP")
    assert await _allocation_amounts(db_session, usd_leg["id"]) == [Decimal("50.00")]
    assert await _allocation_amounts(db_session, lbp_leg["id"]) == [Decimal("40.01")]


async def test_mixed_currency_checkout_one_minor_unit_net_difference_is_accepted(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """D7, one minor unit of net difference — exactly at the aggregate
    tolerance boundary: one portion exact, the other off by one cent."""
    ctx = await _setup(db_session)
    resp = await _checkout(
        client,
        ctx,
        [
            {
                "amount": "50.00",
                "currency": "USD",
                "method": "cash",
                "allocations": [{"target_type": "on_account", "amount": "50.00"}],
            },
            {
                "amount": "4000000",
                "currency": "LBP",
                "method": "cash",
                "allocations": [{"target_type": "on_account", "amount": "40.01"}],
            },
        ],
    )
    assert resp.status_code == 201, resp.text
    payments = resp.json()["data"]["payments"]
    usd_leg = next(p for p in payments if p["currency"] == "USD")
    lbp_leg = next(p for p in payments if p["currency"] == "LBP")
    assert await _allocation_amounts(db_session, usd_leg["id"]) == [Decimal("50.00")]
    assert await _allocation_amounts(db_session, lbp_leg["id"]) == [Decimal("40.01")]


async def test_mixed_currency_checkout_two_minor_units_net_difference_is_rejected(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """D7, two minor units of net difference, same direction on both
    portions — each portion is individually within its own one-cent
    tolerance (so the new per-portion check alone would not catch
    this), but the *aggregate* exceeds the tolerance and must still be
    rejected. No payment rows may be created on rejection."""
    ctx = await _setup(db_session)
    resp = await _checkout(
        client,
        ctx,
        [
            {
                "amount": "50.00",
                "currency": "USD",
                "method": "cash",
                "allocations": [{"target_type": "on_account", "amount": "50.01"}],
            },
            {
                "amount": "4000000",
                "currency": "LBP",
                "method": "cash",
                "allocations": [{"target_type": "on_account", "amount": "40.01"}],
            },
        ],
    )
    assert resp.status_code == 422, resp.text

    from app.modules.payments.models import Payment

    rows = (
        (await db_session.execute(select(Payment).where(Payment.patient_id == ctx["patient_id"])))
        .scalars()
        .all()
    )
    assert rows == []


async def test_mixed_currency_checkout_rejects_offsetting_portion_errors(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """DF-02 (GitHub #3): a large excess on one portion and an equally
    large shortfall on another used to cancel out in the aggregate
    check and pass with zero complaint, silently attributing the wrong
    amount to each individual payment. The new per-portion bound must
    reject this before the aggregate check is even reached."""
    ctx = await _setup(db_session)
    resp = await _checkout(
        client,
        ctx,
        [
            {
                "amount": "50.00",
                "currency": "USD",
                "method": "cash",
                "allocations": [{"target_type": "on_account", "amount": "60.00"}],
            },
            {
                "amount": "4000000",
                "currency": "LBP",
                "method": "cash",
                "allocations": [{"target_type": "on_account", "amount": "30.00"}],
            },
        ],
    )
    assert resp.status_code == 422, resp.text
    assert "base-currency equivalent" in resp.text


async def test_mixed_currency_checkout_rejects_a_remainder_beyond_tolerance(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    ctx = await _setup(db_session)
    resp = await _checkout(
        client,
        ctx,
        [
            {
                "amount": "50.00",
                "currency": "USD",
                "method": "cash",
                "allocations": [{"target_type": "on_account", "amount": "40.00"}],
            },
            {
                "amount": "4000000",
                "currency": "LBP",
                "method": "cash",
                "allocations": [{"target_type": "on_account", "amount": "40.00"}],
            },
        ],
    )
    assert resp.status_code == 422, resp.text
