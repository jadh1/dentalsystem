"""CSV expense import — parse, validate (dry-run), and commit.

Column contract (header row required; unknown columns ignored):

    category* (rent|utilities|salaries|supplies|equipment|insurance|
    maintenance|other), amount* (decimal > 0), expense_date* (YYYY-MM-DD
    or DD/MM/YYYY), description

Decimal comma in ``amount`` (``1200,50``) is accepted alongside the dot.

Delimiter is sniffed (`,` or `;`, comma fallback for Spanish Excel).
``*`` required. Validation reuses ``ExpenseCreate`` itself, so the import
can never admit a row the API would reject. Caps: 1000 rows, 1 MiB.
Commit is all-or-nothing (single flush; the request commits) — unlike
single ``create_expense``, which commits per call.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.expenses.models import Expense

from .schemas import ExpenseCreate
from .service import ExpenseService

MAX_CSV_ROWS = 1000
MAX_CSV_BYTES = 1024 * 1024

REQUIRED_COLUMNS = ("category", "amount", "expense_date")

COLUMN_MAP = {
    "category": "category",
    "amount": "amount",
    "expense_date": "expense_date",
    "description": "description",
}


class CsvImportError(ValueError):
    """Whole-file rejection (encoding, header, caps). Maps to 422."""


async def read_upload_limited(file) -> bytes:  # noqa: ANN001 — Starlette UploadFile
    """Read at most cap+1 bytes so the size check precedes buffering."""
    content = await file.read(MAX_CSV_BYTES + 1)
    if len(content) > MAX_CSV_BYTES:
        raise CsvImportError(f"CSV exceeds {MAX_CSV_BYTES // 1024} KiB")
    return content


def _detect_reader(text: str) -> csv.DictReader:
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;")
    except csv.Error:
        return csv.DictReader(io.StringIO(text))
    return csv.DictReader(io.StringIO(text), dialect=dialect)


def _parse_date(raw: str, row_number: int) -> object:
    value = raw.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    raise CsvImportError(f"row {row_number}: expense_date must be YYYY-MM-DD or DD/MM/YYYY")


def validate_expense_csv(content: bytes) -> tuple[list[ExpenseCreate], list[dict], int]:
    """Validate CSV bytes without writing anything.

    Returns ``(valid_rows, errors, total)`` where errors are
    ``{"row": int, "message": str}`` (row = 1-based file line).
    Raises ``CsvImportError`` for whole-file problems.
    """
    if len(content) > MAX_CSV_BYTES:
        raise CsvImportError(f"CSV exceeds {MAX_CSV_BYTES // 1024} KiB")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise CsvImportError("CSV must be UTF-8 encoded")
    reader = _detect_reader(text)
    if reader.fieldnames is None:
        raise CsvImportError("CSV has no header row")

    # GitHub #191: pair each RAW fieldname (as DictReader actually produced
    # it — unstripped, possibly repeated) with its stripped canonical name.
    # Looking up a row's value by the *stripped* name against a dict keyed
    # by the *raw* name (the original bug) silently misses any header with
    # leading/trailing whitespace, even though that header passed the
    # required-column check. Using this pairing for the row lookup instead
    # of re-deriving the raw key fixes that regardless of padding.
    raw_pairs = [(fn, fn.strip()) for fn in reader.fieldnames if fn and fn.strip()]
    stripped_names = [s for _, s in raw_pairs]

    # Reject duplicate canonical names outright — `csv.DictReader` itself
    # collapses two identical raw header strings into one dict key holding
    # only the LAST column's value, so `category,amount,amount,expense_date`
    # with `rent,1200,12,...` would otherwise silently read `amount=12` and
    # discard 1200 with no validation error at all.
    seen: set[str] = set()
    duplicates: set[str] = set()
    for name in stripped_names:
        (duplicates if name in seen else seen).add(name)
    if duplicates:
        raise CsvImportError(f"CSV has duplicate column header(s): {', '.join(sorted(duplicates))}")

    missing = [c for c in REQUIRED_COLUMNS if c not in stripped_names]
    if missing:
        raise CsvImportError(f"CSV missing required columns: {', '.join(missing)}")

    raw_to_stripped = dict(raw_pairs)

    valid: list[ExpenseCreate] = []
    errors: list[dict] = []
    total = 0
    for line_number, raw_row in enumerate(reader, start=2):
        # `csv.DictReader`'s default restkey (`None`) collects any values
        # beyond the header's own column count into a *list* under that
        # key — included in `raw_row.values()`, so the blank-row check
        # below must never iterate it directly: `.strip()` on a list
        # raises `AttributeError`, uncaught by the router (only
        # `CsvImportError` is handled there), turning one malformed row
        # into a 500 instead of a reported row error.
        overflow = raw_row.get(None)
        canonical_row = {stripped: raw_row.get(raw) for raw, stripped in raw_to_stripped.items()}

        if overflow:
            total += 1
            if total > MAX_CSV_ROWS:
                raise CsvImportError(f"CSV exceeds {MAX_CSV_ROWS} rows")
            errors.append(
                {
                    "row": line_number,
                    "message": f"row has {len(overflow)} more value(s) than the header has columns",
                }
            )
            continue

        if all((v or "").strip() == "" for v in canonical_row.values()):
            continue  # skip blank lines
        total += 1
        if total > MAX_CSV_ROWS:
            raise CsvImportError(f"CSV exceeds {MAX_CSV_ROWS} rows")
        try:
            data = {
                COLUMN_MAP[header]: (canonical_row.get(header) or "").strip()
                for header in stripped_names
                if header in COLUMN_MAP
            }
            data = {k: v for k, v in data.items() if v != ""}
            if "expense_date" in data:
                data["expense_date"] = _parse_date(data["expense_date"], line_number)
            amount = data.get("amount", "")
            if "," in amount and "." not in amount:
                data["amount"] = amount.replace(",", ".")  # Spanish Excel: 1200,50
            valid.append(ExpenseCreate.model_validate(data))
        except ValidationError as exc:
            first = exc.errors()[0]
            errors.append({"row": line_number, "message": f"{first['loc'][0]}: {first['msg']}"})
    return valid, errors, total


async def import_expenses(
    db: AsyncSession,
    clinic_id: UUID,
    user_id: UUID | None,
    rows: list[ExpenseCreate],
    *,
    idempotency_key: str | None = None,
) -> list[Expense]:
    """Persist validated rows via bulk create (all-or-nothing)."""
    return await ExpenseService.bulk_create(
        db, clinic_id, rows, user_id, idempotency_key=idempotency_key
    )
