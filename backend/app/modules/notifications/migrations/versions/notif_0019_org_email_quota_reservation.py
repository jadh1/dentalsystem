"""notifications: idempotent organization email quota reservation
(SUB-J task 6).

``organization_email_quota_reservations`` — primary key is the outbox
message's own id, so a second reservation attempt for the same message
(an outbox retry) is a plain IntegrityError on insert, not a second
counter increment. Purely additive.

Revision ID: notif_0019
Revises: notif_0018
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "notif_0019"
down_revision: str | None = "notif_0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "organization_email_quota_reservations",
        sa.Column("communication_message_id", sa.UUID(), nullable=False),
        sa.Column("organization_id", sa.UUID(), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("communication_message_id"),
        sa.ForeignKeyConstraint(["communication_message_id"], ["communication_messages.id"]),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
    )
    op.create_index(
        "ix_organization_email_quota_reservations_organization_id",
        "organization_email_quota_reservations",
        ["organization_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_organization_email_quota_reservations_organization_id",
        table_name="organization_email_quota_reservations",
    )
    op.drop_table("organization_email_quota_reservations")
