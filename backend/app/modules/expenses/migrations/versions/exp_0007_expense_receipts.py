"""expenses: ExpenseReceipt — uploaded receipt/invoice files for an
Expense (financial architecture program, F6, Task 24).

One row per uploaded file, append-only (no "replace" operation — same
"never silently rewrite financial history" convention as
``ExpenseCorrection``, ``exp_0006``). Deliberately **not** the generic
``media.Document``/``MediaAttachment`` polymorphic-attachment plumbing:
that machinery is patient-centric (``Document.patient_id`` is a
mandatory, non-nullable FK) and an expense receipt has no patient at
all. This table instead reuses only ``media``'s lower-level,
patient-agnostic seams (the pluggable storage backend,
``media.storage.get_storage_backend`` — the actual write side,
``ExpenseReceiptService.upload``, is F6 Task 25) — which is why this
task is also where ``expenses.manifest.depends`` gains ``media``,
exactly the one exception every prior migration's own docstring in
this module has already flagged (``exp_0006``'s own text: "expenses
.manifest.depends stays [] except media").

No FK into any ``media`` table — ``expense_receipts`` stores its own
``storage_path`` directly (globally unique, same convention as
``media.Document.storage_path``), so this module never needs a
cross-module FK, only the dependency declaration for the storage-seam
import Task 25 adds.

Revision ID: exp_0007
Revises: exp_0006
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "exp_0007"
down_revision: str | None = "exp_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "expense_receipts",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("clinic_id", sa.UUID(), nullable=False),
        sa.Column("expense_id", sa.UUID(), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("storage_path", sa.String(length=500), nullable=False),
        sa.Column("mime_type", sa.String(length=100), nullable=False),
        sa.Column("file_size", sa.Integer(), nullable=False),
        sa.Column("uploaded_by", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.ForeignKeyConstraint(["expense_id"], ["expenses.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["uploaded_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("storage_path"),
    )
    op.create_index("ix_expense_receipts_clinic_id", "expense_receipts", ["clinic_id"])
    op.create_index(
        "idx_expense_receipts_clinic_expense", "expense_receipts", ["clinic_id", "expense_id"]
    )


def downgrade() -> None:
    op.drop_table("expense_receipts")
