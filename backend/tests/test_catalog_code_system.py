"""GitHub #49 (DF-48 · B9): the catalog's ``internal_code`` had no
explicit code-system/version identity, so two parallel nomenclatures
(e.g. CCAM and CDT) that happen to reuse the same literal code string
were indistinguishable. ``code_system``/``code_system_version`` make
that explicit; uniqueness is now scoped per (clinic, code_system, code)
instead of per (clinic, code) alone.
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient

from tests import test_catalog as _test_catalog

# Plain attribute reads, not `from ... import name` — ruff's F811 only
# tracks redefinition of an imported name, and every test function below
# uses these two names as its own parameters (the standard way to request
# a fixture), which a real `import` binding would otherwise misread as
# shadowing.
_create_catalog_category = _test_catalog._create_catalog_category
catalog_clinic_setup = _test_catalog.catalog_clinic_setup


@pytest.mark.asyncio
async def test_item_defaults_to_internal_code_system(
    client: AsyncClient, auth_headers: dict, catalog_clinic_setup: dict
):
    category_id = await _create_catalog_category(client, auth_headers, "cs_default")

    response = await client.post(
        "/api/v1/catalog/items",
        json={
            "category_id": category_id,
            "internal_code": "CROWN-01",
            "names": {"es": "Corona", "en": "Crown"},
        },
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["code_system"] == "internal"
    assert data["code_system_version"] is None


@pytest.mark.asyncio
async def test_same_code_in_different_systems_is_allowed_and_distinguishable(
    client: AsyncClient, auth_headers: dict, catalog_clinic_setup: dict
):
    """The real-case scenario: a CCAM code and a CDT code that happen to
    share the same literal string must both exist, distinctly."""
    category_id = await _create_catalog_category(client, auth_headers, "cs_parallel")

    ccam = await client.post(
        "/api/v1/catalog/items",
        json={
            "category_id": category_id,
            "internal_code": "HBMD001",
            "code_system": "CCAM",
            "code_system_version": "2026",
            "names": {"es": "Corona CCAM", "en": "Crown CCAM"},
        },
        headers=auth_headers,
    )
    assert ccam.status_code == 201, ccam.text

    cdt = await client.post(
        "/api/v1/catalog/items",
        json={
            "category_id": category_id,
            "internal_code": "HBMD001",
            "code_system": "CDT",
            "code_system_version": "2025",
            "names": {"es": "Corona CDT", "en": "Crown CDT"},
        },
        headers=auth_headers,
    )
    assert cdt.status_code == 201, cdt.text
    assert ccam.json()["data"]["id"] != cdt.json()["data"]["id"]
    assert ccam.json()["data"]["code_system"] == "CCAM"
    assert cdt.json()["data"]["code_system"] == "CDT"


@pytest.mark.asyncio
async def test_same_code_and_same_system_is_still_rejected(
    client: AsyncClient, auth_headers: dict, catalog_clinic_setup: dict
):
    category_id = await _create_catalog_category(client, auth_headers, "cs_collision")

    first = await client.post(
        "/api/v1/catalog/items",
        json={
            "category_id": category_id,
            "internal_code": "ENDO-01",
            "code_system": "CDT",
            "names": {"es": "Endodoncia", "en": "Root canal"},
        },
        headers=auth_headers,
    )
    assert first.status_code == 201, first.text

    second = await client.post(
        "/api/v1/catalog/items",
        json={
            "category_id": category_id,
            "internal_code": "ENDO-01",
            "code_system": "CDT",
            "names": {"es": "Otra", "en": "Other"},
        },
        headers=auth_headers,
    )
    assert second.status_code == 409


@pytest.mark.asyncio
async def test_update_item_can_change_code_system_and_version(
    client: AsyncClient, auth_headers: dict, catalog_clinic_setup: dict
):
    category_id = await _create_catalog_category(client, auth_headers, "cs_update")

    created = await client.post(
        "/api/v1/catalog/items",
        json={
            "category_id": category_id,
            "internal_code": "PERIO-01",
            "names": {"es": "Periodoncia", "en": "Periodontics"},
        },
        headers=auth_headers,
    )
    item_id = created.json()["data"]["id"]

    updated = await client.put(
        f"/api/v1/catalog/items/{item_id}",
        json={"code_system": "CCAM", "code_system_version": "2027"},
        headers=auth_headers,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["data"]["code_system"] == "CCAM"
    assert updated.json()["data"]["code_system_version"] == "2027"


@pytest.mark.asyncio
async def test_moving_an_item_into_a_colliding_system_code_pair_is_rejected(
    client: AsyncClient, auth_headers: dict, catalog_clinic_setup: dict
):
    """Changing code_system on an update must re-check uniqueness against
    the NEW (code_system, internal_code) pair, not just the old one."""
    category_id = await _create_catalog_category(client, auth_headers, "cs_update_collision")

    await client.post(
        "/api/v1/catalog/items",
        json={
            "category_id": category_id,
            "internal_code": "SAME-01",
            "code_system": "CCAM",
            "names": {"es": "A", "en": "A"},
        },
        headers=auth_headers,
    )
    second = await client.post(
        "/api/v1/catalog/items",
        json={
            "category_id": category_id,
            "internal_code": "SAME-01",
            "code_system": "CDT",
            "names": {"es": "B", "en": "B"},
        },
        headers=auth_headers,
    )
    second_id = second.json()["data"]["id"]

    moved = await client.put(
        f"/api/v1/catalog/items/{second_id}",
        json={"code_system": "CCAM"},
        headers=auth_headers,
    )
    assert moved.status_code == 409


@pytest.mark.asyncio
async def test_two_clinics_can_independently_use_the_same_system_and_code(
    client: AsyncClient, auth_headers: dict, catalog_clinic_setup: dict, db_session
):
    """Tenant isolation: the (code_system, internal_code) uniqueness is
    scoped per clinic, same as internal_code always was."""
    from uuid import uuid4

    from app.core.auth.models import Clinic, ClinicMembership

    category_id = await _create_catalog_category(client, auth_headers, "cs_tenant")

    first = await client.post(
        "/api/v1/catalog/items",
        json={
            "category_id": category_id,
            "internal_code": "SHARED-01",
            "code_system": "CCAM",
            "names": {"es": "A", "en": "A"},
        },
        headers=auth_headers,
    )
    assert first.status_code == 201

    me = await client.get("/api/v1/auth/me", headers=auth_headers)
    user_id = me.json()["data"]["user"]["id"]
    other_clinic = Clinic(id=uuid4(), name="Other Code-System Clinic", tax_id="B11223344")
    db_session.add(other_clinic)
    await db_session.flush()
    db_session.add(
        ClinicMembership(id=uuid4(), user_id=user_id, clinic_id=other_clinic.id, role="admin")
    )
    await db_session.commit()

    other_category = await client.post(
        "/api/v1/catalog/categories",
        json={"key": "cs_tenant_other", "names": {"es": "x", "en": "x"}},
        params={"clinic_id": str(other_clinic.id)},
        headers=auth_headers,
    )
    assert other_category.status_code == 201, other_category.text
    other_category_id = other_category.json()["data"]["id"]

    second = await client.post(
        "/api/v1/catalog/items",
        json={
            "category_id": other_category_id,
            "internal_code": "SHARED-01",
            "code_system": "CCAM",
            "names": {"es": "B", "en": "B"},
        },
        params={"clinic_id": str(other_clinic.id)},
        headers=auth_headers,
    )
    assert second.status_code == 201, second.text
