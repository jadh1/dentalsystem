"""Tenant isolation for payments/events.py's event-driven earned-ledger
handlers (GitHub #203/#204 follow-up on the tenant_scope_convention fix).

Corrected threat model (found while writing this test's first draft —
documented rather than silently dropped): `BudgetItem.treatment_id` is a
real FK to `treatments.id`, a globally-unique primary key, and a
`Treatment` row belongs to exactly one clinic. So two *different* clinics
genuinely cannot have a `BudgetItem` pointing at the *same* `treatment_id`
row — the literal "collision" scenario is prevented by the schema itself,
not just by convention. The actual gap `_accepted_budget_item_total`'s
missing `clinic_id` filter opened was narrower but still real: a
malformed or mismatched event payload (one whose `clinic_id` and
`treatment_id` don't actually belong to the same real clinic — a bug
upstream, a replayed/forged payload) would have the pre-fix code happily
resolve and return the *other* clinic's real, valid budget-item total,
silently mis-booking that dollar amount against the claiming clinic's own
earned ledger instead of rejecting the mismatch. These tests force
exactly that mismatch and assert the fix refuses to resolve across it
(returns `None`, same as "no budget item for this treatment" — the
handler's own existing fallback to the raw event price, never a
fabricated cross-clinic number).
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership
from app.modules.budget.models import Budget, BudgetItem
from app.modules.catalog.models import TreatmentCatalogItem, TreatmentCategory
from app.modules.odontogram.models import Treatment
from app.modules.payments.events import _accepted_budget_item_total, on_treatment_performed


async def _make_clinic_with_budget_item(
    db: AsyncSession,
    *,
    discount_value: Decimal,
    unit_price: Decimal,
    user_id,
    patient_id,
) -> dict:
    """One self-contained clinic with its own Treatment + accepted budget
    line (discounted by `discount_value` percent). Each call gets its own
    clinic AND its own treatment_id (enforced by the real FK) — the tests
    below deliberately pass clinic A's id alongside clinic B's treatment_id
    to simulate a mismatched/forged event payload."""
    clinic = Clinic(
        id=uuid4(),
        name=f"Tenant Isolation Test Clinic {uuid4().hex[:6]}",
        tax_id=f"B{uuid4().int % 10**8:08d}",
        address={},
        settings={},
    )
    db.add(clinic)
    await db.flush()

    category = TreatmentCategory(
        id=uuid4(), clinic_id=clinic.id, key=f"tenant_iso_{uuid4().hex[:6]}", names={"en": "T"}
    )
    db.add(category)
    await db.flush()

    catalog_item = TreatmentCatalogItem(
        id=uuid4(),
        clinic_id=clinic.id,
        category_id=category.id,
        internal_code=f"TI-{uuid4().hex[:6]}",
        names={"en": "Treatment"},
        default_price=unit_price,
        treatment_scope="whole_tooth",
    )
    db.add(catalog_item)
    await db.flush()

    treatment = Treatment(
        id=uuid4(),
        clinic_id=clinic.id,
        patient_id=patient_id,
        clinical_type="filling_composite",
        scope="tooth",
        catalog_item_id=catalog_item.id,
        status="performed",
        recorded_at=datetime.now(UTC),
    )
    db.add(treatment)
    await db.flush()

    budget = Budget(
        id=uuid4(),
        clinic_id=clinic.id,
        patient_id=patient_id,
        budget_number=f"PRES-TI-{uuid4().hex[:6]}",
        version=1,
        status="accepted",
        valid_from=date.today(),
        created_by=user_id,
    )
    db.add(budget)
    await db.flush()

    # Bypassing BudgetItemService (the real creation path), which would
    # normally compute line_subtotal/line_discount/line_total — these
    # three are what EffectiveRateView/net_line_amount actually read
    # (see budget/pricing.py), so this fixture computes them itself
    # rather than leaving them at their 0.00 column default.
    line_subtotal = unit_price
    line_discount = (
        (line_subtotal * discount_value / Decimal("100")).quantize(Decimal("0.01"))
        if discount_value
        else Decimal("0.00")
    )
    line_total = line_subtotal - line_discount

    item = BudgetItem(
        id=uuid4(),
        clinic_id=clinic.id,
        budget_id=budget.id,
        catalog_item_id=catalog_item.id,
        treatment_id=treatment.id,
        unit_price=unit_price,
        quantity=1,
        discount_type="percentage" if discount_value else None,
        discount_value=discount_value or None,
        line_subtotal=line_subtotal,
        line_discount=line_discount,
        line_tax=Decimal("0.00"),
        line_total=line_total,
    )
    db.add(item)
    await db.commit()

    return {"clinic": clinic, "budget": budget, "item": item, "treatment": treatment}


async def _acting_user_id(db: AsyncSession, clinic_id) -> object:
    membership = (
        await db.execute(select(ClinicMembership).where(ClinicMembership.clinic_id == clinic_id))
    ).scalar_one()
    return membership.user_id


@pytest.mark.asyncio
async def test_accepted_budget_item_total_refuses_a_treatment_id_from_another_clinic(
    db_session: AsyncSession, test_patient, test_clinic
):
    """Clinic B's treatment_id is real and has a real, valid budget item —
    just not clinic A's. Asking for it under clinic A's clinic_id must
    return None (the handler's existing "no budget item" fallback),
    never clinic B's actual accepted total."""
    user_id = await _acting_user_id(db_session, test_clinic.id)

    clinic_a = await _make_clinic_with_budget_item(
        db_session,
        discount_value=Decimal("0"),
        unit_price=Decimal("100.00"),
        user_id=user_id,
        patient_id=test_patient.id,
    )
    clinic_b = await _make_clinic_with_budget_item(
        db_session,
        discount_value=Decimal("50"),
        unit_price=Decimal("100.00"),
        user_id=user_id,
        patient_id=test_patient.id,
    )

    # Clinic A asking about its OWN treatment: resolves normally.
    own_total = await _accepted_budget_item_total(
        db_session, clinic_a["clinic"].id, clinic_a["treatment"].id
    )
    assert own_total == Decimal("100.00")

    # Clinic A's clinic_id paired with clinic B's treatment_id (a
    # mismatched/forged payload) — must refuse to resolve, not return
    # clinic B's real 50.00 total.
    mismatched = await _accepted_budget_item_total(
        db_session, clinic_a["clinic"].id, clinic_b["treatment"].id
    )
    assert mismatched is None, "must never resolve a treatment_id belonging to a different clinic"

    # Sanity: clinic B's own lookup under its own clinic_id still works.
    b_own_total = await _accepted_budget_item_total(
        db_session, clinic_b["clinic"].id, clinic_b["treatment"].id
    )
    assert b_own_total == Decimal("50.00")


@pytest.mark.asyncio
async def test_on_treatment_performed_falls_back_to_the_event_price_on_a_clinic_mismatch(
    db_session: AsyncSession, test_patient, test_clinic, monkeypatch: pytest.MonkeyPatch
):
    """Handler-level proof: a payload naming clinic A's clinic_id but
    clinic B's treatment_id must book the event's own raw price (the
    existing no-budget-item fallback), never clinic B's real accepted
    total — confirming the fix closes this at the one real call site,
    not just inside the helper function in isolation."""
    user_id = await _acting_user_id(db_session, test_clinic.id)

    clinic_a = await _make_clinic_with_budget_item(
        db_session,
        discount_value=Decimal("0"),
        unit_price=Decimal("200.00"),
        user_id=user_id,
        patient_id=test_patient.id,
    )
    clinic_b = await _make_clinic_with_budget_item(
        db_session,
        discount_value=Decimal("0"),
        unit_price=Decimal("9.00"),
        user_id=user_id,
        patient_id=test_patient.id,
    )

    booked: list[dict] = []

    async def _fake_upsert(data, source_event, *, db, amount_override=None):
        booked.append({"data": data, "amount_override": amount_override})

    async def _fake_sum_existing(*args, **kwargs):
        return Decimal("0")

    monkeypatch.setattr("app.modules.payments.events._upsert_earned_entry", _fake_upsert)
    monkeypatch.setattr("app.modules.payments.events._sum_existing_earned", _fake_sum_existing)

    # clinic_id names clinic A; treatment_id actually belongs to clinic B.
    await on_treatment_performed(
        {
            "clinic_id": str(clinic_a["clinic"].id),
            "patient_id": str(test_patient.id),
            "treatment_id": str(clinic_b["treatment"].id),
            "unit_price": "321.00",
        },
        db=db_session,
    )

    assert len(booked) == 1
    assert booked[0]["amount_override"] == Decimal("321.00"), (
        "on a clinic/treatment mismatch, must book the event's own raw price "
        "(the existing no-budget-item fallback) — never clinic B's real 9.00 total"
    )
