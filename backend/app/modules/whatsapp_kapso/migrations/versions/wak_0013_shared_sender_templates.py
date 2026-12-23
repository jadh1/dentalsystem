"""whatsapp_kapso module — shared platform-number template cache (GitHub
#389 reconciliation, 2026-12-23).

Platform-number-scoped sibling of ``whatsapp_kapso_templates``
(clinic-scoped). See ``WhatsappSharedSenderTemplate``'s own docstring in
``models.py`` for why this corrects the earlier "template-kind sends are
refused" design: the real prerequisite is per-WABA template approval, not
anything about disclosure content, which the existing registry's
``clinic_name`` parameter already satisfies at send time with no new body
text needed.

Revision ID: wak_0013
Revises: wak_0012
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "wak_0013"
down_revision: str | None = "wak_0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "whatsapp_shared_sender_templates",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("platform_number_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("language", sa.String(10), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("category", sa.String(50), nullable=True),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("provider_template_id", sa.String(64), nullable=True),
        sa.Column("rejection_reason", sa.Text(), nullable=True),
        sa.Column("registry_notification_type", sa.String(100), nullable=True),
        sa.Column("registry_version", sa.Integer(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["platform_number_id"], ["whatsapp_kapso_platform_numbers.id"]),
        sa.UniqueConstraint(
            "platform_number_id", "name", "language", name="uq_whatsapp_shared_sender_template"
        ),
    )
    op.create_index(
        "idx_whatsapp_shared_sender_templates_platform_number",
        "whatsapp_shared_sender_templates",
        ["platform_number_id"],
    )


def downgrade() -> None:
    op.drop_table("whatsapp_shared_sender_templates")
