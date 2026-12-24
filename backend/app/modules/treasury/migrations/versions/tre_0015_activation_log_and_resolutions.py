"""treasury: ``TreasuryModuleActivation`` + ``ReconciliationResolution``
(financial architecture program, F6, Task 28).

The plan's own text names this migration ``tre_0011_activation_log_and
_resolutions.py`` — stale, predating the renumbering every later task's
own migration (`tre_0011` through `tre_0014`) already went through;
`tre_0011` is `payment_out` (Task 13). The real next revision is
`tre_0015`.

``treasury_module_activations`` is a real, queryable activation-cutoff
log (``ReconciliationService.plan_activation``'s own "gap-scoped
unposted item" detection needs real rows to scope against, not a
documented concept) — one row per clinic per activation period.
``install()``/``uninstall()`` (``__init__.py``) write it: every install
opens a new row per existing clinic; every uninstall closes every
currently-open row. No FK on ``clinic_id`` isn't right here — unlike
``source_type``/``source_id`` elsewhere in this module,
``clinics.id`` is a CORE table every module may reference, so this one
genuinely is a real FK.

``treasury_reconciliation_resolutions`` records a human's decision
about one gap-scoped reconciliation item. ``marked_already_settled``
has zero financial effect by construction — no `TreasuryEntry` is ever
created from this table alone; it only proves the gap was reviewed.
``idempotency_key`` is globally UNIQUE (not per-clinic-partial) since a
resolution always targets one already-clinic-scoped item.

Revision ID: tre_0015
Revises: tre_0014
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "tre_0015"
down_revision: str | None = "tre_0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "treasury_module_activations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("clinic_id", sa.UUID(), nullable=False),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deactivated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_treasury_module_activations_clinic_id",
        "treasury_module_activations",
        ["clinic_id"],
    )
    # Partial index: at most one OPEN activation period per clinic at a
    # time — the invariant uninstall/install's own bookkeeping depends
    # on ("the currently open row" must be unambiguous).
    op.create_index(
        "uq_treasury_module_activations_one_open_per_clinic",
        "treasury_module_activations",
        ["clinic_id"],
        unique=True,
        postgresql_where=sa.text("deactivated_at IS NULL"),
    )

    op.create_table(
        "treasury_reconciliation_resolutions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("clinic_id", sa.UUID(), nullable=False),
        sa.Column("item_type", sa.String(length=20), nullable=False),
        sa.Column("item_id", sa.UUID(), nullable=False),
        sa.Column("resolution_type", sa.String(length=30), nullable=False),
        sa.Column("resolved_by", sa.UUID(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.ForeignKeyConstraint(["resolved_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
        sa.CheckConstraint(
            "item_type IN ('account_currency', 'unposted_payment', 'unposted_expense', "
            "'unposted_refund')",
            name="ck_treasury_reconciliation_resolutions_item_type",
        ),
        sa.CheckConstraint(
            "resolution_type IN ('confirmed_currency', 'marked_already_settled', "
            "'flagged_unresolvable')",
            name="ck_treasury_reconciliation_resolutions_resolution_type",
        ),
        sa.CheckConstraint("reason != ''", name="ck_treasury_reconciliation_resolutions_reason"),
    )
    op.create_index(
        "ix_treasury_reconciliation_resolutions_clinic_id",
        "treasury_reconciliation_resolutions",
        ["clinic_id"],
    )
    op.create_index(
        "idx_treasury_reconciliation_resolutions_item",
        "treasury_reconciliation_resolutions",
        ["clinic_id", "item_type", "item_id"],
    )


def downgrade() -> None:
    op.drop_table("treasury_reconciliation_resolutions")
    op.drop_table("treasury_module_activations")
