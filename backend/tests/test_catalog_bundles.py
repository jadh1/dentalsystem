"""GitHub #50 (DF-49 · B10): treatment bundles tie together N existing
catalog items with a quantity each, plus a flat ``bundle_price``. No
discount field is stored — the price is validated at create/update time
against the live sum of its members' current prices, and can never exceed
it.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership, User
from app.core.auth.service import create_access_token, hash_password
from tests import test_catalog as _test_catalog

# Plain attribute reads, not `from ... import name` — see
# test_catalog_code_system.py's own comment for why (ruff F811 on fixture
# names used as test parameters).
_create_catalog_category = _test_catalog._create_catalog_category
catalog_clinic_setup = _test_catalog.catalog_clinic_setup

BASE = "/api/v1/catalog"


async def _create_item(
    client: AsyncClient, auth_headers: dict, category_id: str, price: float, code: str | None = None
) -> str:
    response = await client.post(
        f"{BASE}/items",
        json={
            "category_id": category_id,
            "internal_code": code or f"ITEM-{uuid4().hex[:8]}",
            "names": {"es": "Tratamiento", "en": "Treatment"},
            "default_price": price,
        },
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]["id"]


async def _staff_headers(db_session: AsyncSession, clinic_id, *, role: str) -> dict[str, str]:
    """Mint a token for a brand-new user with a given role in ``clinic_id``."""
    user = User(
        email=f"{role}-{uuid4().hex[:8]}@example.com",
        password_hash=hash_password("SomePass1234"),
        first_name="Test",
        last_name=role.title(),
    )
    db_session.add(user)
    await db_session.flush()
    db_session.add(ClinicMembership(user_id=user.id, clinic_id=clinic_id, role=role))
    await db_session.commit()
    token = create_access_token(user.id, clinic_id=clinic_id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}


# ============================================================================
# Price validation (Phase 1)
# ============================================================================


@pytest.mark.asyncio
async def test_create_bundle_rejects_price_above_members_subtotal(
    client: AsyncClient, auth_headers: dict, catalog_clinic_setup: dict
) -> None:
    category_id = await _create_catalog_category(client, auth_headers, "bundle_price_over")
    item_a = await _create_item(client, auth_headers, category_id, 100.00)
    item_b = await _create_item(client, auth_headers, category_id, 50.00)

    response = await client.post(
        f"{BASE}/bundles",
        json={
            "names": {"en": "Over-priced bundle"},
            "bundle_price": 150.01,
            "members": [
                {"catalog_item_id": item_a, "quantity": 1},
                {"catalog_item_id": item_b, "quantity": 1},
            ],
        },
        headers=auth_headers,
    )
    assert response.status_code == 422, response.text


@pytest.mark.asyncio
async def test_create_bundle_accepts_price_equal_to_members_subtotal(
    client: AsyncClient, auth_headers: dict, catalog_clinic_setup: dict
) -> None:
    category_id = await _create_catalog_category(client, auth_headers, "bundle_price_equal")
    item_a = await _create_item(client, auth_headers, category_id, 100.00)
    item_b = await _create_item(client, auth_headers, category_id, 50.00)

    response = await client.post(
        f"{BASE}/bundles",
        json={
            "names": {"en": "Exact-priced bundle"},
            "bundle_price": 150.00,
            "members": [
                {"catalog_item_id": item_a, "quantity": 1},
                {"catalog_item_id": item_b, "quantity": 1},
            ],
        },
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert len(data["members"]) == 2
    assert float(data["bundle_price"]) == 150.00


@pytest.mark.asyncio
async def test_update_bundle_revalidates_against_live_member_prices(
    client: AsyncClient, auth_headers: dict, catalog_clinic_setup: dict
) -> None:
    """Raising bundle_price above a member's *current* price is rejected,
    even though the bundle validated fine when it was first created with
    that member's original (higher) price."""
    category_id = await _create_catalog_category(client, auth_headers, "bundle_revalidate")
    item_id = await _create_item(client, auth_headers, category_id, 100.00)

    created = await client.post(
        f"{BASE}/bundles",
        json={
            "names": {"en": "Single-item bundle"},
            "bundle_price": 90.00,
            "members": [{"catalog_item_id": item_id, "quantity": 1}],
        },
        headers=auth_headers,
    )
    assert created.status_code == 201, created.text
    bundle_id = created.json()["data"]["id"]

    # Member's own price drops below the bundle's already-accepted price.
    lowered = await client.put(
        f"{BASE}/items/{item_id}", json={"default_price": 80.00}, headers=auth_headers
    )
    assert lowered.status_code == 200, lowered.text

    # A no-op update (not touching bundle_price or members) still re-validates.
    response = await client.put(
        f"{BASE}/bundles/{bundle_id}", json={"names": {"en": "Renamed"}}, headers=auth_headers
    )
    assert response.status_code == 422, response.text


