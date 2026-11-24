"""True overlap + cross-clinic + NULL-cabinet booking-conflict guards.

Three confirmed defects in the old guard (``idx_appointment_slot``, a
partial unique index on ``(clinic_id, cabinet_id, professional_id,
start_time)``):

1. It only matched identical ``start_time`` — 09:00-10:00 and
   09:30-10:30 for the same professional/cabinet never collided.
2. Postgres treats ``NULL <> NULL``, so it never fired at all once
   ``cabinet_id`` is NULL — the common case since cabinet assignment is
   deferred by design (issue #51).
3. It keyed on ``clinic_id``, so a professional who belongs to two
   clinics could be double-booked at the same instant in both.

Fix: two Postgres ``EXCLUDE USING gist`` constraints (btree_gist
supplies the ``=`` operator class needed alongside the range ``&&``):

- ``excl_appointment_professional_overlap`` — keyed on ``professional_id``
  only (deliberately GLOBAL, no ``clinic_id``). This is what closes #1
  and #3 in the same constraint: true interval overlap, with no
  per-clinic scoping to dodge. Product decision + rationale in
  ``docs/adr/0043-cross-clinic-practitioner-conflict.md``.
- ``excl_appointment_cabinet_overlap`` — keyed on ``(clinic_id,
  cabinet_id)``, ``WHERE cabinet_id IS NOT NULL``. Rooms *are*
  clinic-specific physical resources, so this one stays per-clinic.
  Deferred-cabinet appointments (``cabinet_id IS NULL``) are
  deliberately exempt from this constraint — the professional-level
  one above is their real, NULL-independent guard (that's how #2
  actually gets closed: not by teaching this constraint to handle
  NULL, but by not needing it to).

Both constraints exempt terminal statuses (``cancelled``, ``completed``,
``no_show`` — see ``TERMINAL_APPOINTMENT_STATUSES`` in ``models.py``),
matching the exemption ``idx_appointment_slot`` already had as of
ag_0004: a finished visit shouldn't block a new booking at the same
nominal slot. (The task spec this migration was scoped from said
``status != 'cancelled'``; using the wider ag_0004 exemption instead is
a deliberate deviation — the narrower one would have resurrected the
exact bug ag_0004 fixed. See models.py's comment on
``TERMINAL_APPOINTMENT_STATUSES``.)

Also adds ``ck_appointment_end_after_start`` (defense-in-depth for the
new Pydantic validator in schemas.py) and drops ``idx_appointment_slot``
— fully redundant now: any two rows with the same ``start_time`` and
positive duration trivially overlap, so the GiST constraints catch
everything the old unique index did, plus true overlaps, plus
NULL-cabinet collisions, plus cross-clinic collisions.

Pre-migration safety check (issue spec item C): this is a dev/demo
database per the repo's CLAUDE.md, so pre-existing violations were
plausible (e.g. seed data). Queried both new constraints' shapes by
hand against the live dev DB before writing this file — zero rows
would violate either, and zero rows have ``end_time <= start_time``.
No backfill/cleanup step was needed. If a future environment *does*
have violations, this migration will fail loudly with
``ExclusionViolationError`` / a check-constraint violation rather than
silently corrupting data — surface and fix the offending rows by hand
before retrying, don't delete clinic data silently.

Revision ID: ag_0007
Revises: ag_0006
Create Date: 2026-11-24

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "ag_0007"
down_revision: str | None = "ag_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ACTIVE_STATUS_WHERE = "status NOT IN ('cancelled', 'completed', 'no_show')"


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")

    op.drop_index("idx_appointment_slot", table_name="appointments")

    op.execute(
        """
        ALTER TABLE appointments
        ADD CONSTRAINT ck_appointment_end_after_start
        CHECK (end_time > start_time)
        """
    )

    op.execute(
        f"""
        ALTER TABLE appointments
        ADD CONSTRAINT excl_appointment_professional_overlap
        EXCLUDE USING gist (
            professional_id WITH =,
            tstzrange(start_time, end_time, '[)') WITH &&
        )
        WHERE ({_ACTIVE_STATUS_WHERE})
        """
    )

    op.execute(
        f"""
        ALTER TABLE appointments
        ADD CONSTRAINT excl_appointment_cabinet_overlap
        EXCLUDE USING gist (
            clinic_id WITH =,
            cabinet_id WITH =,
            tstzrange(start_time, end_time, '[)') WITH &&
        )
        WHERE ({_ACTIVE_STATUS_WHERE} AND cabinet_id IS NOT NULL)
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE appointments DROP CONSTRAINT excl_appointment_cabinet_overlap")
    op.execute("ALTER TABLE appointments DROP CONSTRAINT excl_appointment_professional_overlap")
    op.execute("ALTER TABLE appointments DROP CONSTRAINT ck_appointment_end_after_start")

    op.create_index(
        "idx_appointment_slot",
        "appointments",
        ["clinic_id", "cabinet_id", "professional_id", "start_time"],
        unique=True,
        postgresql_where=sa.text(_ACTIVE_STATUS_WHERE),
    )
