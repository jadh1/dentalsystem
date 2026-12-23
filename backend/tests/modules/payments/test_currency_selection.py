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
from sqlalchemy import select, text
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


async def _setup(
    db: AsyncSession, *, with_rate: bool = True, clinic_currency: str | None = None
) -> dict:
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
        currency=clinic_currency,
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
        "user_id": str(user.id),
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


async def test_omitted_currency_still_converts_when_clinic_overrides_to_secondary(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """GitHub #157: the router only forwarded organization_id to
    record_payment when the client's request body *explicitly* set a
    currency. A clinic whose own currency override is the organization's
    secondary currency (LBP here) resolves to that currency via
    effective_currency() even when the client omits `currency` entirely -
    but organization_id=None made record_payment skip FX conversion,
    recording the raw LBP amount as if it were already the USD
    equivalent. Omitting `currency` must convert exactly like explicitly
    passing it.
    """
    ctx = await _setup(db_session, clinic_currency="LBP")
    resp = await _pay(
        client,
        ctx,
        {
            # currency deliberately omitted - must resolve to the
            # clinic's own override (LBP) and still convert.
            "amount": "4000000",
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


async def test_patient_ledger_payment_row_exposes_base_currency_equivalent(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """GitHub #184: the frontend's reallocation action reads
    ``base_currency_equivalent`` off the ledger timeline row (never
    ``amount``, the native collected figure) — this is the field that
    was missing from the response entirely, forcing the UI onto the
    wrong number for any non-base-currency payment."""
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

    ledger = await client.get(
        f"/api/v1/payments/patients/{ctx['patient_id']}/ledger?clinic_id={ctx['clinic_id']}",
        headers=ctx["headers"],
    )
    assert ledger.status_code == 200, ledger.text
    row = next(
        e
        for e in ledger.json()["data"]["timeline"]
        if e["entry_type"] == "payment" and e["reference_id"] == payment_id
    )
    assert Decimal(row["amount"]) == Decimal("4000000")
    assert Decimal(row["base_currency_equivalent"]) == Decimal("40.00")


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


async def _checkout(
    client: AsyncClient, ctx: dict, portions: list[dict], *, idempotency_key: str | None = None
) -> dict:
    body = {
        "patient_id": ctx["patient_id"],
        "payment_date": "2026-12-17",
        "portions": portions,
    }
    if idempotency_key is not None:
        body["idempotency_key"] = idempotency_key
    return await client.post(
        f"/api/v1/payments/checkout?clinic_id={ctx['clinic_id']}",
        headers=ctx["headers"],
        json=body,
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


# ------------------------------------------- checkout idempotency
# ------------------------------------------- (GitHub #171, DF-170)
#
# A lost response on a mixed-currency checkout retry must never record the
# batch twice — the per-payment `idempotency_key` (#365) only covers one
# `record_payment` call, so this endpoint had no batch-level equivalent at
# all. `record_mixed_currency_checkout` now derives one key per portion
# from the caller's `idempotency_key` and reuses the existing per-payment
# dedup machinery, plus an explicit upfront fingerprint check.

_CHECKOUT_PORTIONS = [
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
]


async def test_checkout_idempotency_key_sequential_retry_returns_same_batch(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """A retried POST with the same key and the same payload must return
    the original batch untouched — not a second one."""
    ctx = await _setup(db_session)
    first = await _checkout(client, ctx, _CHECKOUT_PORTIONS, idempotency_key="co-0001")
    assert first.status_code == 201, first.text
    first_data = first.json()["data"]

    second = await _checkout(client, ctx, _CHECKOUT_PORTIONS, idempotency_key="co-0001")
    assert second.status_code == 201, second.text
    second_data = second.json()["data"]

    assert second_data["collection_batch_id"] == first_data["collection_batch_id"]
    assert {p["id"] for p in second_data["payments"]} == {p["id"] for p in first_data["payments"]}

    from app.modules.payments.models import Payment

    rows = (
        (await db_session.execute(select(Payment).where(Payment.clinic_id == ctx["clinic_id"])))
        .scalars()
        .all()
    )
    assert len(rows) == 2, "retry must not create a second batch of payments"


async def test_checkout_idempotency_key_changed_payload_is_rejected(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """Reusing a key with a different amount must be rejected, not
    silently returned as if it matched the original checkout."""
    ctx = await _setup(db_session)
    first = await _checkout(client, ctx, _CHECKOUT_PORTIONS, idempotency_key="co-0002")
    assert first.status_code == 201, first.text

    changed_portions = [
        {
            **_CHECKOUT_PORTIONS[0],
            "amount": "75.00",
            "allocations": [{"target_type": "on_account", "amount": "75.00"}],
        },
        _CHECKOUT_PORTIONS[1],
    ]
    second = await _checkout(client, ctx, changed_portions, idempotency_key="co-0002")
    assert second.status_code == 422, second.text
    assert "idempotency_key" in second.text

    from app.modules.payments.models import Payment

    rows = (
        (await db_session.execute(select(Payment).where(Payment.clinic_id == ctx["clinic_id"])))
        .scalars()
        .all()
    )
    assert len(rows) == 2, "the rejected retry must not mutate the original batch"
    assert {r.amount for r in rows} == {Decimal("50.00"), Decimal("4000000")}


async def test_checkout_distinct_keys_are_two_independent_batches(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """Two genuinely distinct checkouts (different keys) for the same
    patient/amounts must both be recorded — the key scopes retries, it
    must never suppress an intentional second, identical purchase."""
    ctx = await _setup(db_session)
    first = await _checkout(client, ctx, _CHECKOUT_PORTIONS, idempotency_key="co-0003a")
    second = await _checkout(client, ctx, _CHECKOUT_PORTIONS, idempotency_key="co-0003b")
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    assert (
        first.json()["data"]["collection_batch_id"] != second.json()["data"]["collection_batch_id"]
    )

    from app.modules.payments.models import Payment

    rows = (
        (await db_session.execute(select(Payment).where(Payment.clinic_id == ctx["clinic_id"])))
        .scalars()
        .all()
    )
    assert len(rows) == 4


async def test_checkout_idempotency_key_concurrent_race_converges_on_one_batch(
    db_session: AsyncSession, client: AsyncClient, monkeypatch
) -> None:
    """Two simultaneous requests sharing a key (lost-response retry fired
    before the first response came back) must converge on one batch, not
    create two — mirrors test_idempotency_key_concurrent_race_adopts_
    winner's single-payment proof, through the checkout wrapper."""
    from sqlalchemy import text as sa_text

    from app.modules.payments import workflow as wf

    ctx = await _setup(db_session)
    original = wf._validate_allocations_for_clinic
    injected = {"done": False}

    async def validate_then_race(db, clinic_id, allocations, patient_id):
        await original(db, clinic_id, allocations, patient_id)
        if not injected["done"]:
            injected["done"] = True
            # Simulate a concurrent duplicate checkout that already won the
            # first portion's row by the time ours reaches the INSERT.
            await db.execute(
                sa_text(
                    "INSERT INTO payments (id, clinic_id, patient_id, amount, currency, "
                    " base_currency_equivalent, collection_batch_id, method, payment_date, "
                    " recorded_by, idempotency_key, created_at, updated_at) "
                    "VALUES (gen_random_uuid(), :clinic, :patient, 50.00, 'USD', 50.00, "
                    " gen_random_uuid(), 'cash', CURRENT_DATE, :user, 'co-race:0', now(), now())"
                ),
                {
                    "clinic": ctx["clinic_id"],
                    "patient": ctx["patient_id"],
                    "user": ctx["user_id"],
                },
            )

    monkeypatch.setattr(wf, "_validate_allocations_for_clinic", validate_then_race)
    resp = await _checkout(client, ctx, _CHECKOUT_PORTIONS, idempotency_key="co-race")
    assert resp.status_code == 201, resp.text

    from app.modules.payments.models import Payment

    rows = (
        (await db_session.execute(select(Payment).where(Payment.clinic_id == ctx["clinic_id"])))
        .scalars()
        .all()
    )
    assert len(rows) == 2, "the race must converge on one batch, not create a duplicate"
    usd_row = next(r for r in rows if r.currency == "USD")
    assert usd_row.idempotency_key == "co-race:0"


# ------------------------------------------- three-decimal currencies
# ------------------------------------------- (GitHub #10, DF-09 CUR-DB)
#
# KWD/BHD/OMR use 3 decimal places (babel's get_currency_precision), not
# the 2 this module's amount columns assumed. Before the fix, a valid
# 3-decimal amount silently lost its third digit on write — Postgres
# rounds a NUMERIC(p, 2) insert to 2 decimals without raising, so this
# was invisible at the API layer too.


async def _setup_kwd_with_usd_secondary(db: AsyncSession, *, rate: Decimal) -> dict:
    """Same recipe as `_setup`, but base=KWD (3 decimals), secondary=USD —
    for proving the conversion path preserves the base currency's own
    precision, not a hardcoded 2 decimals."""
    org = Organization(
        id=uuid4(),
        name="KWD Currency Precision Test Org",
        base_currency="KWD",
        secondary_currency="USD",
    )
    db.add(org)
    await db.flush()

    db.add(
        OrganizationExchangeRateHistory(
            id=uuid4(),
            organization_id=org.id,
            base_currency="KWD",
            secondary_currency="USD",
            rate=rate,
            effective_from=datetime.now(UTC),
        )
    )

    user = User(
        id=uuid4(),
        email=f"curdb-{uuid4().hex[:8]}@example.com",
        password_hash=hash_password("Str0ngPassw0rd!!"),
        first_name="CurDb",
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
        name="KWD Currency Precision Test Clinic",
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
        first_name="CurDb",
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


async def test_payment_amount_round_trips_exactly_for_a_three_decimal_currency(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """A direct KWD payment (no conversion — currency == base currency)
    must preserve all 3 decimal places. Numeric(12, 2) would have
    silently rounded 12.345 to 12.35 (or 12.34, depending on the
    driver's rounding mode) with no error raised anywhere."""
    ctx = await _setup_kwd_with_usd_secondary(db_session, rate=Decimal("0.308"))
    resp = await _pay(
        client,
        ctx,
        {
            "amount": "12.345",
            "currency": "KWD",
            "method": "cash",
            "allocations": [{"target_type": "on_account", "amount": "12.345"}],
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()["data"]
    assert Decimal(data["amount"]) == Decimal("12.345")
    assert Decimal(data["base_currency_equivalent"]) == Decimal("12.345")

    # The JSON response alone isn't proof: `client`'s `get_db` override
    # hands the request the *same* `db_session` object this test holds, so
    # the response echoes whatever Python Decimal was assigned to the ORM
    # object in memory — never refreshed from Postgres after INSERT since
    # this column has no server-computed default. A column that silently
    # rounds on write would still show the original unrounded value here.
    # `expire_all()` forces the next read to hit Postgres for real.
    db_session.expire_all()
    row = (
        await db_session.execute(
            text("SELECT amount, base_currency_equivalent FROM payments WHERE id = :id"),
            {"id": data["id"]},
        )
    ).one()
    assert row.amount == Decimal("12.345"), (
        "the value actually persisted to Postgres, not just echoed back"
    )
    assert row.base_currency_equivalent == Decimal("12.345")


async def test_secondary_currency_conversion_preserves_three_decimal_base_currency(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """GitHub #10: `_resolve_currency_conversion` used to hardcode
    `.quantize(Decimal("0.01"))` regardless of the base currency's own
    precision. 27 USD at a rate of 8 (secondary units per 1 base unit)
    converts to exactly 3.375 KWD — the old hardcoded 2-decimal quantize
    would have rounded that to 3.38, silently discarding a real digit."""
    ctx = await _setup_kwd_with_usd_secondary(db_session, rate=Decimal("8"))
    resp = await _pay(
        client,
        ctx,
        {
            "amount": "27",
            "currency": "USD",
            "method": "cash",
            "allocations": [{"target_type": "on_account", "amount": "3.375"}],
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()["data"]
    assert Decimal(data["base_currency_equivalent"]) == Decimal("3.375")

    db_session.expire_all()
    row = (
        await db_session.execute(
            text("SELECT base_currency_equivalent FROM payments WHERE id = :id"),
            {"id": data["id"]},
        )
    ).one()
    assert row.base_currency_equivalent == Decimal("3.375")


async def test_cross_currency_payments_sum_to_base_equivalent_in_reports(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """GitHub #158: the exact fixture this issue was filed against — 50
    USD + 4,000,000 LBP at 100,000 LBP/USD must total 90 USD everywhere
    downstream, never the raw 4,000,050 a native-currency sum produces.
    """
    ctx = await _setup(db_session)
    await _pay(
        client,
        ctx,
        {
            "amount": "50.00",
            "currency": "USD",
            "method": "cash",
            "allocations": [{"target_type": "on_account", "amount": "50.00"}],
        },
    )
    await _pay(
        client,
        ctx,
        {
            "amount": "4000000",
            "currency": "LBP",
            "method": "cash",
            "allocations": [{"target_type": "on_account", "amount": "40.00"}],
        },
    )

    summary_resp = await client.get(
        "/api/v1/payments/reports/summary"
        f"?clinic_id={ctx['clinic_id']}&date_from=2026-12-01&date_to=2026-12-31",
        headers=ctx["headers"],
    )
    assert summary_resp.status_code == 200, summary_resp.text
    summary = summary_resp.json()["data"]
    assert Decimal(summary["total_collected"]) == Decimal("90.00")

    by_method_resp = await client.get(
        "/api/v1/payments/reports/by-method"
        f"?clinic_id={ctx['clinic_id']}&date_from=2026-12-01&date_to=2026-12-31",
        headers=ctx["headers"],
    )
    assert by_method_resp.status_code == 200, by_method_resp.text
    by_method = by_method_resp.json()["data"]
    assert len(by_method) == 1
    assert Decimal(by_method[0]["total"]) == Decimal("90.00")

    by_patients_resp = await client.post(
        f"/api/v1/payments/summary/by-patients?clinic_id={ctx['clinic_id']}",
        headers=ctx["headers"],
        json={"patient_ids": [ctx["patient_id"]]},
    )
    assert by_patients_resp.status_code == 200, by_patients_resp.text
    patient_summary = by_patients_resp.json()["data"]["summaries"][ctx["patient_id"]]
    assert Decimal(patient_summary["total_paid"]) == Decimal("90.00")
