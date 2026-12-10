"""core: platform role scope + platform_memberships/platform_audit_logs/
platform_settings (platform administration foundation, 2026-12-10, ADR 0049).

Adds **platform** as a third, orthogonal role scope alongside clinic and
organization — extending ADR 0048's own precedent a second time, never a
new authorization engine. ``ck_roles_scope_valid`` widens to accept
``'platform'``, and three new ``CHECK`` constraints (same shape as the
organization-scope ones migration 0014 added) keep a platform-scoped row
from ever mixing with ``clinic_id``/``department_id``/``organization_id``.

Unlike the organization scope, there is no non-system platform row, ever
(there is exactly one platform) — so only the two seeded rows
(``platform_owner``, ``platform_admin``) will ever have ``scope='platform'``.

New tables:

- ``platform_memberships`` — one row per platform administrator. No
  tenant FK at all (``user_id`` unique — a user either administers the
  platform or doesn't, never two platform roles at once).
- ``platform_audit_logs`` — append-only record of every platform
  administrative action (actor, action, optional target organization,
  JSONB details).
- ``platform_settings`` — generic platform-wide key/value configuration,
  read fresh on every check (no caching). No row seeded by this
  migration — the first consumer (the WhatsApp quota default) seeds its
  own row when that stage ships, so this migration stays scoped to the
  RBAC foundation alone.

Purely additive — no existing row's ``scope``/``clinic_id``/
``department_id``/``organization_id`` changes, matching ADR 0048's own
migration posture (0014) exactly.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("ck_roles_scope_valid", "roles", type_="check")
    op.create_check_constraint(
        "ck_roles_scope_valid", "roles", "scope IN ('clinic', 'organization', 'platform')"
    )
    op.create_check_constraint(
        "ck_roles_platform_scope_excludes_clinic",
        "roles",
        "scope != 'platform' OR clinic_id IS NULL",
    )
    op.create_check_constraint(
        "ck_roles_platform_scope_excludes_department",
        "roles",
        "scope != 'platform' OR department_id IS NULL",
    )
    op.create_check_constraint(
        "ck_roles_platform_scope_excludes_organization",
        "roles",
        "scope != 'platform' OR organization_id IS NULL",
    )

    op.create_table(
        "platform_memberships",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("role_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["role_id"], ["roles.id"]),
        sa.UniqueConstraint("user_id", name="uq_platform_memberships_user_id"),
    )
    op.create_index("ix_platform_memberships_user_id", "platform_memberships", ["user_id"])
    op.create_index("ix_platform_memberships_role_id", "platform_memberships", ["role_id"])

    op.create_table(
        "platform_audit_logs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("action", sa.String(length=100), nullable=False),
        sa.Column("target_organization_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["target_organization_id"], ["organizations.id"]),
    )
    op.create_index(
        "ix_platform_audit_logs_actor_user_id", "platform_audit_logs", ["actor_user_id"]
    )
    op.create_index("ix_platform_audit_logs_action", "platform_audit_logs", ["action"])
    op.create_index(
        "ix_platform_audit_logs_target_organization_id",
        "platform_audit_logs",
        ["target_organization_id"],
    )

    op.create_table(
        "platform_settings",
        sa.Column("key", sa.String(length=100), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("updated_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("key"),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"]),
    )

    # Seed the two platform-system roles directly (not via seed_rbac.py —
    # a migration must not import application code), same approach
    # migration 0014 used for the two organization-system roles. Their
    # permission grants are reconciled by seed_rbac.py on next boot, same
    # as every other system role.
    op.execute(
        """
        INSERT INTO roles (id, clinic_id, name, is_system, scope, organization_id, created_at, updated_at)
        VALUES
            (gen_random_uuid(), NULL, 'platform_owner', true, 'platform', NULL, now(), now()),
            (gen_random_uuid(), NULL, 'platform_admin', true, 'platform', NULL, now(), now())
        """
    )


def downgrade() -> None:
    op.drop_table("platform_settings")
    op.drop_table("platform_audit_logs")
    op.drop_table("platform_memberships")

    op.execute("DELETE FROM roles WHERE scope = 'platform'")

    op.drop_constraint("ck_roles_platform_scope_excludes_organization", "roles", type_="check")
    op.drop_constraint("ck_roles_platform_scope_excludes_department", "roles", type_="check")
    op.drop_constraint("ck_roles_platform_scope_excludes_clinic", "roles", type_="check")
    op.drop_constraint("ck_roles_scope_valid", "roles", type_="check")
    op.create_check_constraint(
        "ck_roles_scope_valid", "roles", "scope IN ('clinic', 'organization')"
    )
