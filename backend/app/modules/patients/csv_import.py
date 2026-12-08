"""CSV patient import — parse, validate (dry-run), and commit.

Column contract (header row required; unknown columns ignored so exports
from other systems import without pre-cleaning):

    (first_name* + last_name*) or full_name*, phone, email,
    date_of_birth (YYYY-MM-DD or DD/MM/YYYY), notes, do_not_contact
    (true/1/yes/sí | false/0/no/blank), national_id, national_id_type,
    billing_name, billing_tax_id

A row may supply ``full_name`` instead of ``first_name``/``last_name``;
it is split on the first space (single-word names get the same "—"
placeholder last name ``migration_import`` uses). ``phone`` is
strict-normalized to E.164 at ingest (``normalize_phone_number_strict``,
clinic's configured country as default) — a value that can't be
validated as a real number is a row error, never a silently-stored
guess.

Delimiter is sniffed (`,` or `;`, comma fallback for Spanish Excel).
``*`` required. Validation reuses ``PatientCreate`` itself, so the import
can never admit a row the API would reject. Caps: 1000 rows, 1 MiB.
Duplicate detection is the single authoritative predicate
(``PatientService.duplicate_match_reason`` / ``find_potential_duplicate``,
Task 2) run against both earlier rows in this same file and existing
non-archived patients — there is no second, weaker same-file rule.
Commit skips matches unless ``allow_duplicates`` is set, and the
``create_patient`` call underneath is the one that actually enforces
this (per-row), not a pre-filter here.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable
from datetime import date, datetime
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.phone import normalize_phone_number_strict
from app.modules.patients.models import Patient

from .schemas import PatientCreate
from .service import DuplicatePatientError, PatientService

MAX_CSV_ROWS = 1000
MAX_CSV_BYTES = 1024 * 1024

REQUIRED_COLUMNS = ("first_name", "last_name")
FULL_NAME_COLUMN = "full_name"

# CSV header -> PatientCreate field. Unknown headers are ignored.
COLUMN_MAP = {
    "first_name": "first_name",
    "last_name": "last_name",
    "phone": "phone",
    "email": "email",
    "date_of_birth": "date_of_birth",
    "notes": "notes",
    "do_not_contact": "do_not_contact",
    "national_id": "national_id",
    "national_id_type": "national_id_type",
    "billing_name": "billing_name",
    "billing_tax_id": "billing_tax_id",
}

_TRUTHY = {"true", "1", "yes", "sí", "si", "y"}
_FALSY = {"false", "0", "no", "n", ""}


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


def _parse_date(raw: str, row_number: int, field: str) -> date:
    value = raw.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    raise CsvImportError(f"row {row_number}: {field} must be YYYY-MM-DD or DD/MM/YYYY")


def _parse_bool(raw: str, row_number: int) -> bool:
    value = raw.strip().lower()
    if value in _TRUTHY:
        return True
    if value in _FALSY:
        return False
    raise CsvImportError(f"row {row_number}: do_not_contact must be true/false-like")


def _split_full_name(raw: str) -> tuple[str, str]:
    """Split a single ``full_name`` value into ``(first_name, last_name)``.

    Splits on the first space only, so multi-word last names stay
    together (``"Ana Garcia Lopez"`` -> ``("Ana", "Garcia Lopez")``).
    A single-word name gets the same "—" placeholder last name
    ``migration_import.mappers.patient`` uses for a missing family name.
    """
    parts = raw.strip().split(maxsplit=1)
    return (parts[0], parts[1]) if len(parts) == 2 else (parts[0], "—")


#: Recognized column-mapping target fields: every ``COLUMN_MAP`` key (its
#: values are identical to its keys today, but the key side is the one
#: the mapping targets) plus the synthetic ``full_name`` column.
RECOGNIZED_TARGET_FIELDS = frozenset({*COLUMN_MAP.keys(), FULL_NAME_COLUMN})


def _validate_column_mapping(column_mapping: dict[str, str]) -> None:
    """Validate a ``column_mapping`` BEFORE it is applied to any row.

    Two failure modes, both whole-file ``CsvImportError``s naming the
    actual problem — never a silent proceed or a silent data drop:

    1. A target field that isn't one of ``RECOGNIZED_TARGET_FIELDS``
       (e.g. a typo) — named explicitly so the caller can fix the UI
       selection, not guess which of several mapping entries is wrong.
    2. Two different source headers aimed at the same target field —
       whichever one a ``dict``-comprehension processes last would
       otherwise silently overwrite the other with zero signal that a
       whole column's data was dropped.
    """
    for source_header, target_field in column_mapping.items():
        if target_field not in RECOGNIZED_TARGET_FIELDS:
            raise CsvImportError(
                f"column mapping: '{source_header}' -> '{target_field}' is not a "
                "recognized patient field"
            )

    seen: dict[str, str] = {}
    for source_header, target_field in column_mapping.items():
        if target_field in seen:
            raise CsvImportError(
                f"column mapping: '{seen[target_field]}' and '{source_header}' "
                f"both map to '{target_field}' — pick one per field"
            )
        seen[target_field] = source_header


def validate_patient_csv(
    content: bytes,
    clinic_country: str = "LB",
    *,
    column_mapping: dict[str, str] | None = None,
) -> tuple[list[PatientCreate], list[dict], int, list[int], list[str] | None]:
    """Validate CSV bytes without writing anything.

    Returns ``(valid_rows, errors, total, lines, detected_headers)`` where errors are
    ``{"row": int, "message": str}`` (row = 1-based file line) and
    ``lines`` parallels ``valid_rows`` for duplicate mapping.
    Raises ``CsvImportError`` for whole-file problems.

    ``clinic_country`` is the default region used both to split off a
    ``full_name`` column (no-op there) and, critically, to strict-
    normalize the ``phone`` column — a phone that doesn't validate for
    that country is a row error, not a stored guess.

    ``column_mapping`` (Task 11) lets a caller rename an uploaded file's
    actual headers ("Name", "Teléfono") onto this module's known column
    names before the rest of this function's per-row logic runs at all —
    this is what lets a later Excel importer reuse this function
    unchanged, since there is no "rewrite the header line" equivalent on
    a binary ``.xlsx`` file. When ``column_mapping`` is ``None`` and the
    file's headers don't already satisfy the "known columns or
    full_name" contract on their own, nothing can be validated yet:
    ``detected_headers`` carries the raw header list for the caller to
    show a mapping UI for, and ``valid``/``errors``/``lines`` come back
    empty. When ``column_mapping`` is supplied, it is validated (see
    ``_validate_column_mapping``) BEFORE being applied — never after —
    then every row's keys are renamed via it, and ``detected_headers``
    is ``None``.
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
    headers = [h.strip() for h in reader.fieldnames if h and h.strip()]

    def _satisfies_name_contract(candidate_headers: list[str]) -> bool:
        return FULL_NAME_COLUMN in candidate_headers or all(
            c in candidate_headers for c in REQUIRED_COLUMNS
        )

    if column_mapping is None:
        if not _satisfies_name_contract(headers):
            # Nothing can be validated yet — hand the raw headers back
            # so the caller can render a mapping UI and re-call with
            # column_mapping filled in.
            return [], [], 0, [], headers
        rows: Iterable[dict] = reader
    else:
        # Validate BEFORE applying — never rename a single row key on
        # an unvalidated mapping.
        _validate_column_mapping(column_mapping)
        headers = [column_mapping.get(h, h) for h in headers]
        if not _satisfies_name_contract(headers):
            missing = [c for c in REQUIRED_COLUMNS if c not in headers]
            raise CsvImportError(f"CSV missing required columns: {', '.join(missing)}")
        rows = ({column_mapping.get(h, h): v for h, v in raw_row.items()} for raw_row in reader)

    valid: list[PatientCreate] = []
    lines: list[int] = []
    errors: list[dict] = []
    total = 0
    for line_number, raw_row in enumerate(rows, start=2):
        if all((v or "").strip() == "" for v in raw_row.values()):
            continue  # skip blank lines
        total += 1
        if total > MAX_CSV_ROWS:
            raise CsvImportError(f"CSV exceeds {MAX_CSV_ROWS} rows")
        try:
            data: dict = {}
            for header in headers:
                if header == FULL_NAME_COLUMN or header not in COLUMN_MAP:
                    continue
                value = (raw_row.get(header) or "").strip()
                if value == "":
                    continue
                field = COLUMN_MAP[header]
                if field == "do_not_contact":
                    data[field] = _parse_bool(value, line_number)
                elif field == "date_of_birth":
                    data[field] = _parse_date(value, line_number, field)
                else:
                    data[field] = value

            if not data.get("first_name") and not data.get("last_name"):
                full_name_value = (raw_row.get(FULL_NAME_COLUMN) or "").strip()
                if full_name_value:
                    data["first_name"], data["last_name"] = _split_full_name(full_name_value)

            if data.get("phone"):
                normalized_phone = normalize_phone_number_strict(data["phone"], clinic_country)
                if normalized_phone is None:
                    errors.append(
                        {
                            "row": line_number,
                            "message": (
                                "phone: could not be validated as a real number "
                                "for the clinic's configured country"
                            ),
                        }
                    )
                    continue
                data["phone"] = normalized_phone

            valid.append(PatientCreate.model_validate(data))
            lines.append(line_number)
        except ValidationError as exc:
            first = exc.errors()[0]
            errors.append({"row": line_number, "message": f"{first['loc'][0]}: {first['msg']}"})
        except CsvImportError as exc:
            errors.append({"row": line_number, "message": str(exc)})
    return valid, errors, total, lines, None


