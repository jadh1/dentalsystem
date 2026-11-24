"""copilot module — per-clinic LLM API key override.

A clinic can now paste its own provider API key instead of relying on
the deployment-wide env var, same pattern as whatsapp_kapso/sms_gateway.
Fernet-encrypted at rest (``app.core.email.encryption``), never returned
by the API — only a ``has_api_key`` boolean.

Revision ID: cop_0006
Revises: cop_0005
Create Date: 2026-11-24
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "cop_0006"
down_revision: str | None = "cop_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "copilot_settings",
        sa.Column("api_key_encrypted", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("copilot_settings", "api_key_encrypted")
