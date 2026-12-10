"""notifications: email_suppressions table (SUB-A task 2).

Provider-scoped email suppression list, unique on (provider,
email_address), email_address always normalized (lower-cased) before
write — see EmailSuppression's own docstring in models.py.

Revision ID: notif_0016
Revises: notif_0015
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "notif_0016"
down_revision: str | None = "notif_0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "email_suppressions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("clinic_id", sa.UUID(), nullable=True),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("email_address", sa.String(length=255), nullable=False),
        sa.Column("reason", sa.String(length=20), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_unique_constraint(
        "uq_email_suppressions_provider_email",
        "email_suppressions",
        ["provider", "email_address"],
    )
    op.create_index(
        "ix_email_suppressions_email_address",
        "email_suppressions",
        ["email_address"],
    )


def downgrade() -> None:
    op.drop_table("email_suppressions")
