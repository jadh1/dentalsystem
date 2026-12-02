"""notifications: staff (user-keyed) push subscriptions (B35a-dep.multichannel).

The Push half of B35a: ``notification_push_subscriptions.patient_id``
was ``NOT NULL`` with no staff equivalent at all — unlike WhatsApp/SMS
(fixed earlier this phase via a resolver-level fallback), a push
subscription genuinely needs its own row (the endpoint + keys), so
there is no way to serve a staff recipient without new state. Rather
than a parallel table, ``patient_id`` becomes nullable and a new
nullable ``user_id`` (FK ``users.id``) is added to the same table, with
a ``CHECK`` enforcing exactly one of the two is ever set — same table,
same fan-out/pruning logic, same unique-by-``(clinic_id, endpoint)``
upsert shape ``PushSubscriptionService.subscribe`` already has; only
``subscribe_staff`` differs in which parent it validates against.

Also adds ``communication_messages.recipient_user_id`` (nullable): a
staff send's ``to_address`` (e.g. an email) is not enough to resolve
which push subscriptions to fan out to the way ``patient_id`` already
does for a patient send — push genuinely needs the subscriber's id.

Revision ID: notif_0010
Revises: notif_0009
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "notif_0010"
down_revision: str | None = "notif_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "notification_push_subscriptions", "patient_id", existing_type=sa.UUID(), nullable=True
    )
    op.add_column("notification_push_subscriptions", sa.Column("user_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        "fk_push_subscriptions_user_id",
        "notification_push_subscriptions",
        "users",
        ["user_id"],
        ["id"],
    )
    op.create_index(
        "ix_push_subscriptions_clinic_user",
        "notification_push_subscriptions",
        ["clinic_id", "user_id"],
    )
    op.create_check_constraint(
        "ck_push_subscriptions_patient_xor_user",
        "notification_push_subscriptions",
        "(patient_id IS NOT NULL) != (user_id IS NOT NULL)",
    )
    op.add_column(
        "communication_messages", sa.Column("recipient_user_id", sa.UUID(), nullable=True)
    )
    op.create_foreign_key(
        "fk_communication_messages_recipient_user_id",
        "communication_messages",
        "users",
        ["recipient_user_id"],
        ["id"],
    )
    op.create_index(
        "ix_communication_messages_recipient_user_id",
        "communication_messages",
        ["recipient_user_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_communication_messages_recipient_user_id", table_name="communication_messages"
    )
    op.drop_constraint(
        "fk_communication_messages_recipient_user_id", "communication_messages", type_="foreignkey"
    )
    op.drop_column("communication_messages", "recipient_user_id")
    op.drop_constraint(
        "ck_push_subscriptions_patient_xor_user",
        "notification_push_subscriptions",
        type_="check",
    )
    op.drop_index("ix_push_subscriptions_clinic_user", table_name="notification_push_subscriptions")
    op.drop_constraint(
        "fk_push_subscriptions_user_id", "notification_push_subscriptions", type_="foreignkey"
    )
    op.drop_column("notification_push_subscriptions", "user_id")
    op.alter_column(
        "notification_push_subscriptions", "patient_id", existing_type=sa.UUID(), nullable=False
    )
