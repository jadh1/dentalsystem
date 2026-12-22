"""treasury: account_id FK CASCADE -> RESTRICT (GitHub #194).

``delete_account`` counted entries, then deleted the account in two
separate statements with no lock in between — a transfer/correction
posted against the same account between the count and the DELETE
could have its entry silently wiped by the CASCADE, orphaning the
other leg of a transfer pair. RESTRICT turns that race into a clean
IntegrityError (translated to the existing 409) instead of silent
data loss: Postgres itself refuses the DELETE if any entry still
references the account at the moment of the DELETE statement, closing
the TOCTOU window regardless of application-level timing.

Revision ID: tre_0004
Revises: tre_0003
Create Date: 2026-12-22
"""

from collections.abc import Sequence

from alembic import op

revision: str = "tre_0004"
down_revision: str | None = "tre_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(
        "treasury_entries_account_id_fkey", "treasury_entries", type_="foreignkey"
    )
    op.create_foreign_key(
        "treasury_entries_account_id_fkey",
        "treasury_entries",
        "treasury_accounts",
        ["account_id"],
        ["id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    op.drop_constraint(
        "treasury_entries_account_id_fkey", "treasury_entries", type_="foreignkey"
    )
    op.create_foreign_key(
        "treasury_entries_account_id_fkey",
        "treasury_entries",
        "treasury_accounts",
        ["account_id"],
        ["id"],
        ondelete="CASCADE",
    )
