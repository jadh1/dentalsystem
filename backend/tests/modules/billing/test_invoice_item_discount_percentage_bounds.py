"""GitHub #166 (QA04-DISC-01): a percentage discount above 100% was
never rejected. InvoiceService.calculate_item_totals yielded a negative
line_discount/line_tax/line_total for price 100, discount_type
percentage, discount_value 125 instead of rejecting the write.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_create_item_rejects_percentage_discount_above_100(
    client: AsyncClient, auth_headers, test_patient
):
    base = "/api/v1/billing/invoices"
    invoice_id = (
        await client.post(base, json={"patient_id": str(test_patient.id)}, headers=auth_headers)
    ).json()["data"]["id"]

    resp = await client.post(
        f"{base}/{invoice_id}/items",
        json={
            "description": "Scaling",
            "unit_price": "100",
            "discount_type": "percentage",
            "discount_value": "125",
        },
        headers=auth_headers,
    )
    assert resp.status_code == 400, resp.text


@pytest.mark.asyncio
async def test_update_item_rejects_percentage_discount_above_100_on_merged_state(
    client: AsyncClient, auth_headers, test_patient
):
    """A partial PUT that only sends discount_value against an item
    whose discount_type is already "percentage" from a prior request -
    the schema alone cannot see that merged state, so the check must
    live where the final values are actually assembled
    (calculate_item_totals), not in InvoiceItemUpdate."""
    base = "/api/v1/billing/invoices"
    invoice_id = (
        await client.post(base, json={"patient_id": str(test_patient.id)}, headers=auth_headers)
    ).json()["data"]["id"]
    created = await client.post(
        f"{base}/{invoice_id}/items",
        json={
            "description": "Scaling",
            "unit_price": "100",
            "discount_type": "percentage",
            "discount_value": "10",
        },
        headers=auth_headers,
    )
    assert created.status_code == 201, created.text
    item_url = f"{base}/{invoice_id}/items/{created.json()['data']['id']}"

    resp = await client.put(item_url, json={"discount_value": "125"}, headers=auth_headers)
    assert resp.status_code == 400, resp.text


@pytest.mark.asyncio
async def test_absolute_discount_above_100_is_still_allowed_and_clamped(
    client: AsyncClient, auth_headers, test_patient
):
    """The 0-100 bound only applies to percentage discounts - an
    absolute discount of 150 on an expensive treatment is a real,
    valid amount; it must still clamp to the line subtotal, not be
    rejected."""
    base = "/api/v1/billing/invoices"
    invoice_id = (
        await client.post(base, json={"patient_id": str(test_patient.id)}, headers=auth_headers)
    ).json()["data"]["id"]

    resp = await client.post(
        f"{base}/{invoice_id}/items",
        json={
            "description": "Implant",
            "unit_price": "500",
            "discount_type": "absolute",
            "discount_value": "600",
        },
        headers=auth_headers,
    )
    assert resp.status_code == 201, resp.text
    assert Decimal(str(resp.json()["data"]["line_discount"])) == Decimal("500")
