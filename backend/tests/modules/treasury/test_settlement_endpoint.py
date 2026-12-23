"""HTTP surface for settlements — ``POST /settlements``, ``POST
/settlements/{id}/reverse``, ``GET /settlements`` (financial
architecture program, F6, Task 19).

``SettlementService.confirm_settlement``/``reverse_settlement`` (Tasks
15/18) are already fully tested at the service layer in
``test_settlement.py`` — this file proves the HTTP wiring itself: request
schemas map to the real service calls correctly, service-raised
exceptions become the right status codes, the RBAC boundary holds, and
``reversal_type`` is genuinely required at the schema layer (not merely
inferred or optional) so a malformed request never reaches the service
at all.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership, User
from app.modules.treasury.models import TreasuryEntry
from app.modules.treasury.posting import post_payment_recorded
from app.modules.treasury.service import TreasuryService


def _payment_payload(clinic_id: UUID, *, payment_id: UUID, amount: str) -> dict:
    now = datetime.now(UTC)
    return {
        "clinic_id": str(clinic_id),
        "payment_id": str(payment_id),
        "patient_id": str(uuid4()),
        "amount": amount,
        "currency": "USD",
        "method": "card",
        "payment_date": now.date().isoformat(),
        "occurred_at": now.isoformat(),
    }


async def _pending_clearing_entry(db: AsyncSession, clinic: Clinic, amount: str):
    """A real pending card_clearing entry, via the same production path
    every settlement test in this module uses — auto-creates the
    clinic's default card_clearing account via routing, not a hand-built
    row."""
    return await post_payment_recorded(
        db, _payment_payload(clinic.id, payment_id=uuid4(), amount=amount)
    )


@pytest.mark.asyncio
async def test_confirm_settlement_via_http_creates_the_settlement_and_all_three_legs(
    client, auth_headers, db_session: AsyncSession, test_clinic: Clinic
):
    pending = await _pending_clearing_entry(db_session, test_clinic, "200.000")
    bank = await TreasuryService.create_account(
        db_session, test_clinic.id, {"name": "Settlement Bank", "kind": "bank", "currency": "USD"}
    )
    await db_session.commit()

    response = await client.post(
        "/api/v1/treasury/settlements",
        json={
            "idempotency_key": f"settle-{uuid4()}",
            "card_clearing_account_id": str(pending.account_id),
            "bank_account_id": str(bank.id),
            "selections": [{"source_entry_id": str(pending.id), "amount": "200.000"}],
            "fee_amount": "5.000",
        },
        headers=auth_headers,
    )
    assert response.status_code == 201
    data = response.json()["data"]
    assert Decimal(data["gross_amount"]) == Decimal("200.000")
    assert Decimal(data["fee_amount"]) == Decimal("5.000")
    assert Decimal(data["net_amount"]) == Decimal("195.000")
    assert data["status"] == "confirmed"

    # The response is the CardSettlement row itself — verify the HTTP
    # call genuinely posted all three underlying TreasuryEntry legs too,
    # not just a settlement row with no legs behind it.
    settlement_id = UUID(data["id"])
    legs = (
        (
            await db_session.execute(
                select(TreasuryEntry).where(TreasuryEntry.source_id == settlement_id)
            )
        )
        .scalars()
        .all()
    )
    assert {leg.kind for leg in legs} == {"settlement_out", "settlement_in"}
    assert len(legs) == 3


@pytest.mark.asyncio
async def test_list_settlements_returns_what_was_confirmed(
    client, auth_headers, db_session: AsyncSession, test_clinic: Clinic
):
    pending = await _pending_clearing_entry(db_session, test_clinic, "80.000")
    bank = await TreasuryService.create_account(
        db_session, test_clinic.id, {"name": "Bank A", "kind": "bank", "currency": "USD"}
    )
    await db_session.commit()

    key = f"settle-{uuid4()}"
    created = await client.post(
        "/api/v1/treasury/settlements",
        json={
            "idempotency_key": key,
            "card_clearing_account_id": str(pending.account_id),
            "bank_account_id": str(bank.id),
            "selections": [{"source_entry_id": str(pending.id), "amount": "80.000"}],
            "fee_amount": "0",
        },
        headers=auth_headers,
    )
    assert created.status_code == 201
    settlement_id = created.json()["data"]["id"]

    listed = await client.get("/api/v1/treasury/settlements", headers=auth_headers)
    assert listed.status_code == 200
    ids = {row["id"] for row in listed.json()["data"]}
    assert settlement_id in ids


@pytest.mark.asyncio
async def test_confirm_settlement_duplicate_idempotency_key_with_different_content_is_409(
    client, auth_headers, db_session: AsyncSession, test_clinic: Clinic
):
    pending_a = await _pending_clearing_entry(db_session, test_clinic, "50.000")
    pending_b = await _pending_clearing_entry(db_session, test_clinic, "60.000")
    bank = await TreasuryService.create_account(
        db_session, test_clinic.id, {"name": "Bank B", "kind": "bank", "currency": "USD"}
    )
    await db_session.commit()

    key = f"settle-{uuid4()}"
    first = await client.post(
        "/api/v1/treasury/settlements",
        json={
            "idempotency_key": key,
            "card_clearing_account_id": str(pending_a.account_id),
            "bank_account_id": str(bank.id),
            "selections": [{"source_entry_id": str(pending_a.id), "amount": "50.000"}],
            "fee_amount": "0",
        },
        headers=auth_headers,
    )
    assert first.status_code == 201

    conflicting = await client.post(
        "/api/v1/treasury/settlements",
        json={
            "idempotency_key": key,
            "card_clearing_account_id": str(pending_b.account_id),
            "bank_account_id": str(bank.id),
            "selections": [{"source_entry_id": str(pending_b.id), "amount": "60.000"}],
            "fee_amount": "0",
        },
        headers=auth_headers,
    )
    assert conflicting.status_code == 409


@pytest.mark.asyncio
async def test_confirm_settlement_with_invalid_selection_is_422_not_500(
    client, auth_headers, test_clinic: Clinic
):
    """A selection naming an entry that doesn't exist is a client input
    problem (422), not an unhandled server error (500) — confirms the
    router's ``except ValueError`` catches what
    ``SettlementService.confirm_settlement`` raises for this case rather
    than letting it fall through to the global exception handler."""
    bank = await client.post(
        "/api/v1/treasury/accounts",
        json={"name": "Bank C", "kind": "bank"},
        headers=auth_headers,
    )
    assert bank.status_code == 201

    response = await client.post(
        "/api/v1/treasury/settlements",
        json={
            "idempotency_key": f"settle-{uuid4()}",
            "card_clearing_account_id": str(uuid4()),
            "bank_account_id": bank.json()["data"]["id"],
            "selections": [{"source_entry_id": str(uuid4()), "amount": "10.000"}],
            "fee_amount": "0",
        },
        headers=auth_headers,
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_reverse_settlement_via_http_reopens_the_correct_amount(
    client, auth_headers, db_session: AsyncSession, test_clinic: Clinic
):
    pending = await _pending_clearing_entry(db_session, test_clinic, "200.000")
    bank = await TreasuryService.create_account(
        db_session, test_clinic.id, {"name": "Bank D", "kind": "bank", "currency": "USD"}
    )
    await db_session.commit()

    confirmed = await client.post(
        "/api/v1/treasury/settlements",
        json={
            "idempotency_key": f"settle-{uuid4()}",
            "card_clearing_account_id": str(pending.account_id),
            "bank_account_id": str(bank.id),
            "selections": [{"source_entry_id": str(pending.id), "amount": "200.000"}],
            "fee_amount": "5.000",
        },
        headers=auth_headers,
    )
    assert confirmed.status_code == 201
    settlement_id = confirmed.json()["data"]["id"]

    reversed_resp = await client.post(
        f"/api/v1/treasury/settlements/{settlement_id}/reverse",
        json={
            "reversal_idempotency_key": f"rev-{uuid4()}",
            "reversal_type": "correction",
            "reason": "recorded against the wrong processor batch",
            "fee_was_incurred": False,
        },
        headers=auth_headers,
    )
    assert reversed_resp.status_code == 201
    body = reversed_resp.json()["data"]
    assert Decimal(body["reopened_amount"]) == Decimal("195.000")
    assert Decimal(body["fee_reversed"]) == Decimal("5.000")
    assert body["partial"] is False
    assert body["settlement"]["status"] == "reversed"


@pytest.mark.asyncio
async def test_reverse_settlement_fully_consumed_is_409(
    client, auth_headers, db_session: AsyncSession, test_clinic: Clinic
):
    pending = await _pending_clearing_entry(db_session, test_clinic, "100.000")
    bank = await TreasuryService.create_account(
        db_session, test_clinic.id, {"name": "Bank E", "kind": "bank", "currency": "USD"}
    )
    await db_session.commit()

    confirmed = await client.post(
        "/api/v1/treasury/settlements",
        json={
            "idempotency_key": f"settle-{uuid4()}",
            "card_clearing_account_id": str(pending.account_id),
            "bank_account_id": str(bank.id),
            "selections": [{"source_entry_id": str(pending.id), "amount": "100.000"}],
            "fee_amount": "0",
        },
        headers=auth_headers,
    )
    settlement_id = confirmed.json()["data"]["id"]

    first = await client.post(
        f"/api/v1/treasury/settlements/{settlement_id}/reverse",
        json={
            "reversal_idempotency_key": f"rev-{uuid4()}",
            "reversal_type": "correction",
            "reason": "first reversal",
            "fee_was_incurred": True,
        },
        headers=auth_headers,
    )
    assert first.status_code == 201

    second = await client.post(
        f"/api/v1/treasury/settlements/{settlement_id}/reverse",
        json={
            "reversal_idempotency_key": f"rev-{uuid4()}",
            "reversal_type": "correction",
            "reason": "second, independent attempt",
            "fee_was_incurred": True,
        },
        headers=auth_headers,
    )
    assert second.status_code == 409
    assert "fully consumed" in second.json()["message"]


@pytest.mark.asyncio
async def test_reverse_settlement_requires_reversal_type_at_the_schema_layer(
    client, auth_headers, db_session: AsyncSession, test_clinic: Clinic
):
    """Task 19's own named requirement: ``reversal_type`` is a required
    field at the API layer, not optional/inferred — omitting it must
    fail Pydantic request validation (422) before the request body ever
    reaches ``SettlementService.reverse_settlement``, for a settlement
    id that doesn't even need to exist since the schema check happens
    first."""
    response = await client.post(
        f"/api/v1/treasury/settlements/{uuid4()}/reverse",
        json={
            "reversal_idempotency_key": f"rev-{uuid4()}",
            "reason": "missing reversal_type on purpose",
        },
        headers=auth_headers,
    )
    assert response.status_code == 422
    # Plain FastAPI/Pydantic request-validation shape (no custom
    # RequestValidationError handler is registered in app/main.py, unlike
    # HTTPException/DBAPIError — only those two get the app's own
    # ErrorResponse envelope): {"detail": [{"loc": [...], ...}, ...]}.
    detail = response.json()["detail"]
    assert any("reversal_type" in entry.get("loc", []) for entry in detail)


@pytest.mark.asyncio
async def test_settlement_endpoints_deny_roles_without_treasury_grant(
    client, db_session: AsyncSession, test_clinic: Clinic
):
    """Same shape as ``test_treasury.py``'s own
    ``test_denies_roles_without_treasury_grant`` — a clinic member whose
    role lacks any treasury grant gets 403 on every settlement route."""
    from app.core.auth.service import create_access_token, hash_password

    user = User(
        id=uuid4(),
        email=f"no-grant-{uuid4().hex[:6]}@t.c",
        password_hash=hash_password("TestPass1234"),
        first_name="N",
        last_name="G",
        is_active=True,
    )
    db_session.add(user)
    await db_session.flush()
    db_session.add(
        ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=test_clinic.id, role="guest")
    )
    await db_session.commit()
    headers = {"Authorization": f"Bearer {create_access_token(user.id, token_version=0)}"}

    assert (await client.get("/api/v1/treasury/settlements", headers=headers)).status_code == 403
    assert (
        await client.post(
            "/api/v1/treasury/settlements",
            json={
                "idempotency_key": f"settle-{uuid4()}",
                "card_clearing_account_id": str(uuid4()),
                "bank_account_id": str(uuid4()),
                "selections": [{"source_entry_id": str(uuid4()), "amount": "1"}],
                "fee_amount": "0",
            },
            headers=headers,
        )
    ).status_code == 403
    assert (
        await client.post(
            f"/api/v1/treasury/settlements/{uuid4()}/reverse",
            json={
                "reversal_idempotency_key": f"rev-{uuid4()}",
                "reversal_type": "correction",
                "reason": "should never reach the handler",
                "fee_was_incurred": True,
            },
            headers=headers,
        )
    ).status_code == 403
