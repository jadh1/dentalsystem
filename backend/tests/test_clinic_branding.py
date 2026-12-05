"""Phase 7 B18 "centralized branding config" — clinics.brand_color."""

import pytest


@pytest.mark.asyncio
async def test_set_and_read_brand_color(client, auth_headers, test_clinic):
    resp = await client.put(
        "/api/v1/auth/clinics",
        json={"brand_color": "#2563EB"},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    # Normalized to lowercase.
    assert resp.json()["data"]["brand_color"] == "#2563eb"

    get_resp = await client.get(
        f"/api/v1/auth/clinics/{test_clinic.id}",
        headers=auth_headers,
    )
    assert get_resp.json()["data"]["brand_color"] == "#2563eb"


@pytest.mark.asyncio
async def test_brand_color_rejects_invalid_hex(client, auth_headers, test_clinic):
    resp = await client.put(
        "/api/v1/auth/clinics",
        json={"brand_color": "not-a-color"},
        headers=auth_headers,
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_brand_color_empty_string_clears_it(client, auth_headers, test_clinic):
    await client.put(
        "/api/v1/auth/clinics",
        json={"brand_color": "#112233"},
        headers=auth_headers,
    )
    resp = await client.put(
        "/api/v1/auth/clinics",
        json={"brand_color": ""},
        headers=auth_headers,
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["brand_color"] is None
