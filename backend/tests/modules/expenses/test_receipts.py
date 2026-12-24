"""``ExpenseReceiptService.upload`` — magic-byte content validation,
storage, and inline compensating cleanup (financial architecture
program, F6, Task 25).

Storage is faked in-memory (same convention
``tests/modules/imaging_viewer/test_imaging_viewer.py`` already
established for this exact seam) rather than exercising the real
local-filesystem backend — this file proves ``receipts.py``'s own
logic (validation, path-building, the insert-then-compensate
ordering), not ``media``'s storage backends, which have their own
tests.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership
from app.modules.expenses import receipts as receipts_module
from app.modules.expenses.models import Expense, ExpenseReceipt
from app.modules.expenses.receipts import (
    ExpenseReceiptService,
    ReceiptTooLargeError,
    UnrecognizedReceiptContentError,
)
from app.modules.expenses.schemas import ExpenseCreate
from app.modules.expenses.service import ExpenseService


class _FakeStorage:
    """In-memory stand-in for the media storage backend — same shape as
    ``tests/modules/imaging_viewer/test_imaging_viewer.py``'s own
    ``_FakeStorage``, extended with ``delete``/``exists`` since
    ``upload`` needs the full seam, not just ``store``."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.deleted: list[str] = []

    async def store(self, data: bytes, path: str) -> str:
        self.files[path] = data
        return path

    async def retrieve(self, path: str) -> bytes:
        return self.files[path]

    async def delete(self, path: str) -> bool:
        self.deleted.append(path)
        return self.files.pop(path, None) is not None

    async def exists(self, path: str) -> bool:
        return path in self.files


@pytest.fixture()
def fake_storage(monkeypatch: pytest.MonkeyPatch) -> _FakeStorage:
    storage = _FakeStorage()
    monkeypatch.setattr(receipts_module, "get_storage_backend", lambda: storage)
    return storage


async def _acting_user_id(db: AsyncSession, clinic_id: UUID) -> UUID:
    membership = (
        await db.execute(select(ClinicMembership).where(ClinicMembership.clinic_id == clinic_id))
    ).scalar_one()
    return membership.user_id


async def _expense(db: AsyncSession, clinic: Clinic) -> Expense:
    return await ExpenseService.create_expense(
        db,
        clinic.id,
        ExpenseCreate(category="rent", amount=Decimal("1200.00"), expense_date=date(2026, 8, 1)),
        None,
    )


@pytest.mark.asyncio
async def test_upload_sniffs_pdf_content_and_stores_a_receipt_row(
    db_session: AsyncSession, test_clinic: Clinic, fake_storage: _FakeStorage
):
    expense = await _expense(db_session, test_clinic)
    await db_session.commit()
    user_id = await _acting_user_id(db_session, test_clinic.id)

    receipt = await ExpenseReceiptService.upload(
        db_session,
        test_clinic.id,
        expense.id,
        user_id,
        b"%PDF-1.4\n%fake pdf content for the test\n",
        "invoice.pdf",
    )
    await db_session.commit()

    assert receipt.mime_type == "application/pdf"
    assert receipt.expense_id == expense.id
    assert receipt.storage_path in fake_storage.files
    assert fake_storage.files[receipt.storage_path].startswith(b"%PDF")


@pytest.mark.asyncio
async def test_upload_sniffs_jpeg_and_png_content_too(
    db_session: AsyncSession, test_clinic: Clinic, fake_storage: _FakeStorage
):
    expense = await _expense(db_session, test_clinic)
    await db_session.commit()
    user_id = await _acting_user_id(db_session, test_clinic.id)

    jpeg = await ExpenseReceiptService.upload(
        db_session,
        test_clinic.id,
        expense.id,
        user_id,
        b"\xff\xd8\xff\xe0 fake jpeg bytes",
        "photo.jpg",
    )
    png = await ExpenseReceiptService.upload(
        db_session,
        test_clinic.id,
        expense.id,
        user_id,
        b"\x89PNG\r\n\x1a\n fake png bytes",
        "photo.png",
    )
    await db_session.commit()

    assert jpeg.mime_type == "image/jpeg"
    assert png.mime_type == "image/png"