def _row_key(row: PatientCreate) -> dict:
    """Project a validated row to the plain-dict shape
    ``PatientService.duplicate_match_reason`` compares — the exact same
    field set used for both an in-file row and a DB-fetched candidate.
    """
    return {
        "national_id": row.national_id,
        "email": row.email,
        "date_of_birth": row.date_of_birth,
        "phone": row.phone,
        "first_name": row.first_name,
        "last_name": row.last_name,
    }


async def find_duplicate_lines(
    db: AsyncSession,
    clinic_id: UUID,
    valid: list[PatientCreate],
    lines: list[int],
    *,
    default_country: str,
) -> list[dict]:
    """Flag rows matching an existing non-archived patient — or an
    earlier row already parsed from this same file.

    Both checks run through the single authoritative predicate (Task 2):
    an earlier row in the file is compared via
    ``PatientService.duplicate_match_reason`` directly (no DB access);
    only once no earlier row matches does this fall through to
    ``PatientService.find_potential_duplicate`` against the database.
    This makes a same-file repeat and a same-file-vs-database match
    judged by the exact same rule — there is no separate, weaker
    same-file-only check (no more ``"same_file"`` label; an in-file
    repeat reports the real tier, e.g. ``"phone+name"``).

    Returns ``{"row", "patient_id", "matched_on"}`` per flagged row;
    intra-file repeats carry ``patient_id: None``.

    O(n^2) worst case on the in-file comparisons (n <= MAX_CSV_ROWS, and
    most rows differ on name alone, so this is nowhere near the full
    1000^2 in practice) plus one DB query per row that reaches it —
    accepted costs, not accidental ones.
    """
    duplicates: list[dict] = []
    accepted: list[dict] = []
    for row, line_number in zip(valid, lines):
        row_key = _row_key(row)

        matched_on: str | None = None
        for earlier in accepted:
            matched_on = PatientService.duplicate_match_reason(
                earlier, row_key, default_country=default_country
            )
            if matched_on is not None:
                break

        if matched_on is not None:
            duplicates.append({"row": line_number, "patient_id": None, "matched_on": matched_on})
        else:
            match = await PatientService.find_potential_duplicate(
                db,
                clinic_id,
                national_id=row.national_id,
                email=row.email,
                date_of_birth=row.date_of_birth,
                phone=row.phone,
                first_name=row.first_name,
                last_name=row.last_name,
                default_country=default_country,
            )
            if match is not None:
                duplicates.append(
                    {
                        "row": line_number,
                        "patient_id": str(match.patient_id),
                        "matched_on": match.matched_on,
                    }
                )

        accepted.append(row_key)
    return duplicates


async def import_patients(
    db: AsyncSession,
    clinic_id: UUID,
    rows: list[PatientCreate],
    *,
    allow_duplicates: bool,
    created_by_user_id: UUID,
) -> tuple[list[Patient], int]:
    """Persist validated rows via the canonical create path (events fire).

    Each row goes through ``PatientService.create_patient`` individually
    — its own duplicate check (the same authoritative predicate used by
    the dry-run preview) is what actually enforces skip-on-duplicate
    here, per row, not a pre-filter computed ahead of time. This is
    deliberate: a row that looked clean at dry-run time can still lose a
    race to a patient created in between, and that row must be skipped
    without aborting the rest of the batch.

    ``suppress_triggered_notifications=True`` on every call — a bulk
    import must never fan out welcome messages/webhooks per row, same
    policy as ``migration_import``.
    """
    created: list[Patient] = []
    skipped = 0
    for row in rows:
        try:
            created.append(
                await PatientService.create_patient(
                    db,
                    clinic_id,
                    row.model_dump(exclude_unset=True),
                    suppress_triggered_notifications=True,
                    allow_duplicate=allow_duplicates,
                    created_by_user_id=created_by_user_id,
                )
            )
        except DuplicatePatientError:
            skipped += 1
    return created, skipped