@pytest.mark.asyncio
async def test_delete_catalog_item_blocked_while_active_bundle_member(
    client: AsyncClient, auth_headers: dict, catalog_clinic_setup: dict
) -> None:
    category_id = await _create_catalog_category(client, auth_headers, "bundle_delete_guard")
    item_id = await _create_item(client, auth_headers, category_id, 100.00)

    created = await client.post(
        f"{BASE}/bundles",
        json={
            "names": {"en": "Guarded bundle"},
            "bundle_price": 100.00,
            "members": [{"catalog_item_id": item_id, "quantity": 1}],
        },
        headers=auth_headers,
    )
    assert created.status_code == 201, created.text

    response = await client.delete(f"{BASE}/items/{item_id}", headers=auth_headers)
    assert response.status_code == 409, response.text


@pytest.mark.asyncio
async def test_delete_catalog_item_allowed_after_member_removed_from_bundle(
    client: AsyncClient, auth_headers: dict, catalog_clinic_setup: dict
) -> None:
    category_id = await _create_catalog_category(client, auth_headers, "bundle_delete_allowed")
    item_a = await _create_item(client, auth_headers, category_id, 100.00)
    item_b = await _create_item(client, auth_headers, category_id, 50.00)

    created = await client.post(
        f"{BASE}/bundles",
        json={
            "names": {"en": "Shrinkable bundle"},
            "bundle_price": 50.00,
            "members": [
                {"catalog_item_id": item_a, "quantity": 1},
                {"catalog_item_id": item_b, "quantity": 1},
            ],
        },
        headers=auth_headers,
    )
    assert created.status_code == 201, created.text
    bundle_id = created.json()["data"]["id"]

    updated = await client.put(
        f"{BASE}/bundles/{bundle_id}",
        json={"members": [{"catalog_item_id": item_b, "quantity": 1}]},
        headers=auth_headers,
    )
    assert updated.status_code == 200, updated.text

    response = await client.delete(f"{BASE}/items/{item_a}", headers=auth_headers)
    assert response.status_code == 204, response.text


@pytest.mark.asyncio
async def test_bundle_create_rejects_cross_clinic_catalog_item(
    client: AsyncClient,
    auth_headers: dict,
    catalog_clinic_setup: dict,
    db_session: AsyncSession,
) -> None:
    other = Clinic(id=uuid4(), name="Other Clinic", tax_id="B11111111")
    db_session.add(other)
    await db_session.flush()
    from app.modules.catalog.models import TreatmentCatalogItem, TreatmentCategory

    other_category = TreatmentCategory(clinic_id=other.id, key="other", names={"en": "Other"})
    db_session.add(other_category)
    await db_session.flush()
    other_item = TreatmentCatalogItem(
        clinic_id=other.id,
        category_id=other_category.id,
        internal_code="OTHER-01",
        names={"en": "Other treatment"},
        default_price=100.00,
    )
    db_session.add(other_item)
    await db_session.commit()

    response = await client.post(
        f"{BASE}/bundles",
        json={
            "names": {"en": "Cross-clinic bundle"},
            "bundle_price": 50.00,
            "members": [{"catalog_item_id": str(other_item.id), "quantity": 1}],
        },
        headers=auth_headers,
    )
    assert response.status_code == 400, response.text


