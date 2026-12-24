"""ExpenseReceiptService — upload a receipt/invoice file for an
``Expense`` (financial architecture program, F6, Task 25).

Content validation is real magic-byte sniffing on the file's own bytes,
**not** ``media.validation.validate_mime_type`` — that function only
checks the client-supplied ``Content-Type`` header (confirmed by
reading ``media/validation.py`` directly), which a malicious or simply
mislabeled upload can lie about. Follows the same per-format
sniff-function precedent ``imaging_viewer/service.py``'s
``is_dicom_bytes`` already established in this codebase (a magic byte
sequence, checked against the content itself) rather than reaching for
a generic "magic bytes" library this codebase doesn't otherwise use.

Storage uses ``media``'s pluggable backend (``media.storage
.get_storage_backend``) — the one legitimate reason
``expenses.manifest.depends`` gained ``media`` in Task 24. Never
``media.Document``/``MediaAttachment``: see ``ExpenseReceipt``'s own
docstring in ``models.py`` for why that patient-centric machinery
doesn't fit a receipt.

Smallest correct fix for the upload-then-insert two-step operation,
not a new subsystem (per the plan's own "choose the smallest correct
solution" framing): if the DB insert fails *after* a successful
``storage.store()`` call, this same function's own ``except`` block
makes a best-effort compensating ``storage.delete(path)`` call inline.
If that delete also fails, it's logged at ``ERROR`` with the storage
path so the orphan is at least discoverable, never silently swallowed.
This does not fix ``media``'s own pre-existing version of this same gap
(``DocumentService.create_document`` has no such compensation) — that
is a separate, unrelated module's defect, out of scope here; this task
only ensures the **new** code this plan writes doesn't repeat it.
"""

from __future__ import annotations

import logging
from datetime import datetime
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.modules.media.storage import get_storage_backend
from app.modules.media.validation import get_file_extension

from .models import ExpenseReceipt
from .service import ExpenseService

logger = logging.getLogger(__name__)

#: Magic-byte prefix -> canonical MIME type for the content types an
#: expense receipt may legitimately be: a scanned/exported invoice
#: (PDF) or a phone photo of a paper receipt (JPEG/PNG). Checked
#: against the file's own bytes, never the caller-supplied filename or
#: a Content-Type header. Deliberately a small, explicit allowlist —
#: widen it only for a real, named receipt format, the same discipline
#: ``routing.METHOD_TO_KIND`` uses for payment methods.
_RECEIPT_MAGIC_BYTES: dict[bytes, str] = {
    b"%PDF": "application/pdf",
    b"\xff\xd8\xff": "image/jpeg",
    b"\x89PNG\r\n\x1a\n": "image/png",
}


class UnrecognizedReceiptContentError(ValueError):
    """The uploaded bytes don't match any accepted receipt format's
    magic-byte signature, regardless of what the filename or a
    Content-Type header claims."""


class ReceiptTooLargeError(ValueError):
    """The uploaded file exceeds ``settings.STORAGE_MAX_FILE_SIZE``."""


def sniff_receipt_mime_type(file_data: bytes) -> str:
    """Real content-based MIME detection via magic-byte sniffing.

    Raises :class:`UnrecognizedReceiptContentError` rather than
    returning ``None`` — every caller needs a concrete MIME type to
    store, and "unrecognized" is always an error here, never a
    legitimate "unknown but allowed" case.
    """
    for magic, mime_type in _RECEIPT_MAGIC_BYTES.items():
        if file_data.startswith(magic):
            return mime_type
    raise UnrecognizedReceiptContentError(
        "File content does not match any accepted receipt format "
        f"(accepted: {sorted(_RECEIPT_MAGIC_BYTES.values())})"
    )


def _generate_storage_path(clinic_id: UUID, expense_id: UUID, original_filename: str) -> str:
    """``{clinic_id}/expense_receipts/{expense_id}/{YYYY-MM}/{uuid}.{ext}``
    — same shape as ``media.service.DocumentService
    .generate_storage_path``, substituting an ``expense_receipts/
    {expense_id}`` segment for that function's ``{patient_id}`` segment,
    since a receipt has no patient at all."""
    year_month = datetime.utcnow().strftime("%Y-%m")
    file_id = uuid4()
    ext = get_file_extension(original_filename)
    base = f"{clinic_id}/expense_receipts/{expense_id}/{year_month}/{file_id}"
    return f"{base}.{ext}" if ext else base


