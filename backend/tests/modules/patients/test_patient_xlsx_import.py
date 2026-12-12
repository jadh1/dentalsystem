"""Excel (.xlsx) patient import (Task 15) — shares the CSV pipeline's
column mapping, duplicate review, and suppression logic unchanged via
``validate_patient_file``'s shared per-row loop. The only genuinely new
behavior here is xlsx-specific: zip-level decompression-bomb defense
(before ``openpyxl`` ever touches a byte) and the numeric-typed-phone-cell
ambiguity warning, which a CSV text cell cannot produce."""

from __future__ import annotations

import io
import os
import zipfile

import openpyxl
import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.core.email.encryption import encrypt_password
from app.modules.integrations.models import WebhookDelivery, WebhookSubscription
from app.modules.notifications.models import CommunicationMessage
from app.modules.patients.csv_import import (
    MAX_XLSX_BYTES,
    MAX_XLSX_ENTRY_UNCOMPRESSED_BYTES,
    MAX_XLSX_UNCOMPRESSED_BYTES,
    CsvImportError,
    validate_patient_file,
)


def _build_test_xlsx(headers: list[str], rows: list[list]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _build_zip_with_one_oversized_entry(size: int) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("huge.xml", b"0" * size)
    return buf.getvalue()


def _build_zip_with_compression_ratio() -> bytes:
    # 5 MiB of a single repeated byte — well under the per-entry and
    # total caps on its own, but deflate crushes it to a trivial
    # compressed size, so the ratio alone must catch it.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("ratio.xml", b"0" * (5 * 1024 * 1024))
    return buf.getvalue()


def _build_zip_with_many_small_entries(count: int, each_uncompressed: int) -> bytes:
    # Random, not repeated — each entry's own compression ratio must
    # stay low (~1), isolating the *total*-across-entries cap from the
    # per-entry ratio cap.
    blob = os.urandom(each_uncompressed)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for i in range(count):
            zf.writestr(f"part{i}.bin", blob)
    return buf.getvalue()


def test_xlsx_numeric_phone_cell_strips_trailing_zero_decimal_and_is_flagged_ambiguous() -> None:
    content = _build_test_xlsx(
        headers=["first_name", "last_name", "phone"], rows=[["Ana", "Garcia", 34600111222]]
    )
    valid, errors, total, lines, detected, warnings = validate_patient_file(
        content, filename="patients.xlsx", clinic_country="ES"
    )
    assert not errors
    assert valid[0].phone  # normalized, not "34600111222.0"
    assert len(warnings) == 1  # numeric-typed cell — ambiguous regardless of whether it validated


def test_xlsx_unnormalizable_numeric_phone_is_a_row_error_not_a_guess() -> None:
    content = _build_test_xlsx(
        headers=["first_name", "last_name", "phone"], rows=[["Ana", "Garcia", 12]]
    )
    valid, errors, total, lines, detected, warnings = validate_patient_file(
        content, filename="patients.xlsx", clinic_country="LB"
    )
    assert len(errors) == 1
    assert valid == []


def test_xlsx_text_typed_phone_cell_gets_no_ambiguity_warning() -> None:
    # A phone cell saved as text (e.g. "0470123456") carries no
    # leading-zero ambiguity — only numeric-typed cells do.
    content = _build_test_xlsx(
        headers=["first_name", "last_name", "phone"], rows=[["Ana", "Garcia", "0470123456"]]
    )
    valid, errors, total, lines, detected, warnings = validate_patient_file(
        content, filename="patients.xlsx", clinic_country="BE"
    )
    assert warnings == []


def test_xlsx_column_mapping_matches_csv_behavior() -> None:
    content = _build_test_xlsx(
        headers=["Nombre", "Teléfono"], rows=[["Ana Garcia", "+34600111222"]]
    )
    valid, errors, total, lines, detected, warnings = validate_patient_file(
        content,
        filename="patients.xlsx",
        clinic_country="LB",
        column_mapping={"Nombre": "full_name", "Teléfono": "phone"},
    )
    assert not errors
    assert valid[0].first_name == "Ana"
    assert valid[0].last_name == "Garcia"
    assert valid[0].phone == "+34600111222"


def test_oversized_xlsx_upload_is_rejected_before_full_parse() -> None:
    huge = b"PK" + b"\x00" * (MAX_XLSX_BYTES + 1)
    with pytest.raises(CsvImportError):
        validate_patient_file(huge, filename="patients.xlsx", clinic_country="LB")


def test_malformed_xlsx_is_rejected_cleanly_not_a_500() -> None:
    with pytest.raises(CsvImportError):
        validate_patient_file(b"not actually a zip", filename="patients.xlsx", clinic_country="LB")


def test_xlsx_with_one_oversized_zip_entry_is_rejected_before_openpyxl_touches_it() -> None:
    bomb = _build_zip_with_one_oversized_entry(MAX_XLSX_ENTRY_UNCOMPRESSED_BYTES + 1)
    with pytest.raises(CsvImportError):
        validate_patient_file(bomb, filename="patients.xlsx", clinic_country="LB")


def test_xlsx_with_excessive_compression_ratio_is_rejected() -> None:
    # Sanity-check the fixture actually exercises the ratio path, not the
    # per-entry-size path (which has its own dedicated test above).
    assert (5 * 1024 * 1024) < MAX_XLSX_ENTRY_UNCOMPRESSED_BYTES
    bomb = _build_zip_with_compression_ratio()
    with pytest.raises(CsvImportError):
        validate_patient_file(bomb, filename="patients.xlsx", clinic_country="LB")


def test_xlsx_with_excessive_total_uncompressed_size_across_many_small_entries_is_rejected() -> (
    None
):
    each = 100 * 1024  # under both the per-entry cap and the ratio cap on its own
    count = 600  # 600 * 100 KiB ≈ 58.6 MiB, over the 50 MiB total cap
    assert each < MAX_XLSX_ENTRY_UNCOMPRESSED_BYTES
    assert count * each > MAX_XLSX_UNCOMPRESSED_BYTES
    bomb = _build_zip_with_many_small_entries(count, each)
    with pytest.raises(CsvImportError):
        validate_patient_file(bomb, filename="patients.xlsx", clinic_country="LB")


async def test_xlsx_duplicate_preview_matches_csv_behavior(
    client: AsyncClient, auth_headers: dict, test_patient
) -> None:
    content = _build_test_xlsx(
        headers=["first_name", "last_name", "phone"],
        rows=[[test_patient.first_name, test_patient.last_name, test_patient.phone]],
    )
    response = await client.post(
        "/api/v1/patients/import.csv",  # dry_run defaults True
        files={
            "file": (
                "patients.xlsx",
                content,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    report = response.json()["data"]
    assert report["valid"] == 1
    assert len(report["duplicates"]) == 1
    assert report["duplicates"][0]["patient_id"] == str(test_patient.id)


async def test_xlsx_and_csv_share_the_same_suppression_behavior(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, db_session: AsyncSession
) -> None:
    db_session.add(
        WebhookSubscription(
            clinic_id=test_clinic.id,
            target_url="https://example.com/hook",
            event_types=["patient.created"],
            secret_encrypted=encrypt_password("whsec"),
        )
    )
    await db_session.commit()

    content = _build_test_xlsx(
        headers=["first_name", "last_name", "phone"],
        rows=[[f"P{i}", "Test", f"7000{i:04d}"] for i in range(20)],
    )
    response = await client.post(
        "/api/v1/patients/import.csv?dry_run=false",
        files={
            "file": (
                "patients.xlsx",
                content,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    report = response.json()["data"]
    assert report["created"] == 20

    assert (await db_session.execute(select(CommunicationMessage))).scalars().all() == []
    assert (await db_session.execute(select(WebhookDelivery))).scalars().all() == []


async def test_xlsx_import_writes_an_import_log_row_with_xlsx_source(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic, db_session: AsyncSession
) -> None:
    from app.modules.patients.models import PatientImportLog

    content = _build_test_xlsx(
        headers=["first_name", "last_name", "phone"], rows=[["New", "Patient", "+34600999888"]]
    )
    response = await client.post(
        "/api/v1/patients/import.csv?dry_run=false",
        files={
            "file": (
                "patients.xlsx",
                content,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    log = (
        await db_session.execute(
            select(PatientImportLog).where(PatientImportLog.clinic_id == test_clinic.id)
        )
    ).scalar_one()
    assert log.source == "xlsx"
    assert log.created_count == 1
