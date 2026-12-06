"""copilot module — repair clinics orphaned by the old COPILOT_PROVIDER_DEFAULT.

Before this fix, ``COPILOT_PROVIDER_DEFAULT`` named ``"openai"`` while the
credential this platform centrally funds and forwards everywhere is
``OPENROUTER_API_KEY`` (see ``AI_OPENROUTER_CONFIGURATION_AND_BUDGET_
INVESTIGATION.md`` Stage 1). Any clinic that lazy-created its
``copilot_settings`` row under that old default, and never brought its own
key, is stuck on a provider with no working credential — every chat turn
raises ``LLMConfigError`` no matter how valid this deployment's OpenRouter
key is.

This data migration repairs exactly that signature — ``provider ==
"openai"`` and no clinic-owned key (``api_key_encrypted IS NULL``) — and
nothing else:

* A clinic with its own encrypted key is untouched regardless of provider
  — it brought its own credential on purpose.
* A clinic explicitly on a provider other than ``"openai"`` is untouched.
* If this deployment's own ``OPENAI_API_KEY`` is actually configured (a
  real environment, unlike this repo's dev/test environment, might run
  OpenAI as its funded provider), the whole repair is skipped: those
  "openai" rows are not orphaned, they are working, and flipping them
  would break a currently-functioning clinic rather than fix a broken one.

Revision ID: cop_0008
Revises: cop_0007
Create Date: 2026-12-06
"""

from collections.abc import Sequence

from sqlalchemy import String, column, table
from sqlalchemy.sql import Update

from alembic import op

revision: str = "cop_0008"
down_revision: str | None = "cop_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Narrow column slice — only what the repair predicate and update touch.
_copilot_settings = table(
    "copilot_settings",
    column("provider", String),
    column("model", String),
    column("api_key_encrypted", String),
)


def repair_statement(openrouter_default_model: str) -> Update:
    """The exact update this repair applies — a clinic stuck on the old
    default, no own key, nothing else. Kept as a standalone statement
    builder (no ``op``/bind access) so it can be executed identically
    against a real Postgres connection, sync or async, in a test."""
    return (
        _copilot_settings.update()
        .where(_copilot_settings.c.provider == "openai")
        .where(_copilot_settings.c.api_key_encrypted.is_(None))
        .values(provider="openrouter", model=openrouter_default_model)
    )


def upgrade() -> None:
    from app.config import settings as app_settings

    if app_settings.OPENAI_API_KEY:
        # This deployment's "openai" clinics have a real credential —
        # they are working as configured, not orphaned. Nothing to repair.
        return
    op.get_bind().execute(repair_statement(app_settings.COPILOT_MODEL_CHAT_OPENROUTER))


def downgrade() -> None:
    """Intentional no-op: this migration repairs data, it doesn't shape
    schema, and nothing records which rows it touched — there is no way
    to tell a repaired clinic apart from one an admin explicitly moved to
    "openrouter" by hand a minute later. Reversing is a manual decision,
    not an automatic one."""
