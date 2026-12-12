"""core: add the missing server-side defaults for organizations.timezone/
date_format/time_format (comprehensive system audit finding).

Migration 0018 added these three columns and enforced NOT NULL after a
one-time backfill, but never set a database-level ``server_default`` —
only the ``Organization`` model declares one
(``server_default="Asia/Beirut"`` etc. in ``app/core/auth/models.py``).
Model and schema disagreed: SQLAlchemy's ORM insert path omits a
column with only a declared ``server_default`` from the INSERT's
VALUES list and reads it back via ``RETURNING``, trusting the
database to actually supply the value — which it never did, so any
INSERT that didn't explicitly set these three columns (e.g.
``seed_demo.py``'s plain ``Organization(id=..., name=...)``) hit a
NOT NULL violation.

Purely additive at the database level — sets a default for future
rows; already-populated rows (backfilled by 0018) are untouched.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DEFAULT_TIMEZONE = "Asia/Beirut"
_DEFAULT_DATE_FORMAT = "DD/MM/YYYY"
_DEFAULT_TIME_FORMAT = "12h"


def upgrade() -> None:
    op.alter_column(
        "organizations", "timezone", server_default=sa.text(f"'{_DEFAULT_TIMEZONE}'")
    )
    op.alter_column(
        "organizations", "date_format", server_default=sa.text(f"'{_DEFAULT_DATE_FORMAT}'")
    )
    op.alter_column(
        "organizations", "time_format", server_default=sa.text(f"'{_DEFAULT_TIME_FORMAT}'")
    )


def downgrade() -> None:
    op.alter_column("organizations", "timezone", server_default=None)
    op.alter_column("organizations", "date_format", server_default=None)
    op.alter_column("organizations", "time_format", server_default=None)
