"""migration_import — rename dentisflow_table/dentisflow_id to dentisflow_table/dentisflow_id.

Metadata-only rename (ALTER TABLE ... RENAME COLUMN): rewrites zero row
data. Neither column participates in this table's UniqueConstraint
(clinic_id/source_system/entity_type/source_canonical_uuid) or its Index
(clinic_id/entity_type), and no ForeignKey references either column, so
there is nothing else to touch at the schema level.

A short lock_timeout is set before the ALTER so a stray session still
holding a lock on this table (a lingering debug session, an
incompletely-stopped backend) produces a fast, visible failure instead
of hanging indefinitely under Postgres's default (no timeout).

Revision ID: mig_0005
Revises: mig_0004
Create Date: 2026-11-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "mig_0005"
down_revision: str | None = "mig_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET lock_timeout = '5s'")
    op.alter_column(
        "migration_import_entity_mappings",
        "dentisflow_table",
        new_column_name="dentisflow_table",
    )
    op.alter_column(
        "migration_import_entity_mappings",
        "dentisflow_id",
        new_column_name="dentisflow_id",
    )


def downgrade() -> None:
    op.execute("SET lock_timeout = '5s'")
    op.alter_column(
        "migration_import_entity_mappings",
        "dentisflow_table",
        new_column_name="dentisflow_table",
    )
    op.alter_column(
        "migration_import_entity_mappings",
        "dentisflow_id",
        new_column_name="dentisflow_id",
    )
