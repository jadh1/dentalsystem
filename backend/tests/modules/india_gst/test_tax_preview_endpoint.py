"""POST /india-gst/tax-preview — stateless Decimal-safe preview."""

from __future__ import annotations

from httpx import AsyncClient

from app.modules.india_gst.models import IndiaGstSettings


async def test_tax_preview_intra_state(
    client: AsyncClient, auth_headers, india_gst_settings: IndiaGstSettings
):
    r = await client.post(
        "/api/v1/india_gst/tax-preview",
        json={
            "items": [{"vat_rate": "18", "line_tax": "1800.00"}],
            "place_of_supply": "33",
        },
        headers=auth_headers,
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["is_intra"] is True
    assert data["cgst_total"] == "900.00"
    assert data["sgst_total"] == "900.00"


async def test_tax_preview_inter_state(
    client: AsyncClient, auth_headers, india_gst_settings: IndiaGstSettings
):
    r = await client.post(
        "/api/v1/india_gst/tax-preview",
        json={
            "items": [{"vat_rate": "18", "line_tax": "1800.00"}],
            "place_of_supply": "29",
        },
        headers=auth_headers,
    )
    data = r.json()["data"]
    assert data["is_intra"] is False
    assert data["igst_total"] == "1800.00"


async def test_tax_preview_rejects_a_rate_outside_0_100(
    client: AsyncClient, auth_headers, india_gst_settings: IndiaGstSettings
):
    """GitHub #383/#384 (Schemathesis): an unbounded vat_rate (e.g. a huge
    float like 3.602879701896395e+16) split cleanly through Decimal
    arithmetic and resurfaced in the response as scientific notation
    ("3.602879701896395E+16"), violating the response schema's plain-
    decimal-string pattern for cgst_rate/igst_rate. A GST rate is a
    percentage - reject it at the request boundary instead.
    """
    r = await client.post(
        "/api/v1/india_gst/tax-preview",
        json={
            "items": [{"vat_rate": 3.602879701896395e16, "line_tax": 0}],
        },
        headers=auth_headers,
    )
    assert r.status_code == 422, r.text
