"""Add ``appointments.revision`` (GitHub #88/#89, DF-87/DF-88).

A monotonic counter incremented exactly once per genuine reschedule
(a real ``start_time`` change, not a field-only edit) — the single
shared identity notifications needs for two distinct, previously
broken things:

- The appointment-reminder ``dedup_key`` (notifications/tasks.py) used
  to be keyed on the raw ``start_time``, so moving an appointment
  A -> B -> back to A reused the exact key A already had (from before
  the first move), permanently blocking a fresh reminder for the
  returned-to slot. Keying on ``revision`` instead gives every distinct
  scheduling decision its own key, even when the destination slot was
  used before.
- The ICS ``SEQUENCE`` on calendar invites (RFC 5545 §3.8.7.4) must
  strictly increase on every real change to a previously-sent event.
  The reschedule-notification email hardcoded ``sequence=1`` (wrong
  after a second reschedule) and the reminder email never passed a
  sequence at all (defaulting to 0, wrong after any reschedule).

Additive, non-nullable with a ``0`` default — every existing
appointment (never rescheduled under the old code) starts at its
correct value with no backfill needed.

Revision ID: ag_0008
Revises: ag_0007
Create Date: 2026-12-19
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "ag_0008"
down_revision: str | None = "ag_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "appointments",
        sa.Column("revision", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("appointments", "revision")