@pytest.mark.asyncio
async def test_bundle_member_quantity_must_be_at_least_one(
    client: AsyncClient, auth_headers: dict, catalog_clinic_setup: dict
) -> None:
    category_id = await _create_catalog_category(client, auth_headers, "bundle_qty_floor")
    item_id = await _create_item(client, auth_headers, category_id, 100.00)

    response = await client.post(
        f"{BASE}/bundles",
        json={
            "names": {"en": "Zero-qty bundle"},
            "bundle_price": 50.00,
            "members": [{"catalog_item_id": item_id, "quantity": 0}],
        },
        headers=auth_headers,
    )
    assert response.status_code == 422, response.text


# ============================================================================
# Endpoints: permissions + tenant isolation (Phase 2)
# ============================================================================


@pytest.mark.asyncio
async def test_bundle_endpoints_require_catalog_write_not_read(
    client: AsyncClient,
    auth_headers: dict,
    catalog_clinic_setup: dict,
    db_session: AsyncSession,
) -> None:
    category_id = await _create_catalog_category(client, auth_headers, "bundle_perm")
    item_id = await _create_item(client, auth_headers, category_id, 100.00)

    receptionist_headers = await _staff_headers(
        db_session, catalog_clinic_setup["clinic_id"], role="receptionist"
    )

    denied = await client.post(
        f"{BASE}/bundles",
        json={
            "names": {"en": "Denied bundle"},
            "bundle_price": 50.00,
            "members": [{"catalog_item_id": item_id, "quantity": 1}],
        },
        headers=receptionist_headers,
    )
    assert denied.status_code == 403, denied.text

    allowed = await client.get(f"{BASE}/bundles", headers=receptionist_headers)
    assert allowed.status_code == 200, allowed.text


@pytest.mark.asyncio
async def test_bundle_list_scoped_to_clinic(
    client: AsyncClient,
    auth_headers: dict,
    catalog_clinic_setup: dict,
    db_session: AsyncSession,
) -> None:
    from app.modules.catalog.models import (
        TreatmentBundle,
        TreatmentBundleMember,
        TreatmentCatalogItem,
        TreatmentCategory,
    )

    other = Clinic(id=uuid4(), name="Other Clinic 2", tax_id="B22222222")
    db_session.add(other)
    await db_session.flush()
    other_category = TreatmentCategory(clinic_id=other.id, key="other2", names={"en": "Other"})
    db_session.add(other_category)
    await db_session.flush()
    other_item = TreatmentCatalogItem(
        clinic_id=other.id,
        category_id=other_category.id,
        internal_code="OTHER-02",
        names={"en": "Other treatment"},
        default_price=100.00,
    )
    db_session.add(other_item)
    await db_session.flush()
    other_bundle = TreatmentBundle(
        clinic_id=other.id, names={"en": "Foreign bundle"}, bundle_price=100.00
    )
    db_session.add(other_bundle)
    await db_session.flush()
    db_session.add(
        TreatmentBundleMember(bundle_id=other_bundle.id, catalog_item_id=other_item.id, quantity=1)
    )
    await db_session.commit()

    response = await client.get(f"{BASE}/bundles", headers=auth_headers)
    assert response.status_code == 200, response.text
    ids = {b["id"] for b in response.json()["data"]}
    assert str(other_bundle.id) not in ids


@pytest.mark.asyncio
async def test_get_bundle_404_cross_clinic(
    client: AsyncClient,
    auth_headers: dict,
    catalog_clinic_setup: dict,
    db_session: AsyncSession,
) -> None:
    from app.modules.catalog.models import TreatmentBundle

    other = Clinic(id=uuid4(), name="Other Clinic 3", tax_id="B33333333")
    db_session.add(other)
    await db_session.flush()
    other_bundle = TreatmentBundle(
        clinic_id=other.id, names={"en": "Foreign bundle 2"}, bundle_price=10.00
    )
    db_session.add(other_bundle)
    await db_session.commit()

    response = await client.get(f"{BASE}/bundles/{other_bundle.id}", headers=auth_headers)
    assert response.status_code == 404, response.text
