"""copilot module — real dollar-based cost accounting (GitHub #37, DF-36).

Renames the three cost columns that existed since `cop_0001` but were
never actually populated by any code path (confirmed by grep: zero
write sites for `cost_cents`/`period_cost_cents`, zero enforcement call
sites for `monthly_cost_limit_cents`) — and were too coarse a unit
regardless (a single LLM call routinely costs a fraction of a cent).
Renamed cents -> micro-USD (1e-6 USD), matching the precedent
`whatsapp_kapso`'s own Kapso-usage reconciliation already uses for the
identical reason. A straight rename is safe: every existing row's value
is 0 in the old column (nothing ever wrote to it), so there is no unit
conversion to perform on existing data.

Also widens all three (plus the new `copilot_messages.cost_micro_usd`,
below) from `Integer` to `BigInteger` — caught by a test, not by
inspection: a 32-bit column caps a micro-USD accumulator at roughly
$2,147, which `CopilotConversation.cost_micro_usd` (a running total,
never reset for the life of the conversation) can realistically exceed
over a long-lived conversation, and which `CopilotSettings
.period_cost_micro_usd` could too for a clinic with no cost ceiling
configured. `whatsapp_kapso`'s own `provider_usage_charge_micro_usd`
already uses `BigInteger` for the identical reason — this migration
simply failed to match it the first time.

Also adds `copilot_messages.cost_micro_usd` (new, nullable) — per-turn
cost granularity that didn't exist before at all (the existing
`input_tokens`/`output_tokens` columns on that table were likewise
never populated by any code path; this migration doesn't touch those
two, only adds the cost column alongside them for the same fix that now
populates all three together).

Revision ID: cop_0009
Revises: cop_0008
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "cop_0009"
down_revision: str | None = "cop_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "copilot_conversations",
        "cost_cents",
        new_column_name="cost_micro_usd",
        type_=sa.BigInteger(),
    )
    op.alter_column(
        "copilot_settings",
        "period_cost_cents",
        new_column_name="period_cost_micro_usd",
        type_=sa.BigInteger(),
    )
    op.alter_column(
        "copilot_settings",
        "monthly_cost_limit_cents",
        new_column_name="monthly_cost_limit_micro_usd",
        type_=sa.BigInteger(),
    )
    op.add_column("copilot_messages", sa.Column("cost_micro_usd", sa.BigInteger(), nullable=True))


def downgrade() -> None:
    op.drop_column("copilot_messages", "cost_micro_usd")
    op.alter_column(
        "copilot_settings",
        "monthly_cost_limit_micro_usd",
        new_column_name="monthly_cost_limit_cents",
        type_=sa.Integer(),
    )
    op.alter_column(
        "copilot_settings",
        "period_cost_micro_usd",
        new_column_name="period_cost_cents",
        type_=sa.Integer(),
    )
    op.alter_column(
        "copilot_conversations",
        "cost_micro_usd",
        new_column_name="cost_cents",
        type_=sa.Integer(),
    )
