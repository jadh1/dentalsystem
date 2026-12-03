"""core: organization role scope + organization_memberships (Phase 4 Batch 10, ADR 0048).

Adds **organization** as a second, orthogonal role scope alongside
clinic, inside the existing ``roles``/``permissions``/``role_permissions``
tables — never a second authorization engine (``rbac.py`` gains sibling
resolver functions, not a fork). ``roles`` gains ``scope`` (``'clinic'``
or ``'organization'``, default/backfilled ``'clinic'`` for every existing
row — zero behavior change) and ``organization_id`` (nullable FK,
``ON DELETE RESTRICT``, same "narrows, never widens" rationale as
``department_id``). The three new ``CHECK`` constraints keep the two
scopes from ever mixing on one row.

``uq_roles_clinic_name`` is replaced by ``uq_roles_scope_name`` (adds
``scope``/``organization_id`` to the uniqueness key) so a clinic-system
"admin" and the new organization-system "admin"-equivalent (``org_admin``)
never collide.

New table ``organization_memberships`` mirrors ``clinic_memberships``
structurally but is wholly independent — a user may hold one with zero
``ClinicMembership`` rows anywhere, the actual Model B motivating case.

**Backfill, not purely additive on its own:** the already-shipped
``GET /organization/billing-summary`` endpoint moves its auth gate from
a clinic permission check to ``require_org_permission`` in this same
release (see ``app/modules/reports/router.py``). Without a backfill,
every existing clinic admin — who could reach that endpoint today —
would regress to a 403 the moment this migration lands, since nobody
has an ``OrganizationMembership`` row yet. To keep today's behavior
equivalent, one ``org_admin`` ``OrganizationMembership`` is backfilled
per (organization, user) pair where that user is an active ``admin`` at
any clinic in that organization — same shape as migration 0011's own
"one Organization per existing Clinic" backfill.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "roles",
        sa.Column("scope", sa.String(length=20), nullable=False, server_default="clinic"),
    )
    op.add_column(
        "roles",
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_index(op.f("ix_roles_organization_id"), "roles", ["organization_id"])
    op.create_foreign_key(
        "fk_roles_organization_id_organizations",
        "roles",
        "organizations",
        ["organization_id"],
        ["id"],
        ondelete="RESTRICT",
    )

    op.drop_constraint("uq_roles_clinic_name", "roles", type_="unique")
    op.create_unique_constraint(
        "uq_roles_scope_name", "roles", ["scope", "clinic_id", "organization_id", "name"]
    )

    op.create_check_constraint(
        "ck_roles_scope_valid", "roles", "scope IN ('clinic', 'organization')"
    )
    op.create_check_constraint(
        "ck_roles_org_scope_excludes_clinic",
        "roles",
        "scope != 'organization' OR clinic_id IS NULL",
    )
    op.create_check_constraint(
        "ck_roles_org_scope_excludes_department",
        "roles",
        "scope != 'organization' OR department_id IS NULL",
    )
    op.create_check_constraint(
        "ck_roles_clinic_scope_excludes_organization",
        "roles",
        "scope = 'organization' OR organization_id IS NULL",
    )

    op.create_table(
        "organization_memberships",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("role_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
        sa.ForeignKeyConstraint(["role_id"], ["roles.id"]),
        sa.UniqueConstraint("organization_id", "user_id", name="uq_org_memberships_org_user"),
    )
    op.create_index("ix_organization_memberships_user_id", "organization_memberships", ["user_id"])
    op.create_index(
        "ix_organization_memberships_organization_id",
        "organization_memberships",
        ["organization_id"],
    )
    op.create_index("ix_organization_memberships_role_id", "organization_memberships", ["role_id"])

    # Seed the two organization-system roles directly (not via seed_rbac.py
    # — a migration must not import application code). Their permission
    # grants are reconciled by seed_rbac.py on next boot, same as every
    # other system role; this only needs their `roles` rows to exist so
    # the backfill below can reference org_admin's id.
    op.execute(
        """
        INSERT INTO roles (id, clinic_id, name, is_system, scope, organization_id, created_at, updated_at)
        VALUES
            (gen_random_uuid(), NULL, 'org_admin', true, 'organization', NULL, now(), now()),
            (gen_random_uuid(), NULL, 'org_reporting_viewer', true, 'organization', NULL, now(), now())
        """
    )

    # Backfill: one org_admin OrganizationMembership per (organization, user)
    # where that user is an active clinic admin somewhere in that
    # organization — keeps the already-shipped org billing report working
    # for everyone who could already reach it, now that its auth gate
    # moves to require_org_permission.
    op.execute(
        """
        INSERT INTO organization_memberships (id, user_id, organization_id, role_id, created_at, updated_at)
        SELECT DISTINCT
            gen_random_uuid(),
            cm.user_id,
            c.organization_id,
            (SELECT id FROM roles WHERE name = 'org_admin' AND scope = 'organization'),
            now(),
            now()
        FROM clinic_memberships cm
        JOIN clinics c ON c.id = cm.clinic_id
        JOIN users u ON u.id = cm.user_id
        WHERE cm.role = 'admin' AND u.is_active = true AND c.organization_id IS NOT NULL
        """
    )


def downgrade() -> None:
    op.drop_table("organization_memberships")

    op.execute("DELETE FROM roles WHERE scope = 'organization'")

    op.drop_constraint("ck_roles_clinic_scope_excludes_organization", "roles", type_="check")
    op.drop_constraint("ck_roles_org_scope_excludes_department", "roles", type_="check")
    op.drop_constraint("ck_roles_org_scope_excludes_clinic", "roles", type_="check")
    op.drop_constraint("ck_roles_scope_valid", "roles", type_="check")

    op.drop_constraint("uq_roles_scope_name", "roles", type_="unique")
    op.create_unique_constraint("uq_roles_clinic_name", "roles", ["clinic_id", "name"])

    op.drop_constraint("fk_roles_organization_id_organizations", "roles", type_="foreignkey")
    op.drop_index(op.f("ix_roles_organization_id"), table_name="roles")
    op.drop_column("roles", "organization_id")
    op.drop_column("roles", "scope")
