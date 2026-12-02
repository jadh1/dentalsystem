"""core: optional department scope on custom roles (Phase 4 Batch 6, ADR 0046).

Adds ``roles.department_id`` — a nullable FK to ``departments.id`` that
narrows a *custom* role's scope to one department within its own clinic.
``NULL`` (every existing row today) means clinic-wide, unchanged. The
permission resolver (``rbac.py``) is untouched by this migration; see
ADR 0046 for why.

``ON DELETE RESTRICT`` (not ``SET NULL``, unlike
``clinic_memberships.department_id``): a department can't be deleted
while a role still scopes to it, because ``SET NULL`` here would
silently *widen* a department-scoped role to clinic-wide. A ``CHECK``
enforces that only a custom role (``clinic_id IS NOT NULL``) may be
department-scoped — a system role never can be.

Purely additive: every existing role gets ``department_id = NULL``
(clinic-wide), zero behavior change.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "roles",
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_index(op.f("ix_roles_department_id"), "roles", ["department_id"])
    op.create_foreign_key(
        "fk_roles_department_id_departments",
        "roles",
        "departments",
        ["department_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        "ck_roles_department_requires_custom",
        "roles",
        "department_id IS NULL OR clinic_id IS NOT NULL",
    )


def downgrade() -> None:
    op.drop_constraint("ck_roles_department_requires_custom", "roles", type_="check")
    op.drop_constraint("fk_roles_department_id_departments", "roles", type_="foreignkey")
    op.drop_index(op.f("ix_roles_department_id"), table_name="roles")
    op.drop_column("roles", "department_id")
