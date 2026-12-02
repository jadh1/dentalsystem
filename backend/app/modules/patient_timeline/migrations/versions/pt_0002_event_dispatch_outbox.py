"""patient_timeline: durable event-dispatch outbox (B15).

Revised Phase 3 (B15): the timeline's 38 event handlers ran purely
in-memory/inline off the synchronous event bus — a process crash, an
own-session commit failure, or any future redelivery had no record and
no retry. This introduces an outbox-shaped durable-dispatch mode for
this module specifically (the stated B15 target, 41 of the system's
own-session handlers): every handler now enqueues a row here instead of
inserting directly; a scheduled sweep (``FOR UPDATE SKIP LOCKED``,
per-row commit — mirrors ``notifications.dispatch_outbox``) applies each
row to ``patient_timeline``.

``patient_timeline.source_outbox_id`` + its partial unique index give
the apply step natural, universal idempotency: re-applying the same
outbox row (e.g. after a crash between insert and marking the row done)
is a no-op (``ON CONFLICT DO NOTHING``), with no need for a per-event
``(event_type, source_id)`` dedup key — the per-handler audit
(``RECONCILIATION_PROGRESS_LEDGER.md`` §6.26) already established that
such a blanket key would be actively wrong for several handlers
(``on_medical_updated`` most severely).

Revision ID: pt_0002
Revises: pt_0001
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "pt_0002"
down_revision: str | None = "pt_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _refuse_if_pending_rows(conn) -> None:
    """The actual guard (B15-dep.rollback), factored out so it is
    directly unit-testable against a plain stand-in connection.

    ``patient_timeline`` has no ``branch_labels`` (same legacy shape as
    the ``clinical`` module, CLAUDE.md) — it chains onto the shared
    linear history rather than its own Alembic branch. That means a
    bare ``alembic downgrade pt_0001`` doesn't downgrade this module in
    isolation: it walks every current head back toward a state
    consistent with ``pt_0001``, which — in this repo, today — hits the
    pre-existing, unrelated, already-tracked ``tp_0004`` one-way wall
    (``ONE_WAY_REVISIONS`` in ``tests/test_alembic_roundtrip.py``) long
    before it would ever reach this guard. That wall is a separate,
    already-documented finding, not something B15 introduces or should
    fix. Testing this guard's actual logic therefore has to happen at
    this function's level, not via a full end-to-end CLI downgrade —
    see ``tests/test_patient_timeline_outbox_rollback.py``.
    """
    pending = conn.execute(
        sa.text("SELECT count(*) FROM patient_timeline_outbox WHERE status = 'pending'")
    ).scalar()
    if pending:
        raise RuntimeError(
            f"Refusing to downgrade pt_0002: {pending} pending "
            "patient_timeline_outbox row(s) would be silently dropped. "
            "Drain them first (see downgrade()'s own docstring), then "
            "retry the downgrade."
        )


def upgrade() -> None:
    op.create_table(
        "patient_timeline_outbox",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("clinic_id", sa.UUID(), nullable=False),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_timeline_outbox_status_created",
        "patient_timeline_outbox",
        ["status", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_patient_timeline_outbox_clinic_id"),
        "patient_timeline_outbox",
        ["clinic_id"],
        unique=False,
    )
    op.add_column("patient_timeline", sa.Column("source_outbox_id", sa.UUID(), nullable=True))
    op.create_index(
        "ux_timeline_source_outbox_id",
        "patient_timeline",
        ["source_outbox_id"],
        unique=True,
        postgresql_where=sa.text("source_outbox_id IS NOT NULL"),
    )


def downgrade() -> None:
    """Refuse to drop pending rows silently (B15-dep.rollback).

    A pending/failed-but-retryable row is the only record that its
    upstream event ever happened — the publisher already returned, and
    nothing will fire that event again. Drain before downgrading:

        docker compose exec backend python -c "
        import asyncio
        from app.database import async_session_maker
        from app.modules.patient_timeline.service import TimelineService
        async def drain():
            async with async_session_maker() as db:
                while await TimelineService.process_outbox(db):
                    pass
        asyncio.run(drain())
        "

    then retry the downgrade. This never auto-drains on your behalf —
    an operator decides whether draining or exporting-then-discarding is
    correct for the situation.
    """
    _refuse_if_pending_rows(op.get_bind())
    op.drop_index("ux_timeline_source_outbox_id", table_name="patient_timeline")
    op.drop_column("patient_timeline", "source_outbox_id")
    op.drop_index(
        op.f("ix_patient_timeline_outbox_clinic_id"), table_name="patient_timeline_outbox"
    )
    op.drop_index("idx_timeline_outbox_status_created", table_name="patient_timeline_outbox")
    op.drop_table("patient_timeline_outbox")
