"""Catalog CSV/XLSX export (GitHub #51, DF-50 · B11) — the export half of
the catalog-only round trip: export, edit in a spreadsheet, reimport via
``csv_import.py``.

Column set is deliberately narrow — the fields a clinic actually edits in
bulk (price, cost, names, VAT, active flag) plus the identity fields the
reimport side needs to resolve a row back to an existing item
(``id``, ``code_system``/``internal_code``). ``vat_type_id`` is the raw
UUID, not a human key — ``VatType`` has no key/slug column anywhere in
this codebase. Locale columns are restricted to this product's three
maintained locales (en/ar/fr) per the root CLAUDE.md's Code style
section.
"""

from __future__ import annotations

import csv
import io

from app.core.csv_safety import csv_row

from .models import TreatmentCatalogItem

EXPORT_COLUMNS = [
    "id",
    "internal_code",
    "code_system",
    "code_system_version",
    "category_key",
    "name_en",
    "name_ar",
    "name_fr",
    "default_price",
    "cost_price",
    "vat_type_id",
    "is_active",
]


def _item_to_row(item: TreatmentCatalogItem) -> list:
    names = item.names or {}
    return [
        str(item.id),
        item.internal_code,
        item.code_system,
        item.code_system_version or "",
        item.category.key if item.category else "",
        names.get("en", ""),
        names.get("ar", ""),
        names.get("fr", ""),
        str(item.default_price) if item.default_price is not None else "",
        str(item.cost_price) if item.cost_price is not None else "",
        str(item.vat_type_id) if item.vat_type_id else "",
        "true" if item.is_active else "false",
    ]


def build_items_csv(items: list[TreatmentCatalogItem]) -> bytes:
    """CSV bytes (UTF-8 with BOM, so Excel renders accented names
    correctly — the established convention, see
    ``accounting_export.service.to_csv``)."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(EXPORT_COLUMNS)
    for item in items:
        # Names/category keys are free text (#611) — prices/flags are
        # already plain str/bool, csv_row leaves non-str cells untouched.
        writer.writerow(csv_row(_item_to_row(item)))
    return b"\xef\xbb\xbf" + buf.getvalue().encode("utf-8")


def build_items_xlsx(items: list[TreatmentCatalogItem]) -> bytes:
    """XLSX bytes — the first ``openpyxl`` *write* path in this
    codebase (every other `.xlsx` use is read-only import)."""
    import openpyxl

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Catalog"
    sheet.append(EXPORT_COLUMNS)
    for item in items:
        sheet.append(csv_row(_item_to_row(item)))

    buf = io.BytesIO()
    workbook.save(buf)
    return buf.getvalue()
