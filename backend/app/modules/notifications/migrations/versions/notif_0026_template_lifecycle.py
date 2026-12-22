"""notifications: template draft/published/archived lifecycle + version
history + custom-template variable schema + manual-use mapping (GitHub
#155).

``status`` defaults to "published" (both model and server) so every
pre-#155 row — and every pre-#155 caller that never knew this column
existed — keeps behaving exactly as before: an override is live the
moment it's created. Only the NEW "New"/"Duplicate" actions explicitly
request "draft".

Revision ID: notif_0026
Revises: notif_0025
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "notif_0026"
down_revision: str | None = "notif_0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "notification_templates",
        sa.Column("status", sa.String(length=20), nullable=False, server_default="published"),
    )
    op.add_column(
        "notification_templates",
        sa.Column("required_variables", postgresql.JSONB(), nullable=True),
    )
    op.add_column(
        "notification_templates",
        sa.Column("trigger_event", sa.String(length=100), nullable=True),
    )
    op.create_check_constraint(
        "ck_notification_template_status",
        "notification_templates",
        "status IN ('draft', 'published', 'archived')",
    )

    op.create_table(
        "notification_template_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "template_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("notification_templates.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("subject", sa.String(length=255), nullable=True),
        sa.Column("body_html", sa.Text(), nullable=True),
        sa.Column("body_text", sa.Text(), nullable=True),
        sa.Column("description", sa.String(length=500), nullable=True),
        sa.Column("required_variables", postgresql.JSONB(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "created_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
    )
    op.create_index(
        "idx_notification_template_versions_template",
        "notification_template_versions",
        ["template_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "idx_notification_template_versions_template", table_name="notification_template_versions"
    )
    op.drop_table("notification_template_versions")
    op.drop_constraint("ck_notification_template_status", "notification_templates", type_="check")
    op.drop_column("notification_templates", "trigger_event")
    op.drop_column("notification_templates", "required_variables")
    op.drop_column("notification_templates", "status")
