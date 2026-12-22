"""Catalog CSV/XLSX import (GitHub #51, DF-50 · B11) — the reimport half
of the catalog-only round trip: export (``csv_export.py``), edit in a
spreadsheet, reimport.

Column contract (header row required; same columns ``csv_export``
writes, unknown columns ignored):

    id, internal_code, code_system, code_system_version, category_key,
    name_en, name_ar, name_fr, default_price, cost_price, vat_type_id,
    is_active

Row resolution: a blank ``id`` **creates** a new item (``internal_code``
and ``category_key`` required; validated via ``CatalogItemCreate`` so
the import can never admit a row the API would reject). A present
``id`` **updates** that item — but, deliberately, only its commercial
fields (``default_price``, ``cost_price``, names, ``vat_type_id``,
``is_active``): `category_key`/`internal_code`/`code_system`/
`code_system_version` are never applied on an update row, even if
present in the file. This keeps the reimport's blast radius to exactly
what the issue asked for ("a repeatable catalog-only bulk price-list
update") and sidesteps re-implementing the router's system-item
structural-field lock (``SYSTEM_ITEM_LOCKED_FIELDS``) a second time
here. ``names`` is merged into the item's *existing* dict (only the
three maintained-locale keys given are overwritten) — a plain
``CatalogItemUpdate.names=`` would otherwise wipe out any other locale
key already stored.

Idempotent retry: a create-shaped row (blank ``id``) whose
``(code_system, internal_code)`` already matches a live item resolves
to an update of that item (through the same commercial-fields-only
path) instead of hitting the DB's unique-constraint 409 — re-importing
the same file twice never duplicates an item.

Caps and the ``.xlsx`` zip-bomb defense are copied from
``patients.csv_import`` (independent per-module files is the
established convention here, confirmed for `patients`/`expenses` — not
a shared base class).
"""

from __future__ import annotations

import csv
import io
import zipfile
from collections.abc import Iterable, Iterator
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from .schemas import CatalogItemCreate, CatalogItemUpdate
from .service import CatalogService, CategoryService, VatTypeService

MAX_CSV_ROWS = 1000
MAX_CSV_BYTES = 1024 * 1024

# Spreadsheets compress; CSV's 1 MiB cap doesn't apply as-is.
MAX_XLSX_BYTES = 5 * 1024 * 1024
# Zip-bomb defense, checked before openpyxl ever decompresses a single
# entry — see patients.csv_import's own docstring for why row-count
# limits alone are not sufficient.
MAX_XLSX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
MAX_XLSX_ENTRY_UNCOMPRESSED_BYTES = 20 * 1024 * 1024
MAX_XLSX_COMPRESSION_RATIO = 100

EXPECTED_COLUMNS = (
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
)

_TRUTHY = {"true", "1", "yes", "y"}
_FALSY = {"false", "0", "no", "n", ""}


class CsvImportError(ValueError):
    """Whole-file rejection (encoding, header, caps) or a single row's
    rejection (caught per-row by the validation loop). Maps to 422."""


async def read_upload_limited(file, max_bytes: int = MAX_CSV_BYTES) -> bytes:  # noqa: ANN001 — Starlette UploadFile
    """Read at most cap+1 bytes so the size check precedes buffering."""
    content = await file.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise CsvImportError(f"File exceeds {max_bytes // 1024} KiB")
    return content


def _detect_reader(text: str) -> csv.DictReader:
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;")
    except csv.Error:
        return csv.DictReader(io.StringIO(text))
    return csv.DictReader(io.StringIO(text), dialect=dialect)


def _check_duplicate_headers(fieldnames: list[str]) -> None:
    """``csv.DictReader`` silently collapses repeated header names onto
    one key, keeping only the last column's value — a `code` column
    appearing twice would silently drop the first one with no signal at
    all. Reject outright instead."""
    seen: set[str] = set()
    for name in fieldnames:
        stripped = (name or "").strip()
        if not stripped:
            continue
        if stripped in seen:
            raise CsvImportError(f"duplicate column header '{stripped}'")
        seen.add(stripped)


def _parse_csv_rows(reader: csv.DictReader) -> Iterator[dict[str, str]]:
    for raw_row in reader:
        yield {k: (v or "") for k, v in raw_row.items()}


def _decode_csv(content: bytes) -> tuple[list[str], Iterator[dict[str, str]]]:
    if len(content) > MAX_CSV_BYTES:
        raise CsvImportError(f"CSV exceeds {MAX_CSV_BYTES // 1024} KiB")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CsvImportError("CSV must be UTF-8 encoded") from exc
    reader = _detect_reader(text)
    if reader.fieldnames is None:
        raise CsvImportError("CSV has no header row")
    headers = [h.strip() for h in reader.fieldnames if h and h.strip()]
    _check_duplicate_headers(list(reader.fieldnames))
    return headers, _parse_csv_rows(reader)


