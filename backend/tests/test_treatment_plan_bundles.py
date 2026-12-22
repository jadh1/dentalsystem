"""GitHub #50 (DF-49 · B10): adding a treatment bundle to a plan expands
each member's quantity into independent Treatment/PlannedTreatmentItem
rows, tagged with a shared bundle_instance_id for display grouping only.
Bundle discounting never touches Treatment.price_snapshot — it is
distributed downstream, on the budget/invoice line layer (see
test_budget_bundles.py / test_treatment_plan_bundle_budget_sync.py).
"""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests import test_treatment_plan as _tp

setup = _tp.setup
_seed_global_catalog_item = _tp._seed_global_catalog_item
_activate_plan = _tp._activate_plan
_sync = _tp._sync

BASE = "/api/v1/treatment_plan"
CATALOG_BASE = "/api/v1/catalog"


async def _create_bundle(
    db_session: AsyncSession,
    clinic_id: str,
    members: list[tuple[str, int]],
    bundle_price: float,
) -> str:
    """Direct ORM insert, not the catalog API -- this module's own
    ``setup`` fixture grants the test user only the ``dentist`` role
    (``catalog.read``, not ``catalog.write``), matching how
    ``_seed_global_catalog_item`` already creates catalog items."""
    from app.modules.catalog.models import TreatmentBundle, TreatmentBundleMember

    bundle = TreatmentBundle(
        clinic_id=clinic_id,
        names={"en": "Plan test bundle"},
        bundle_price=Decimal(str(bundle_price)),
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


async def _create_plan(client: AsyncClient, auth_headers: dict, setup: dict, title: str) -> str:
    response = await client.post(
        f"{BASE}/treatment-plans",
        headers=auth_headers,
        json={"patient_id": setup["patient_id"], "title": title},
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]["id"]


@pytest.mark.asyncio
async def test_add_bundle_expands_quantity_into_independent_treatments(
    client: AsyncClient, auth_headers: dict, setup: dict, db_session: AsyncSession
) -> None:
    cleaning = await _seed_global_catalog_item(
        db_session, setup["clinic_id"], "TPB-CLEAN", "Limpieza", "60.00"
    )
    whitening = await _seed_global_catalog_item(
        db_session, setup["clinic_id"], "TPB-WHITE", "Blanqueamiento", "150.00"
    )
    bundle_id = await _create_bundle(
        db_session, setup["clinic_id"], [(cleaning, 3), (whitening, 1)], bundle_price=300.00
    )
    plan_id = await _create_plan(client, auth_headers, setup, "Bundle expand")

    response = await client.post(
        f"{BASE}/treatment-plans/{plan_id}/items/bundle",
        headers=auth_headers,
        json={"bundle_id": bundle_id},
    )
    assert response.status_code == 201, response.text
    items = response.json()["data"]
    assert len(items) == 4  # 3 cleaning units + 1 whitening

    treatment_ids = {i["treatment_id"] for i in items}
    assert len(treatment_ids) == 4  # uq_planned_item_treatment: every row its own Treatment

    instance_ids = {i["bundle_instance_id"] for i in items}
    assert len(instance_ids) == 1
    assert None not in instance_ids
    assert all(i["bundle_id"] == bundle_id for i in items)
    assert all(i["bundle_name_snapshot"] == {"en": "Plan test bundle"} for i in items)


@pytest.mark.asyncio
async def test_add_bundle_each_member_snapshots_full_catalog_price_no_discount_baked_in(
    client: AsyncClient, auth_headers: dict, setup: dict, db_session: AsyncSession
) -> None:
    cleaning = await _seed_global_catalog_item(
        db_session, setup["clinic_id"], "TPB-CLEAN2", "Limpieza", "60.00"
    )
    whitening = await _seed_global_catalog_item(
        db_session, setup["clinic_id"], "TPB-WHITE2", "Blanqueamiento", "150.00"
    )
    # Deeply discounted bundle: 180 instead of 210.
    bundle_id = await _create_bundle(
        db_session, setup["clinic_id"], [(cleaning, 1), (whitening, 1)], bundle_price=180.00
    )
    plan_id = await _create_plan(client, auth_headers, setup, "Bundle snapshot")

    response = await client.post(
        f"{BASE}/treatment-plans/{plan_id}/items/bundle",
        headers=auth_headers,
        json={"bundle_id": bundle_id},
    )
    assert response.status_code == 201, response.text
    items = response.json()["data"]

    from app.modules.odontogram.models import Treatment

    for item in items:
        treatment = await db_session.get(Treatment, item["treatment_id"])
        # Each member's own full catalog price, never discounted.
        if str(treatment.catalog_item_id) == cleaning:
            assert treatment.price_snapshot == Decimal("60.00")
        else:
            assert treatment.price_snapshot == Decimal("150.00")


@pytest.mark.asyncio
async def test_add_bundle_rejects_unknown_bundle_id_with_zero_items_created(
    client: AsyncClient, auth_headers: dict, setup: dict
) -> None:
    plan_id = await _create_plan(client, auth_headers, setup, "Bundle unknown")

    response = await client.post(
        f"{BASE}/treatment-plans/{plan_id}/items/bundle",
        headers=auth_headers,
        json={"bundle_id": str(uuid4())},
    )
    assert response.status_code == 400, response.text

    listing = await client.get(f"{BASE}/treatment-plans/{plan_id}", headers=auth_headers)
    assert listing.json()["data"]["items"] == []


@pytest.mark.asyncio
async def test_add_bundle_blocked_on_locked_plan_with_zero_items_created(
    client: AsyncClient, auth_headers: dict, setup: dict, db_session: AsyncSession
) -> None:
    """A plan is locked while its budget is sent/accepted (`_ensure_unlocked`).
    Adding a bundle to a locked plan is rejected entirely -- not "whichever
    members happened to process before the lock was noticed"."""
    cleaning = await _seed_global_catalog_item(
        db_session, setup["clinic_id"], "TPB-LOCK", "Limpieza", "60.00"
    )
    bundle_id = await _create_bundle(
        db_session, setup["clinic_id"], [(cleaning, 2)], bundle_price=120.00
    )
    plan_id = await _create_plan(client, auth_headers, setup, "Bundle locked")

    # The plan needs at least one treatment before it can be confirmed —
    # add an ordinary item (not the bundle under test) so activation
    # itself succeeds and the plan becomes genuinely locked.
    seed_treatment = await _tp._create_treatment(client, auth_headers, setup)
    seed_add = await client.post(
        f"{BASE}/treatment-plans/{plan_id}/items",
        headers=auth_headers,
        json={"treatment_id": seed_treatment},
    )
    assert seed_add.status_code == 201, seed_add.text
    await _activate_plan(client, auth_headers, db_session, plan_id)

    response = await client.post(
        f"{BASE}/treatment-plans/{plan_id}/items/bundle",
        headers=auth_headers,
        json={"bundle_id": bundle_id},
    )
    assert response.status_code == 409, response.text

    # Only the seed item exists — none of the bundle's members were added.
    listing = await client.get(f"{BASE}/treatment-plans/{plan_id}", headers=auth_headers)
    assert len(listing.json()["data"]["items"]) == 1


@pytest.mark.asyncio
async def test_bundle_member_partial_completion_and_fin13_reversal_behaves_like_an_ordinary_item(
    client: AsyncClient, auth_headers: dict, setup: dict, db_session: AsyncSession
) -> None:
    """A bundle member is an ordinary PlannedTreatmentItem to the existing
    completion/reversal machinery -- zero bundle-specific code needed for
    either. Complete one of two members, reverse its underlying Treatment
    via the existing FIN-13 odontogram path, and confirm only that
    member's item flips to 'reversed' while its sibling is untouched."""
    cleaning = await _seed_global_catalog_item(
        db_session, setup["clinic_id"], "TPB-REV1", "Limpieza", "60.00"
    )
    whitening = await _seed_global_catalog_item(
        db_session, setup["clinic_id"], "TPB-REV2", "Blanqueamiento", "150.00"
    )
    bundle_id = await _create_bundle(
        db_session, setup["clinic_id"], [(cleaning, 1), (whitening, 1)], bundle_price=180.00
    )
    plan_id = await _create_plan(client, auth_headers, setup, "Bundle reversal")

    added = await client.post(
        f"{BASE}/treatment-plans/{plan_id}/items/bundle",
        headers=auth_headers,
        json={"bundle_id": bundle_id},
    )
    assert added.status_code == 201, added.text
    items = added.json()["data"]

    from app.modules.odontogram.models import Treatment

    cleaning_item = None
    for i in items:
        treatment = await db_session.get(Treatment, i["treatment_id"])
        if treatment.catalog_item_id == UUID(cleaning):
            cleaning_item = i
            break
    assert cleaning_item is not None
    whitening_item = next(i for i in items if i["id"] != cleaning_item["id"])

    await _activate_plan(client, auth_headers, db_session, plan_id)

    complete = await client.patch(
        f"{BASE}/treatment-plans/{plan_id}/items/{cleaning_item['id']}/complete",
        headers=auth_headers,
        json={"completed_without_appointment": True},
    )
    assert complete.status_code == 200, complete.text
    await _sync(db_session)

    reversed_resp = await client.post(
        f"/api/v1/odontogram/treatments/{cleaning_item['treatment_id']}/reverse",
        headers=auth_headers,
        json={"reason": "Test reversal"},
    )
    assert reversed_resp.status_code == 200, reversed_resp.text
    await _sync(db_session)

    from app.modules.treatment_plan.models import PlannedTreatmentItem

    reversed_item = await db_session.get(PlannedTreatmentItem, cleaning_item["id"])
    untouched_item = await db_session.get(PlannedTreatmentItem, whitening_item["id"])
    assert reversed_item.status == "reversed"
    assert untouched_item.status == "pending"
    # Both still carry their shared bundle tag -- reversal never touches it.
    assert reversed_item.bundle_instance_id == untouched_item.bundle_instance_id