@pytest.mark.asyncio
async def test_upload_rejects_content_that_does_not_match_any_accepted_format(
    db_session: AsyncSession, test_clinic: Clinic, fake_storage: _FakeStorage
):
    expense = await _expense(db_session, test_clinic)
    await db_session.commit()
    user_id = await _acting_user_id(db_session, test_clinic.id)

    with pytest.raises(UnrecognizedReceiptContentError):
        await ExpenseReceiptService.upload(
            db_session,
            test_clinic.id,
            expense.id,
            user_id,
            b"this is plain text, not a receipt",
            "notes.txt",
        )
    assert fake_storage.files == {}


@pytest.mark.asyncio
async def test_upload_rejects_oversized_file(
    db_session: AsyncSession,
    test_clinic: Clinic,
    fake_storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(receipts_module.settings, "STORAGE_MAX_FILE_SIZE", 10)
    expense = await _expense(db_session, test_clinic)
    await db_session.commit()
    user_id = await _acting_user_id(db_session, test_clinic.id)

    with pytest.raises(ReceiptTooLargeError):
        await ExpenseReceiptService.upload(
            db_session,
            test_clinic.id,
            expense.id,
            user_id,
            b"%PDF-1.4 this is way more than ten bytes",
            "invoice.pdf",
        )
    assert fake_storage.files == {}


@pytest.mark.asyncio
async def test_upload_404s_for_a_nonexistent_expense_without_writing_to_storage(
    db_session: AsyncSession, test_clinic: Clinic, fake_storage: _FakeStorage
):
    user_id = await _acting_user_id(db_session, test_clinic.id)

    with pytest.raises(HTTPException) as exc_info:
        await ExpenseReceiptService.upload(
            db_session,
            test_clinic.id,
            uuid4(),
            user_id,
            b"%PDF-1.4 fake pdf content",
            "invoice.pdf",
        )
    assert exc_info.value.status_code == 404
    assert fake_storage.files == {}


@pytest.mark.asyncio
async def test_db_insert_failure_after_successful_upload_triggers_a_compensating_storage_delete(
    db_session: AsyncSession,
    test_clinic: Clinic,
    fake_storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
):
    """Task 25's own named test."""
    expense = await _expense(db_session, test_clinic)
    await db_session.commit()
    user_id = await _acting_user_id(db_session, test_clinic.id)

    async def failing_flush() -> None:
        raise RuntimeError("simulated DB failure after a successful upload")

    monkeypatch.setattr(db_session, "flush", failing_flush)

    with pytest.raises(RuntimeError, match="simulated DB failure"):
        await ExpenseReceiptService.upload(
            db_session,
            test_clinic.id,
            expense.id,
            user_id,
            b"%PDF-1.4 fake pdf content",
            "invoice.pdf",
        )

    # The file was genuinely stored (the failure happens after store(),
    # not instead of it) and then genuinely removed again.
    assert len(fake_storage.deleted) == 1
    assert fake_storage.files == {}
    # No orphaned ExpenseReceipt row either.
    rows = (await db_session.execute(select(ExpenseReceipt))).scalars().all()
    assert rows == []


@pytest.mark.asyncio
async def test_compensating_delete_failure_is_logged_with_the_storage_path_not_silently_swallowed(
    db_session: AsyncSession,
    test_clinic: Clinic,
    fake_storage: _FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    """Task 25's own named test."""
    expense = await _expense(db_session, test_clinic)
    await db_session.commit()
    user_id = await _acting_user_id(db_session, test_clinic.id)

    async def failing_flush() -> None:
        raise RuntimeError("simulated DB failure")

    async def failing_delete(path: str) -> bool:
        raise RuntimeError("simulated storage backend outage")

    monkeypatch.setattr(db_session, "flush", failing_flush)
    monkeypatch.setattr(fake_storage, "delete", failing_delete)

    with caplog.at_level("ERROR", logger="app.modules.expenses.receipts"):
        with pytest.raises(RuntimeError, match="simulated DB failure"):
            await ExpenseReceiptService.upload(
                db_session,
                test_clinic.id,
                expense.id,
                user_id,
                b"%PDF-1.4 fake pdf content",
                "invoice.pdf",
            )

    error_records = [r for r in caplog.records if r.levelname == "ERROR"]
    assert len(error_records) == 1
    logged_message = error_records[0].getMessage()
    assert "storage_path=" in logged_message
    assert "expense_receipts" in logged_message  # the real path, not a placeholder