def _validate_xlsx_zip_safety(content: bytes) -> None:
    """Raises before ``openpyxl`` decompresses a single byte beyond what
    this function itself reads to make the call — see
    ``patients.csv_import``'s identical function for the full rationale."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as exc:
        raise CsvImportError("File is not a valid .xlsx file") from exc
    total_uncompressed = 0
    for info in zf.infolist():
        if info.file_size > MAX_XLSX_ENTRY_UNCOMPRESSED_BYTES:
            raise CsvImportError(
                f"'.xlsx' entry '{info.filename}' is larger than allowed when uncompressed"
            )
        if (
            info.compress_size > 0
            and info.file_size / info.compress_size > MAX_XLSX_COMPRESSION_RATIO
        ):
            raise CsvImportError(
                f"'.xlsx' entry '{info.filename}' has a suspicious compression ratio"
            )
        total_uncompressed += info.file_size
        if total_uncompressed > MAX_XLSX_UNCOMPRESSED_BYTES:
            raise CsvImportError("'.xlsx' file is larger than allowed when uncompressed")


def _xlsx_cell_to_str(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int | float):
        return str(int(value)) if isinstance(value, int) or value.is_integer() else repr(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    return str(value).strip()


def _parse_xlsx_rows(rows: Iterable[tuple], headers: list[str]) -> Iterator[dict[str, str]]:
    count = 0
    for raw in rows:
        count += 1
        if count > MAX_CSV_ROWS:
            raise CsvImportError(f"'.xlsx' file exceeds {MAX_CSV_ROWS} rows")
        row_dict: dict[str, str] = {}
        for header, cell_value in zip(headers, raw, strict=False):
            if not header:
                continue
            row_dict[header] = _xlsx_cell_to_str(cell_value)
        yield row_dict


def _decode_xlsx(content: bytes) -> tuple[list[str], Iterator[dict[str, str]]]:
    if len(content) > MAX_XLSX_BYTES:
        raise CsvImportError(f"'.xlsx' file exceeds {MAX_XLSX_BYTES // (1024 * 1024)} MiB")
    _validate_xlsx_zip_safety(content)
    try:
        import openpyxl

        workbook = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        rows = workbook.active.iter_rows(values_only=True)
        header_row = next(rows)
    except CsvImportError:
        raise
    except StopIteration as exc:
        raise CsvImportError("'.xlsx' file has no header row") from exc
    except Exception as exc:  # noqa: BLE001 — a corrupted/non-xlsx file must 422, not 500
        raise CsvImportError("File is not a valid .xlsx file") from exc
    headers = [str(h).strip() if h is not None else "" for h in header_row]
    _check_duplicate_headers(headers)
    return headers, _parse_xlsx_rows(rows, headers)


def _parse_bool(raw: str) -> bool:
    value = raw.strip().lower()
    if value in _TRUTHY:
        return True
    if value in _FALSY:
        return False
    raise CsvImportError("is_active must be true/false-like")


def _parse_decimal(raw: str, field: str) -> Decimal:
    try:
        return Decimal(raw)
    except InvalidOperation as exc:
        raise CsvImportError(f"{field} must be numeric") from exc


def _parse_uuid(raw: str, field: str) -> UUID:
    try:
        return UUID(raw)
    except ValueError as exc:
        raise CsvImportError(f"{field} must be a valid UUID") from exc


async def _validate_rows(
    db: AsyncSession,
    clinic_id: UUID,
    rows: Iterable[dict[str, str]],
) -> tuple[list[dict], list[dict], int]:
    """The one shared per-row validation+resolution loop both CSV and
    ``.xlsx`` rows feed into. Returns ``(intents, errors, total)``.

    Each intent is ``{"action": "create"|"update", "item_id": UUID |
    None, "data": dict}`` — ``data`` is already schema-validated
    (``CatalogItemCreate``/``Update``) and ready for
    ``CatalogService.create_item``/``update_item``.
    """
    intents: list[dict] = []
    errors: list[dict] = []
    seen_ids: set[str] = set()
    seen_codes: set[tuple[str, str]] = set()
    total = 0

    for line_number, raw_row in enumerate(rows, start=2):
        if all((v or "").strip() == "" for v in raw_row.values()):
            continue  # skip blank lines
        total += 1
        if total > MAX_CSV_ROWS:
            raise CsvImportError(f"exceeds {MAX_CSV_ROWS} rows")

        try:
            row_id_raw = (raw_row.get("id") or "").strip()
            internal_code = (raw_row.get("internal_code") or "").strip()
            code_system = (raw_row.get("code_system") or "").strip() or "internal"
            code_system_version = (raw_row.get("code_system_version") or "").strip() or None
            category_key = (raw_row.get("category_key") or "").strip()
            name_en = (raw_row.get("name_en") or "").strip()
            name_ar = (raw_row.get("name_ar") or "").strip()
            name_fr = (raw_row.get("name_fr") or "").strip()
            default_price_raw = (raw_row.get("default_price") or "").strip()
            cost_price_raw = (raw_row.get("cost_price") or "").strip()
            vat_type_id_raw = (raw_row.get("vat_type_id") or "").strip()
            is_active_raw = (raw_row.get("is_active") or "").strip()

            provided_names: dict[str, str] = {}
            if name_en:
                provided_names["en"] = name_en
            if name_ar:
                provided_names["ar"] = name_ar
            if name_fr:
                provided_names["fr"] = name_fr

            default_price = (
                _parse_decimal(default_price_raw, "default_price") if default_price_raw else None
            )
            cost_price = _parse_decimal(cost_price_raw, "cost_price") if cost_price_raw else None
            is_active = _parse_bool(is_active_raw) if is_active_raw else None

            vat_type_id: UUID | None = None
            if vat_type_id_raw:
                vat_type_id = _parse_uuid(vat_type_id_raw, "vat_type_id")
                vat_type = await VatTypeService.get_vat_type(db, clinic_id, vat_type_id)
                if vat_type is None:
                    raise CsvImportError("vat_type_id does not belong to this clinic")

            if row_id_raw:
                item_id = _parse_uuid(row_id_raw, "id")
                if row_id_raw in seen_ids:
                    raise CsvImportError(f"duplicate id '{row_id_raw}' within this file")
                seen_ids.add(row_id_raw)

                item = await CatalogService.get_item(db, clinic_id, item_id)
                if item is None:
                    raise CsvImportError("id not found in this clinic")

                data: dict = {}
                if provided_names:
                    data["names"] = {**(item.names or {}), **provided_names}
                if default_price is not None:
                    data["default_price"] = default_price
                if cost_price is not None:
                    data["cost_price"] = cost_price
                if vat_type_id is not None:
                    data["vat_type_id"] = vat_type_id
                if is_active is not None:
                    data["is_active"] = is_active

                CatalogItemUpdate.model_validate(data)
                intents.append({"action": "update", "item_id": item_id, "data": data})
            else:
                if not internal_code:
                    raise CsvImportError("internal_code is required when id is blank")
                code_key = (code_system, internal_code)
                if code_key in seen_codes:
                    raise CsvImportError(
                        f"duplicate (code_system, internal_code) "
                        f"'{code_system}/{internal_code}' within this file"
                    )
                seen_codes.add(code_key)

                existing = await CatalogService.get_item_by_code(
                    db, clinic_id, internal_code, code_system
                )
                if existing is not None:
                    # Idempotent retry: a blank-id row re-exported from a
                    # live item (or an earlier run of this same import)
                    # resolves to an update, never a 409.
                    data = {}
                    if provided_names:
                        data["names"] = {**(existing.names or {}), **provided_names}
                    if default_price is not None:
                        data["default_price"] = default_price
                    if cost_price is not None:
                        data["cost_price"] = cost_price
                    if vat_type_id is not None:
                        data["vat_type_id"] = vat_type_id
                    if is_active is not None:
                        data["is_active"] = is_active
                    CatalogItemUpdate.model_validate(data)
                    intents.append({"action": "update", "item_id": existing.id, "data": data})
                    continue

                if not category_key:
                    raise CsvImportError("category_key is required to create a new item")
                category = await CategoryService.get_category_by_key(db, clinic_id, category_key)
                if category is None:
                    raise CsvImportError(
                        f"category_key '{category_key}' not found in this clinic"
                    )

                data = {
                    "category_id": category.id,
                    "internal_code": internal_code,
                    "code_system": code_system,
                    "code_system_version": code_system_version,
                    "names": provided_names,
                    "default_price": default_price,
                    "cost_price": cost_price,
                }
                if vat_type_id is not None:
                    data["vat_type_id"] = vat_type_id
                if is_active is not None:
                    data["is_active"] = is_active

                CatalogItemCreate.model_validate(data)
                intents.append({"action": "create", "item_id": None, "data": data})

        except CsvImportError as exc:
            errors.append({"row": line_number, "message": str(exc)})
        except ValidationError as exc:
            first = exc.errors()[0]
            errors.append({"row": line_number, "message": f"{first['loc'][0]}: {first['msg']}"})

    return intents, errors, total


async def validate_catalog_file(
    db: AsyncSession,
    clinic_id: UUID,
    content: bytes,
    *,
    filename: str,
) -> tuple[list[dict], list[dict], int]:
    """Decode ``content`` (dispatched by ``filename``'s extension) and
    run the shared per-row validation loop. Returns ``(intents, errors,
    total)`` — see ``_validate_rows``."""
    if filename.lower().endswith(".xlsx"):
        _headers, rows = _decode_xlsx(content)
    else:
        _headers, rows = _decode_csv(content)
    return await _validate_rows(db, clinic_id, rows)


async def import_catalog_items(
    db: AsyncSession,
    clinic_id: UUID,
    intents: list[dict],
) -> tuple[int, int]:
    """Persist validated intents via the canonical create/update paths
    (``CatalogService``) — identical business rules to a manual edit,
    nothing CSV-specific bypasses them. Returns ``(created_count,
    updated_count)``."""
    created = 0
    updated = 0
    for intent in intents:
        if intent["action"] == "create":
            await CatalogService.create_item(db, clinic_id, dict(intent["data"]))
            created += 1
        else:
            item = await CatalogService.get_item(db, clinic_id, intent["item_id"])
            if item is None:
                continue
            await CatalogService.update_item(db, clinic_id, item, dict(intent["data"]))
            updated += 1
    return created, updated
