"""GitHub #50 (DF-49 · B10): a treatment bundle added to a budget becomes
one ordinary ``BudgetItem`` per member, tagged with a shared
``bundle_instance_id``, with the bundle's implied discount distributed
across them via ``BudgetService._distribute_bundle_discount``.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from tests import test_budget as _test_budget

budget_clinic_setup = _test_budget.budget_clinic_setup

BASE = "/api/v1/budget"
CATALOG_BASE = "/api/v1/catalog"


async def _create_category(client: AsyncClient, auth_headers: dict, key: str) -> str:
    response = await client.post(
        f"{CATALOG_BASE}/categories",
        json={"key": key, "names": {"es": key, "en": key}},
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]["id"]


async def _create_item(
    client: AsyncClient, auth_headers: dict, category_id: str, price: float
) -> str:
    response = await client.post(
        f"{CATALOG_BASE}/items",
        json={
            "category_id": category_id,
            "internal_code": f"ITEM-{uuid4().hex[:8]}",
            "names": {"en": "Treatment"},
            "default_price": price,
        },
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]["id"]


async def _create_bundle(
    client: AsyncClient, auth_headers: dict, members: list[tuple[str, int]], bundle_price: float
) -> str:
    response = await client.post(
        f"{CATALOG_BASE}/bundles",
        json={
            "names": {"en": "Test bundle"},
            "bundle_price": bundle_price,
            "members": [
                {"catalog_item_id": item_id, "quantity": qty} for item_id, qty in members
            ],
        },
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]["id"]


async def _create_draft_budget(client: AsyncClient, auth_headers: dict, patient_id: str) -> str:
    response = await client.post(
        f"{BASE}/budgets",
        json={"patient_id": patient_id, "valid_from": "2026-01-01"},
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]["id"]


@pytest.mark.asyncio
async def test_add_bundle_creates_one_line_per_member_tagged_with_shared_instance_id(
    client: AsyncClient, auth_headers: dict, budget_clinic_setup: dict
) -> None:
    category_id = await _create_category(client, auth_headers, "bundle_add_basic")
    item_a = await _create_item(client, auth_headers, category_id, 100.00)
    item_b = await _create_item(client, auth_headers, category_id, 50.00)
    bundle_id = await _create_bundle(
        client, auth_headers, [(item_a, 1), (item_b, 1)], bundle_price=135.00
    )
    budget_id = await _create_draft_budget(
        client, auth_headers, budget_clinic_setup["patient_id"]
    )

    response = await client.post(
        f"{BASE}/budgets/{budget_id}/bundle-items",
        json={"bundle_id": bundle_id},
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    items = response.json()["data"]
    assert len(items) == 2

    instance_ids = {i["bundle_instance_id"] for i in items}
    assert len(instance_ids) == 1
    assert None not in instance_ids
    for item in items:
        assert item["bundle_id"] == bundle_id
        assert item["bundle_name_snapshot"] == {"en": "Test bundle"}

    # Implied discount = 150.00 - 135.00 = 15.00, split 10.00/5.00 by base.
    by_price = {float(i["unit_price"]): i for i in items}
    assert float(by_price[100.00]["discount_value"]) == 10.00
    assert float(by_price[50.00]["discount_value"]) == 5.00

    total_line_total = sum(float(i["line_total"]) for i in items)
    assert total_line_total == 135.00


@pytest.mark.asyncio
async def test_add_bundle_rejects_non_draft_budget(
    client: AsyncClient, auth_headers: dict, budget_clinic_setup: dict, db_session: AsyncSession
) -> None:
    category_id = await _create_category(client, auth_headers, "bundle_add_nondraft")
    item_id = await _create_item(client, auth_headers, category_id, 100.00)
    bundle_id = await _create_bundle(client, auth_headers, [(item_id, 1)], bundle_price=100.00)
    budget_id = await _create_draft_budget(
        client, auth_headers, budget_clinic_setup["patient_id"]
    )

    from app.modules.budget.models import Budget

    budget = await db_session.get(Budget, budget_id)
    budget.status = "sent"
    await db_session.commit()

    response = await client.post(
        f"{BASE}/budgets/{budget_id}/bundle-items",
        json={"bundle_id": bundle_id},
        headers=auth_headers,
    )
    assert response.status_code == 400, response.text


@pytest.mark.asyncio
async def test_add_bundle_blocked_on_plan_linked_budget(
    client: AsyncClient, auth_headers: dict, budget_clinic_setup: dict, db_session: AsyncSession
) -> None:
    category_id = await _create_category(client, auth_headers, "bundle_add_planlinked")
    item_id = await _create_item(client, auth_headers, category_id, 100.00)
    bundle_id = await _create_bundle(client, auth_headers, [(item_id, 1)], bundle_price=100.00)
    budget_id = await _create_draft_budget(
        client, auth_headers, budget_clinic_setup["patient_id"]
    )

    from app.modules.treatment_plan.models import TreatmentPlan

    plan = TreatmentPlan(
        clinic_id=budget_clinic_setup["clinic_id"],
        patient_id=budget_clinic_setup["patient_id"],
        plan_number=f"PLAN-TEST-{uuid4().hex[:6]}",
        title="Linked plan",
        status="pending",
        budget_id=budget_id,
        created_by=budget_clinic_setup["user_id"],
    )
    db_session.add(plan)
    await db_session.commit()

    response = await client.post(
        f"{BASE}/budgets/{budget_id}/bundle-items",
        json={"bundle_id": bundle_id},
        headers=auth_headers,
    )
    assert response.status_code == 409, response.text


@pytest.mark.asyncio
async def test_add_bundle_cross_clinic_bundle_id_rejected(
    client: AsyncClient,
    auth_headers: dict,
    budget_clinic_setup: dict,
    db_session: AsyncSession,
) -> None:
    other = Clinic(id=uuid4(), name="Other Budget Clinic", tax_id="B44444444")
    db_session.add(other)
    await db_session.flush()
    from app.modules.catalog.models import TreatmentBundle

    other_bundle = TreatmentBundle(clinic_id=other.id, names={"en": "Foreign"}, bundle_price=10.00)
    db_session.add(other_bundle)
    await db_session.commit()

    budget_id = await _create_draft_budget(
        client, auth_headers, budget_clinic_setup["patient_id"]
    )

    response = await client.post(
        f"{BASE}/budgets/{budget_id}/bundle-items",
        json={"bundle_id": str(other_bundle.id)},
        headers=auth_headers,
    )
    assert response.status_code == 400, response.text


@pytest.mark.asyncio
async def test_duplicate_budget_copies_bundle_tags_verbatim(
    client: AsyncClient, auth_headers: dict, budget_clinic_setup: dict
) -> None:
    category_id = await _create_category(client, auth_headers, "bundle_duplicate")
    item_id = await _create_item(client, auth_headers, category_id, 100.00)
    bundle_id = await _create_bundle(client, auth_headers, [(item_id, 1)], bundle_price=90.00)
    budget_id = await _create_draft_budget(
        client, auth_headers, budget_clinic_setup["patient_id"]
    )

    added = await client.post(
        f"{BASE}/budgets/{budget_id}/bundle-items",
        json={"bundle_id": bundle_id},
        headers=auth_headers,
    )
    assert added.status_code == 201, added.text
    original_instance_id = added.json()["data"][0]["bundle_instance_id"]

    duplicated = await client.post(f"{BASE}/budgets/{budget_id}/duplicate", headers=auth_headers)
    assert duplicated.status_code == 201, duplicated.text
    new_budget = await client.get(
        f"{BASE}/budgets/{duplicated.json()['data']['id']}", headers=auth_headers
    )
    assert new_budget.status_code == 200, new_budget.text
    new_items = new_budget.json()["data"]["items"]
    assert len(new_items) == 1
    assert new_items[0]["bundle_instance_id"] == original_instance_id
    assert new_items[0]["bundle_id"] == bundle_id
    assert new_items[0]["bundle_name_snapshot"] == {"en": "Test bundle"}
