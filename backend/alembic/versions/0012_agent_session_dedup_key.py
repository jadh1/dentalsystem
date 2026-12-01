"""core: dedicated, globally-unique dedup_key column on agent_sessions.

A2-dep.copilot (Phase 1 reconciliation, scope-corrected): the copilot
morning digest buried its dedup key in ``session_metadata`` (JSONB),
checked via a plain SELECT before creating the session — a TOCTOU race
that let two concurrent scheduler ticks both pass the check before
either committed, running the digest's tool/LLM calls twice (not just
creating two session rows). A dedicated column with a real unique
constraint lets the caller attempt the claim as a single atomic INSERT
and catch the IntegrityError on a genuine double-fire.

Backfills the new column from any existing ``session_metadata ->>
'dedup_key'`` value so no history is lost, then adds the unique
constraint — safe because every row written by the one caller that ever
set this key (``copilot/tasks.py``) already enforced it indirectly via
the (unindexed) SELECT-then-create check, so no real duplicate values
are expected to exist; if one somehow does, this migration fails loud
instead of silently violating the new invariant.

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "agent_sessions",
        sa.Column("dedup_key", sa.String(length=200), nullable=True),
    )
    op.execute(
        sa.text(
            "UPDATE agent_sessions SET dedup_key = session_metadata ->> 'dedup_key' "
            "WHERE session_metadata ->> 'dedup_key' IS NOT NULL"
        )
    )
    op.create_unique_constraint("uq_agent_sessions_dedup_key", "agent_sessions", ["dedup_key"])


def downgrade() -> None:
    op.drop_constraint("uq_agent_sessions_dedup_key", "agent_sessions", type_="unique")
    op.drop_column("agent_sessions", "dedup_key")
