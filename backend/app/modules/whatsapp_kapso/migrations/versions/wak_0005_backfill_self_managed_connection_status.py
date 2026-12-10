"""whatsapp_kapso: backfill connection_status for pre-existing self-managed rows.

``upsert_settings`` (``PUT /settings``) never actually set
``connection_status`` despite the model's own documented contract ("a
self-managed clinic goes straight from unconfigured to connected once
PUT /settings is called with valid values") — every self-managed row's
``connection_status`` sat at its 'unconfigured' default forever, even
while the clinic was actively configured and sending. Fixed at the
source in ``service.py``; this is the one-time data backfill for rows
written before that fix existed. Centrally-managed rows are untouched —
their ``connection_status`` is exclusively driven by the platform
webhook and was already correct.

Additive/corrective data-only change — no schema change, no new table.

Revision ID: wak_0005
Revises: wak_0004
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "wak_0005"
down_revision: str | None = "wak_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Exposed as a constant (imported directly by
#: tests/modules/whatsapp_kapso/test_readiness.py) so the regression test
#: proves the migration's own real SQL, not a hand-copied approximation
#: of it that could silently drift from what actually ran.
BACKFILL_SQL = """
    UPDATE whatsapp_kapso_settings
    SET connection_status = 'connected'
    WHERE api_key_encrypted IS NOT NULL
      AND kapso_customer_id IS NULL
      AND phone_number_id IS NOT NULL
      AND connection_status = 'unconfigured'
"""


def upgrade() -> None:
    op.execute(sa.text(BACKFILL_SQL))


def downgrade() -> None:
    # Not reversible: a row this backfill touched is indistinguishable
    # from one that reached 'connected' through a normal, independent
    # PUT /settings call afterward — there is nothing to safely revert to.
    pass
