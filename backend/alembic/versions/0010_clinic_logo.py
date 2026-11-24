"""core — add clinics.logo column.

Clinic-level logo, settable from the first-run setup wizard or
Settings -> Clinic info. Stored as a base64 data URL string (same
convention the documents module's per-document letterhead override
already uses for its own `logo` field) rather than a file path — no
bytes ever touch disk/S3 for this. The documents module falls back to
this value when a document type has no letterhead override of its own.

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-24
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "clinics",
        sa.Column("logo", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("clinics", "logo")
