"""notifications: unassigned-inbox columns on communication_messages
(GitHub #119, DF-116).

An inbound WhatsApp/SMS reply from a phone number shared by more than one
patient (family members on one line) — or one that matches no patient at
all — must never be attributed to an arbitrary guess. This adds the
columns needed to land such a message as patient_id IS NULL and let a
human resolve it later: the ambiguous candidate list (if any), whether the
message body was an opt-out keyword (recorded at ingestion regardless of
resolution, applied to do_not_contact only once a real patient is known),
and who/when assigned it. Additive and nullable — zero behavior change for
every existing row.

Revision ID: notif_0023
Revises: notif_0022
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "notif_0023"
down_revision: str | None = "notif_0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "communication_messages",
        sa.Column("ambiguous_candidate_ids", JSONB(), nullable=True),
    )
    op.add_column(
        "communication_messages",
        sa.Column(
            "is_opt_out_keyword",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "communication_messages",
        sa.Column("assigned_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "communication_messages",
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_communication_messages_assigned_by_user_id",
        "communication_messages",
        "users",
        ["assigned_by_user_id"],
        ["id"],
    )
    op.create_index(
        "idx_communication_messages_unassigned",
        "communication_messages",
        ["clinic_id", "created_at"],
        postgresql_where=sa.text("direction = 'inbound' AND patient_id IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("idx_communication_messages_unassigned", table_name="communication_messages")
    op.drop_constraint(
        "fk_communication_messages_assigned_by_user_id",
        "communication_messages",
        type_="foreignkey",
    )
    op.drop_column("communication_messages", "assigned_at")
    op.drop_column("communication_messages", "assigned_by_user_id")
    op.drop_column("communication_messages", "is_opt_out_keyword")
    op.drop_column("communication_messages", "ambiguous_candidate_ids")
