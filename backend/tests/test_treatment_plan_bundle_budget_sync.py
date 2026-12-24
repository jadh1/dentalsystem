"""GitHub #50 (DF-49 · B10): adding a treatment bundle to a plan that
already has a linked (draft) budget must mirror every member in as its
own BudgetItem (via the existing per-item TREATMENT_PLAN_TREATMENT_ADDED
mirror, unmodified) AND distribute the bundle's implied discount across
those mirrored lines (via the new TREATMENT_PLAN_BUNDLE_ADDED handler in
budget/__init__.py) -- both inside the same transaction as the plan-side
request (ADR 0019).
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tests import test_treatment_plan as _tp

setup = _tp.setup
_create_treatment = _tp._create_treatment
_seed_global_catalog_item = _tp._seed_global_catalog_item
_sync = _tp._sync

BASE = "/api/v1/treatment_plan"


async def _create_bundle(
    db_session: AsyncSession,
    clinic_id: str,
    members: list[tuple[str, int]],
    bundle_price: float,
    name: str = "Sync test bundle",
) -> str:
    from app.modules.catalog.models import TreatmentBundle, TreatmentBundleMember

    bundle = TreatmentBundle(
        clinic_id=clinic_id, names={"en": name}, bundle_price=Decimal(str(bundle_price))
    )
    db_session.add(bundle)
    await db_session.flush()
    for idx, (item_id, qty) in enumerate(members):
        db_session.add(
            TreatmentBundleMember(
                bundle_id=bundle.id, catalog_item_id=item_id, quantity=qty, sequence=idx
            )
        )
    await db_session.commit()
    return str(bundle.id)


async def _create_confirmed_plan_with_budget(
    client: AsyncClient, auth_headers: dict, setup: dict, db_session: AsyncSession
) -> tuple[str, str]:
    """A plan with one seed treatment, confirmed so it has a linked draft
    budget, still in 'pending' (not locked -- locking starts once the
    budget is sent/accepted)."""
    plan_resp = await client.post(
        f"{BASE}/treatment-plans",
        headers=auth_headers,
        json={"patient_id": setup["patient_id"], "title": "Bundle sync"},
    )
    plan_id = plan_resp.json()["data"]["id"]

    seed_treatment = await _create_treatment(client, auth_headers, setup)
    seed_add = await client.post(
        f"{BASE}/treatment-plans/{plan_id}/items",
        headers=auth_headers,
        json={"treatment_id": seed_treatment},
    )
    assert seed_add.status_code == 201, seed_add.text

    confirm = await client.post(
        f"{BASE}/treatment-plans/{plan_id}/confirm", headers=auth_headers, json={}
    )
    assert confirm.status_code == 200, confirm.text
    budget_id = confirm.json()["data"]["budget_id"]
    assert budget_id
    await _sync(db_session)
    return plan_id, budget_id


@pytest.mark.asyncio
async def test_plan_add_bundle_discount_mirrors_into_budget_lines_atomically(
    client: AsyncClient, auth_headers: dict, setup: dict, db_session: AsyncSession
) -> None:
    """Worked example: cleaning 60.00 + whitening 150.00 (subtotal 210.00),
    bundle_price 180.00 -> implied discount 30.00, split 8.57/21.43 by
    each member's own base -- hand-computed independently of
    allocate_bundle_discount itself (30*60/210=8.571... -> 8.57;
    30*150/210=21.428... -> 21.43; 8.57+21.43=30.00 exactly, no drift
    correction needed for this particular pair)."""
    cleaning = await _seed_global_catalog_item(
        db_session, setup["clinic_id"], "SYNC-CLEAN", "Limpieza", "60.00"
    )
    whitening = await _seed_global_catalog_item(
        db_session, setup["clinic_id"], "SYNC-WHITE", "Blanqueamiento", "150.00"
    )
    bundle_id = await _create_bundle(
        db_session, setup["clinic_id"], [(cleaning, 1), (whitening, 1)], bundle_price=180.00
    )
    plan_id, budget_id = await _create_confirmed_plan_with_budget(
        client, auth_headers, setup, db_session
    )

    added = await client.post(
        f"{BASE}/treatment-plans/{plan_id}/items/bundle",
        headers=auth_headers,
        json={"bundle_id": bundle_id},
    )
    assert added.status_code == 201, added.text
    await _sync(db_session)

    budget_resp = await client.get(f"/api/v1/budget/budgets/{budget_id}", headers=auth_headers)
    assert budget_resp.status_code == 200, budget_resp.text
    items = budget_resp.json()["data"]["items"]

    bundle_lines = [i for i in items if i["bundle_id"] == bundle_id]
    assert len(bundle_lines) == 2
    assert {i["bundle_instance_id"] for i in bundle_lines} == {
        bundle_lines[0]["bundle_instance_id"]
    }

    by_price = {float(i["unit_price"]): i for i in bundle_lines}
    assert float(by_price[60.00]["discount_value"]) == 8.57
    assert float(by_price[150.00]["discount_value"]) == 21.43
    total_discount = sum(float(i["discount_value"]) for i in bundle_lines)
    assert total_discount == 30.00


@pytest.mark.asyncio
async def test_plan_add_bundle_no_op_when_plan_has_no_linked_budget(
    client: AsyncClient, auth_headers: dict, setup: dict, db_session: AsyncSession
) -> None:
    """A draft plan with no confirmed budget yet: the per-item mirror
    handler mirrors nothing (no budget_id in the payload), and the new
    bundle-discount handler must no-op identically, not error."""
    cleaning = await _seed_global_catalog_item(
        db_session, setup["clinic_id"], "SYNC-NOBUDGET", "Limpieza", "60.00"
    )
    bundle_id = await _create_bundle(db_session, setup["clinic_id"], [(cleaning, 1)], 50.00)

    plan_resp = await client.post(
        f"{BASE}/treatment-plans",
        headers=auth_headers,
        json={"patient_id": setup["patient_id"], "title": "No budget yet"},
    )
    plan_id = plan_resp.json()["data"]["id"]

    response = await client.post(
        f"{BASE}/treatment-plans/{plan_id}/items/bundle",
        headers=auth_headers,
        json={"bundle_id": bundle_id},
    )
    assert response.status_code == 201, response.text

    from app.modules.budget.models import BudgetItem

    rows = (
        (
            await db_session.execute(
                select(BudgetItem).where(BudgetItem.clinic_id == setup["clinic_id"])
            )
        )
        .scalars()
        .all()
    )
    assert list(rows) == []


@pytest.mark.asyncio
async def test_plan_add_bundle_event_handler_failure_rolls_back_the_whole_request(
    client: AsyncClient, auth_headers: dict, setup: dict, db_session: AsyncSession
) -> None:
    """ADR 0019: the bundle-discount handler shares the publisher's
    transaction. If it blows up, the plan's own add_bundle request must
    fail too -- not leave the plan items committed with an un-discounted
    (or half-discounted) mirror on the budget side."""
    cleaning = await _seed_global_catalog_item(
        db_session, setup["clinic_id"], "SYNC-FAIL", "Limpieza", "60.00"
    )
    bundle_id = await _create_bundle(db_session, setup["clinic_id"], [(cleaning, 1)], 50.00)
    plan_id, _budget_id = await _create_confirmed_plan_with_budget(
        client, auth_headers, setup, db_session
    )

    with patch(
        "app.modules.budget.service.BudgetService._distribute_bundle_discount",
        new=AsyncMock(side_effect=RuntimeError("boom")),
    ):
        with pytest.raises(Exception):
            await client.post(
                f"{BASE}/treatment-plans/{plan_id}/items/bundle",
                headers=auth_headers,
                json={"bundle_id": bundle_id},
            )

    await _sync(db_session)
    listing = await client.get(f"{BASE}/treatment-plans/{plan_id}", headers=auth_headers)
    # Only the original seed item from plan creation -- the failed
    # bundle add left nothing behind.
    assert len(listing.json()["data"]["items"]) == 1


@pytest.mark.asyncio
async def test_bundle_added_handler_never_crashes_on_a_missing_bundle_price(
    client: AsyncClient, auth_headers: dict, setup: dict, db_session: AsyncSession
) -> None:
    """Confirmed runtime defect (QA governance program, 2026-12-24):
    ``_on_bundle_added_to_plan`` passed ``data.get("bundle_price")``
    straight into ``Decimal(...)`` with no guard, unlike every other
    required field in the same payload (``budget_id``, ``clinic_id``,
    ``members``), which the handler already early-returns on. The one
    real publisher (``treatment_plan.service.add_bundle``) always sets
    it from ``TreatmentBundle.bundle_price`` (NOT NULL) today, but this
    is a snapshot-only cross-module event with no schema enforcement at
    the bus boundary (see this module's own CLAUDE.md) -- nothing
    guarantees every future publisher, or a hand-built event, keeps
    doing so. Invokes the handler directly with a payload that omits
    the field, the same way a future caller's bug would, rather than
    trying to coerce the real publisher into skipping it.
    """
    from app.modules.budget import BudgetModule
    from app.modules.budget.models import BudgetItem

    cleaning = await _seed_global_catalog_item(
        db_session, setup["clinic_id"], "SYNC-NOPRICE", "Limpieza", "60.00"
    )
    bundle_id = await _create_bundle(db_session, setup["clinic_id"], [(cleaning, 1)], 50.00)
    plan_id, budget_id = await _create_confirmed_plan_with_budget(
        client, auth_headers, setup, db_session
    )

    added = await client.post(
        f"{BASE}/treatment-plans/{plan_id}/items/bundle",
        headers=auth_headers,
        json={"bundle_id": bundle_id},
    )
    assert added.status_code == 201, added.text
    await _sync(db_session)

    rows = (
        (
            await db_session.execute(
                select(BudgetItem).where(BudgetItem.budget_id == budget_id)
            )
        )
        .scalars()
        .all()
    )
    member_item = next(i for i in rows if str(i.bundle_id) == bundle_id)
    discount_before = member_item.discount_value

    module = BudgetModule()
    # Must not raise -- pre-fix, Decimal(None) crashed with TypeError.
    await module._on_bundle_added_to_plan(
        {
            "plan_id": plan_id,
            "clinic_id": setup["clinic_id"],
            "budget_id": budget_id,
            "bundle_id": bundle_id,
            "bundle_price": None,
            "bundle_name_snapshot": {"en": "Broken payload bundle"},
            "bundle_instance_id": str(member_item.bundle_instance_id),
            "members": [{"treatment_id": str(member_item.treatment_id)}],
        },
        db=db_session,
    )

    await db_session.refresh(member_item)
    # No discount was (re-)distributed from the malformed event -- the
    # handler no-op'd instead of crashing or applying a bogus discount.
    assert member_item.discount_value == discount_before