class ExpenseReceiptService:
    @staticmethod
    async def upload(
        db: AsyncSession,
        clinic_id: UUID,
        expense_id: UUID,
        user_id: UUID,
        file_data: bytes,
        original_filename: str,
    ) -> ExpenseReceipt:
        """Validate, store, and record one receipt file.

        Raises (never caught here, all propagate to the caller):
        :class:`ReceiptTooLargeError`, :class:`UnrecognizedReceiptContentError`,
        the 404 ``HTTPException`` from :func:`ExpenseService.get_expense`
        if ``expense_id`` doesn't resolve for this clinic. The expense
        lookup runs **before** any storage write — an invalid
        ``expense_id`` must never cost a real upload.
        """
        if len(file_data) > settings.STORAGE_MAX_FILE_SIZE:
            raise ReceiptTooLargeError(
                f"File size {len(file_data)} exceeds the "
                f"{settings.STORAGE_MAX_FILE_SIZE} byte limit"
            )
        mime_type = sniff_receipt_mime_type(file_data)

        # 404s uncaught if the expense doesn't exist/belong to another
        # clinic/is soft-deleted — before any storage write.
        await ExpenseService.get_expense(db, clinic_id, expense_id)

        storage = get_storage_backend()
        storage_path = _generate_storage_path(clinic_id, expense_id, original_filename)
        await storage.store(file_data, storage_path)

        try:
            receipt = ExpenseReceipt(
                clinic_id=clinic_id,
                expense_id=expense_id,
                original_filename=original_filename,
                storage_path=storage_path,
                mime_type=mime_type,
                file_size=len(file_data),
                uploaded_by=user_id,
            )
            db.add(receipt)
            await db.flush()
        except Exception:
            # Remove the pending, never-flushed object from the
            # session's identity map before re-raising — otherwise an
            # unrelated later query's own autoflush (which does not go
            # through this AsyncSession's public .flush(), so a test or
            # caller cannot even see it coming) could silently resurrect
            # and persist exactly the row this except block exists to
            # discard, despite the upload having been reported as
            # failed.
            db.expunge(receipt)
            try:
                await storage.delete(storage_path)
            except Exception:
                logger.error(
                    "ExpenseReceipt insert failed for expense %s (clinic %s), and the "
                    "compensating delete of the orphaned upload also failed — storage_path=%s "
                    "is now an orphan requiring manual cleanup",
                    expense_id,
                    clinic_id,
                    storage_path,
                )
            raise
        return receipt

    @staticmethod
    async def list_receipts(
        db: AsyncSession, clinic_id: UUID, expense_id: UUID
    ) -> list[ExpenseReceipt]:
        """All receipts for one expense, newest first. 404s via
        ``ExpenseService.get_expense`` if the expense doesn't resolve for
        this clinic — same "validate the owner before touching its
        children" convention as ``upload`` itself. No pagination: a
        receipt list is per-expense and low-volume, the same judgment
        call ``SettlementService.list_settlements`` (F6 Task 19) already
        made for a structurally similar low-volume table."""
        await ExpenseService.get_expense(db, clinic_id, expense_id)
        stmt = (
            select(ExpenseReceipt)
            .where(ExpenseReceipt.clinic_id == clinic_id, ExpenseReceipt.expense_id == expense_id)
            .order_by(ExpenseReceipt.created_at.desc(), ExpenseReceipt.id.desc())
        )
        return list((await db.execute(stmt)).scalars().all())

    @staticmethod
    async def get_receipt(db: AsyncSession, clinic_id: UUID, receipt_id: UUID) -> ExpenseReceipt:
        """One receipt, clinic-scoped. 404s uncaught (never a bare
        ``None`` return) — same convention as ``ExpenseService
        .get_expense``."""
        stmt = select(ExpenseReceipt).where(
            ExpenseReceipt.id == receipt_id, ExpenseReceipt.clinic_id == clinic_id
        )
        receipt = (await db.execute(stmt)).scalar_one_or_none()
        if receipt is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Receipt not found")
        return receipt
