"""GitHub #51 (DF-50 · B11): catalog CSV/XLSX export — the export half of
the catalog-only round trip (export, edit, reimport via
test_catalog_csv_import.py).
"""

from __future__ import annotations

import csv
import io

import openpyxl
import pytest
from httpx import AsyncClient

from tests import test_catalog as _test_catalog
from tests import test_catalog_bundles as _test_catalog_bundles

_create_catalog_category = _test_catalog._create_catalog_category
catalog_clinic_setup = _test_catalog.catalog_clinic_setup
_create_item = _test_catalog_bundles._create_item
_staff_headers = _test_catalog_bundles._staff_headers

BASE = "/api/v1/catalog"


@pytest.mark.asyncio
async def test_export_csv_escapes_formula_leading_cells(
    client: AsyncClient, auth_headers: dict, catalog_clinic_setup: dict
) -> None:
    category_id = await _create_catalog_category(client, auth_headers, "export_formula")
    created = await client.post(
        f"{BASE}/items",
        json={
            "category_id": category_id,
            "internal_code": "EXP-FORMULA",
            "names": {"en": "=HYPERLINK(\"https://evil\")"},
            "default_price": 10.00,
        },
        headers=auth_headers,
    )
    assert created.status_code == 201, created.text

    response = await client.get(f"{BASE}/items/export.csv", headers=auth_headers)
    assert response.status_code == 200, response.text

    text = response.content.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    rows = list(reader)
    row = next(r for r in rows if r["internal_code"] == "EXP-FORMULA")
    assert row["name_en"].startswith("'=")


@pytest.mark.asyncio
async def test_export_respects_catalog_read_not_write(
    client: AsyncClient,
    auth_headers: dict,
    catalog_clinic_setup: dict,
    db_session,
) -> None:
    receptionist_headers = await _staff_headers(
        db_session, catalog_clinic_setup["clinic_id"], role="receptionist"
    )
    response = await client.get(f"{BASE}/items/export.csv", headers=receptionist_headers)
    assert response.status_code == 200, response.text


@pytest.mark.asyncio
async def test_export_xlsx_round_trips_cleanly(
    client: AsyncClient, auth_headers: dict, catalog_clinic_setup: dict
) -> None:
    category_id = await _create_catalog_category(client, auth_headers, "export_xlsx")
    await _create_item(client, auth_headers, category_id, 42.50, code="EXP-XLSX")

    response = await client.get(f"{BASE}/items/export.xlsx", headers=auth_headers)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/vnd.openxmlformats")

    workbook = openpyxl.load_workbook(io.BytesIO(response.content))
    sheet = workbook.active
    rows = list(sheet.iter_rows(values_only=True))
    headers = rows[0]
    assert "internal_code" in headers
    assert "name_en" in headers
    code_idx = headers.index("internal_code")
    assert any(r[code_idx] == "EXP-XLSX" for r in rows[1:])
