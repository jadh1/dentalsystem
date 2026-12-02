"""migration_import — rename dentalpin_table/dentalpin_id to dentisflow_table/dentisflow_id.

Metadata-only rename (ALTER TABLE ... RENAME COLUMN): rewrites zero row
data. Neither column participates in this table's UniqueConstraint
(clinic_id/source_system/entity_type/source_canonical_uuid) or its Index
(clinic_id/entity_type), and no ForeignKey references either column, so
there is nothing else to touch at the schema level.

A short lock_timeout is set before the ALTER so a stray session still
holding a lock on this table (a lingering debug session, an
incompletely-stopped backend) produces a fast, visible failure instead
of hanging indefinitely under Postgres's default (no timeout).

Corrected (MIGIMP-dep.mig0005): this revision originally renamed
dentisflow_table -> dentisflow_table (same name on both sides) because
the DentalPin->Dentisflow rebrand's blanket text substitution rewrote
this file's own "old name" literal alongside every other occurrence in
the tree, destroying the rename it was meant to perform. mig_0001 itself
already creates the columns as dentisflow_table/dentisflow_id today, so
on every database that has only ever run mig_0001 post-rebrand, there is
nothing to rename. The one real-world case this previously silently
failed to handle: any database where mig_0001 was applied *before* the
rebrand (when it still created dentalpin_table/dentalpin_id) and was
never recreated afterward -- a real possibility on this project's own
history, since mig_0001 shipped in the squashed "Initial commit" under
the old names and the rebrand only rewrote the column name *inside the
migration file's source*, which has no effect on a database that already
ran it under the old name.

Made idempotent and safe for every known starting state, rather than
assuming which one applies: each direction checks the table's *actual*
current column names via the inspector before acting, and does nothing
if the target of the rename is not present. This is intentionally not a
blind, unconditional ALTER in either direction.

Revision ID: mig_0005
Revises: mig_0004
Create Date: 2026-11-26
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "mig_0005"
down_revision: str | None = "mig_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "migration_import_entity_mappings"


def _rename_if_present(old_name: str, new_name: str) -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {c["name"] for c in inspector.get_columns(_TABLE)}
    if old_name in columns and new_name not in columns:
        op.alter_column(_TABLE, old_name, new_column_name=new_name)
    # Otherwise: already renamed (or never had the old name) -- nothing
    # to do. Never raises merely because the rename was already applied.


def upgrade() -> None:
    op.execute("SET lock_timeout = '5s'")
    _rename_if_present("dentalpin_table", "dentisflow_table")
    _rename_if_present("dentalpin_id", "dentisflow_id")


def downgrade() -> None:
    op.execute("SET lock_timeout = '5s'")
    _rename_if_present("dentisflow_table", "dentalpin_table")
    _rename_if_present("dentisflow_id", "dentalpin_id")
