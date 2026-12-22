"""GitHub #51 (DF-50 · B11): catalog CSV/XLSX import — the reimport half
of the catalog-only round trip (export via test_catalog_csv_export.py,
edit, reimport here).
"""

from __future__ import annotations

import io
import zipfile
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.modules.catalog.csv_import import (
    MAX_XLSX_ENTRY_UNCOMPRESSED_BYTES,
    CsvImportError,
    _decode_xlsx,
)
from tests import test_catalog as _test_catalog

_create_catalog_category = _test_catalog._create_catalog_category
catalog_clinic_setup = _test_catalog.catalog_clinic_setup

BASE = "/api/v1/catalog"


def _csv_bytes(header: list[str], rows: list[list[str]]) -> bytes:
    lines = [",".join(header)]
    lines.extend(",".join(str(c) for c in row) for row in rows)
    return ("\n".join(lines) + "\n").encode("utf-8")


async def _upload(
    client: AsyncClient,
    auth_headers: dict,
    content: bytes,
    *,
    dry_run: bool,
    filename: str = "items.csv",
):
    return await client.post(
        f"{BASE}/items/import.csv",
        params={"dry_run": str(dry_run).lower()},
        files={"file": (filename, content, "text/csv")},
        headers=auth_headers,
    )


@pytest.mark.asyncio
async def test_import_dry_run_true_by_default_commits_nothing(
    client: AsyncClient, auth_headers: dict, catalog_clinic_setup: dict
) -> None:
    category_id = await _create_catalog_category(client, auth_headers, "import_dryrun")
    content = _csv_bytes(
        ["id", "internal_code", "category_key", "name_en", "default_price"],
        [["", "IMP-01", "import_dryrun", "Cleaning", "60.00"]],
    )
    response = await client.post(
        f"{BASE}/items/import.csv",
        files={"file": ("items.csv", content, "text/csv")},
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["total"] == 1
    assert data["to_create"] == 1
    assert data["created"] == 0
    assert data["errors"] == []

    listing = await client.get(
        f"{BASE}/items", params={"category_id": category_id}, headers=auth_headers
    )
    assert listing.json()["data"] == []


@pytest.mark.asyncio
async def test_reimporting_the_same_file_twice_updates_instead_of_duplicating(
    client: AsyncClient, auth_headers: dict, catalog_clinic_setup: dict
) -> None:
    category_id = await _create_catalog_category(client, auth_headers, "import_idempotent")
    content = _csv_bytes(
        ["id", "internal_code", "category_key", "name_en", "default_price"],
        [["", "IMP-IDEM", "import_idempotent", "Cleaning", "60.00"]],
    )

    first = await _upload(client, auth_headers, content, dry_run=False)
    assert first.status_code == 200, first.text
    assert first.json()["data"]["created"] == 1
    assert first.json()["data"]["updated"] == 0

    second = await _upload(client, auth_headers, content, dry_run=False)
    assert second.status_code == 200, second.text
    assert second.json()["data"]["created"] == 0
    assert second.json()["data"]["updated"] == 1

    listing = await client.get(
        f"{BASE}/items", params={"category_id": category_id}, headers=auth_headers
    )
    matching = [i for i in listing.json()["data"] if i["internal_code"] == "IMP-IDEM"]
    assert len(matching) == 1


@pytest.mark.asyncio
async def test_import_detects_duplicate_id_within_file(
    client: AsyncClient, auth_headers: dict, catalog_clinic_setup: dict
) -> None:
    category_id = await _create_catalog_category(client, auth_headers, "import_dup_id")
    created = await client.post(
        f"{BASE}/items",
        json={
            "category_id": category_id,
            "internal_code": "IMP-DUPID",
            "names": {"en": "Original"},
            "default_price": 50.00,
        },
        headers=auth_headers,
    )
    item_id = created.json()["data"]["id"]

    content = _csv_bytes(
        ["id", "default_price"],
        [[item_id, "55.00"], [item_id, "60.00"]],
    )
    response = await _upload(client, auth_headers, content, dry_run=True)
    assert response.status_code == 200, response.text
    errors = response.json()["data"]["errors"]
    assert len(errors) == 1
    assert "duplicate id" in errors[0]["message"]


@pytest.mark.asyncio
async def test_import_detects_duplicate_code_system_internal_code_within_file(
    client: AsyncClient, auth_headers: dict, catalog_clinic_setup: dict
) -> None:
    await _create_catalog_category(client, auth_headers, "import_dup_code")
    content = _csv_bytes(
        ["id", "internal_code", "category_key", "name_en", "default_price"],
        [
            ["", "IMP-DUPCODE", "import_dup_code", "First", "10.00"],
            ["", "IMP-DUPCODE", "import_dup_code", "Second", "20.00"],
        ],
    )
    response = await _upload(client, auth_headers, content, dry_run=True)
    assert response.status_code == 200, response.text
    errors = response.json()["data"]["errors"]
    assert len(errors) == 1
    assert "duplicate" in errors[0]["message"]


@pytest.mark.asyncio
async def test_import_update_path_rejects_id_belonging_to_another_clinic(
    client: AsyncClient, auth_headers: dict, catalog_clinic_setup: dict, db_session
) -> None:
    from app.core.auth.models import Clinic
    from app.modules.catalog.models import TreatmentCatalogItem, TreatmentCategory

    other = Clinic(id=uuid4(), name="Other Import Clinic", tax_id="B55555555")
    db_session.add(other)
    await db_session.flush()
    other_category = TreatmentCategory(clinic_id=other.id, key="other", names={"en": "Other"})
    db_session.add(other_category)
    await db_session.flush()
    other_item = TreatmentCatalogItem(
        clinic_id=other.id,
        category_id=other_category.id,
        internal_code="OTHER-IMP",
        names={"en": "Other"},
        default_price=100.00,
    )
    db_session.add(other_item)
    await db_session.commit()

    content = _csv_bytes(["id", "default_price"], [[str(other_item.id), "999.00"]])
    response = await _upload(client, auth_headers, content, dry_run=True)
    assert response.status_code == 200, response.text
    errors = response.json()["data"]["errors"]
    assert len(errors) == 1
    assert "not found" in errors[0]["message"]


@pytest.mark.asyncio
async def test_import_duplicate_column_header_rejected(
    client: AsyncClient, auth_headers: dict, catalog_clinic_setup: dict
) -> None:
    content = b"internal_code,internal_code,default_price\nIMP-01,IMP-02,10.00\n"
    response = await _upload(client, auth_headers, content, dry_run=True)
    assert response.status_code == 422, response.text
    assert "duplicate column header" in response.json()["message"]


@pytest.mark.asyncio
async def test_a_mid_batch_failure_rolls_back_both_items_and_the_log_row(
    client: AsyncClient,
    auth_headers: dict,
    catalog_clinic_setup: dict,
    db_session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Transactional consistency (same precedent as patients' identical
    test): the created items and the CatalogImportLog row for one
    request must commit together or not at all."""
    from app.modules.catalog import service as catalog_service

    calls = {"n": 0}
    original = catalog_service.CatalogService.create_item

    async def _fail_on_second_row(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("simulated mid-batch failure")
        return await original(*args, **kwargs)

    monkeypatch.setattr(catalog_service.CatalogService, "create_item", _fail_on_second_row)

    await _create_catalog_category(client, auth_headers, "import_rollback")
    content = _csv_bytes(
        ["id", "internal_code", "category_key", "name_en", "default_price"],
        [
            ["", "IMP-ROLL1", "import_rollback", "First", "10.00"],
            ["", "IMP-ROLL2", "import_rollback", "Second", "20.00"],
        ],
    )

    with pytest.raises(RuntimeError, match="simulated mid-batch failure"):
        await _upload(client, auth_headers, content, dry_run=False)

    await db_session.rollback()
    from app.modules.catalog.models import CatalogImportLog, TreatmentCatalogItem

    items = (
        (
            await db_session.execute(
                select(TreatmentCatalogItem).where(
                    TreatmentCatalogItem.internal_code.in_(["IMP-ROLL1", "IMP-ROLL2"])
                )
            )
        )
        .scalars()
        .all()
    )
    assert list(items) == []
    logs = (
        (
            await db_session.execute(
                select(CatalogImportLog).where(
                    CatalogImportLog.clinic_id == catalog_clinic_setup["clinic_id"]
                )
            )
        )
        .scalars()
        .all()
    )
    assert list(logs) == []


@pytest.mark.asyncio
async def test_import_history_endpoint_lists_prior_commits_only_not_dry_runs(
    client: AsyncClient, auth_headers: dict, catalog_clinic_setup: dict
) -> None:
    await _create_catalog_category(client, auth_headers, "import_history")
    content = _csv_bytes(
        ["id", "internal_code", "category_key", "name_en", "default_price"],
        [["", "IMP-HIST", "import_history", "Cleaning", "30.00"]],
    )

    dry_run_resp = await _upload(client, auth_headers, content, dry_run=True)
    assert dry_run_resp.status_code == 200, dry_run_resp.text

    commit_resp = await _upload(client, auth_headers, content, dry_run=False)
    assert commit_resp.status_code == 200, commit_resp.text

    history = await client.get(f"{BASE}/items/import.csv/history", headers=auth_headers)
    assert history.status_code == 200, history.text
    rows = history.json()["data"]
    assert len(rows) == 1
    assert rows[0]["created_count"] == 1
    assert rows[0]["source"] == "csv"


def test_import_xlsx_zip_bomb_rejected_before_openpyxl_decompresses() -> None:
    """Pure unit test, no DB/HTTP needed — mirrors
    patients.csv_import's own equivalent test shape."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("huge.xml", b"0" * (MAX_XLSX_ENTRY_UNCOMPRESSED_BYTES + 1))
    bomb = buf.getvalue()

    with pytest.raises(CsvImportError, match="larger than allowed"):
        _decode_xlsx(bomb)
