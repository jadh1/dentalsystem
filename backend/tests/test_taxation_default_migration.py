"""Migration 0023 — taxation_enabled default flips to False for new
organizations, without changing any existing organization's behavior.

Proves the one property that actually matters: an organization that
already had an explicit ``organization_financial_settings`` row (set by
a user, either True or False) keeps it untouched, and an organization
that had NO row at all (the common case — most organizations never
visit the financial-settings page) gets one explicitly backfilled with
``taxation_enabled=true`` — freezing the pre-migration implicit
"always taxed" behavior before the column's own default flips under it.
Mirrors ``test_organization_currency_migration.py`` (migration 0021) in
shape and in driving Alembic via subprocess against the real test
database.

Marked ``alembic_roundtrip`` and excluded from the default pytest run
(same policy as its siblings).
"""

from __future__ import annotations

import asyncio
import subprocess
import uuid
from pathlib import Path

import asyncpg
import pytest

from app.config import settings

pytestmark = pytest.mark.alembic_roundtrip

BACKEND_ROOT = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_ROOT / "alembic.ini"

_PRE = "0022"  # immediately before this migration
_POST = "0023"


def _alembic(*args: str) -> None:
    subprocess.run(["alembic", "-c", str(ALEMBIC_INI), *args], cwd=BACKEND_ROOT, check=True)


def _dsn() -> str:
    return settings.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")


async def _run(coro):
    conn = await asyncpg.connect(_dsn())
    try:
        return await coro(conn)
    finally:
        await conn.close()


def _drop_public_schema() -> None:
    async def _do(conn: asyncpg.Connection) -> None:
        rows = await conn.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        for row in rows:
            await conn.execute(f'DROP TABLE IF EXISTS "{row["tablename"]}" CASCADE')

    asyncio.run(_run(_do))


def _seed_pre_migration_data() -> dict[str, uuid.UUID]:
    """Three organizations: one with no settings row at all (the common
    case), one with an explicit True row, one with an explicit False row
    (a user who already opted out before this migration ran)."""

    async def _do(conn: asyncpg.Connection) -> dict[str, uuid.UUID]:
        ids = {
            name: uuid.uuid4() for name in ("org_no_row", "org_explicit_true", "org_explicit_false")
        }
        for key in ids:
            await conn.execute(
                "INSERT INTO organizations (id, name, base_currency, created_at, updated_at) "
                "VALUES ($1, $2, 'USD', now(), now())",
                ids[key],
                key,
            )
        await conn.execute(
            "INSERT INTO organization_financial_settings "
            "(organization_id, taxation_enabled, created_at, updated_at) "
            "VALUES ($1, true, now(), now())",
            ids["org_explicit_true"],
        )
        await conn.execute(
            "INSERT INTO organization_financial_settings "
            "(organization_id, taxation_enabled, created_at, updated_at) "
            "VALUES ($1, false, now(), now())",
            ids["org_explicit_false"],
        )
        return ids

    return asyncio.run(_run(_do))


def _settings_rows(org_ids: list[uuid.UUID]) -> dict[uuid.UUID, bool | None]:
    async def _do(conn: asyncpg.Connection) -> dict[uuid.UUID, bool | None]:
        rows = await conn.fetch(
            "SELECT organization_id, taxation_enabled FROM organization_financial_settings "
            "WHERE organization_id = ANY($1::uuid[])",
            org_ids,
        )
        found = {row["organization_id"]: row["taxation_enabled"] for row in rows}
        return {oid: found.get(oid) for oid in org_ids}

    return asyncio.run(_run(_do))


def _column_default() -> str:
    async def _do(conn: asyncpg.Connection) -> str:
        row = await conn.fetchrow(
            "SELECT column_default FROM information_schema.columns "
            "WHERE table_name = 'organization_financial_settings' "
            "AND column_name = 'taxation_enabled'"
        )
        return row["column_default"]

    return asyncio.run(_run(_do))


def test_taxation_default_migration_preserves_existing_and_flips_default_for_new() -> None:
    try:
        _drop_public_schema()
        _alembic("stamp", "base")
        _alembic("upgrade", _PRE)

        ids = _seed_pre_migration_data()
        org_ids = list(ids.values())

        before = _settings_rows(org_ids)
        assert before[ids["org_no_row"]] is None
        assert before[ids["org_explicit_true"]] is True
        assert before[ids["org_explicit_false"]] is False

        # --- Upgrade ---------------------------------------------------
        _alembic("upgrade", _POST)

        after = _settings_rows(org_ids)
        # The org with no row is explicitly backfilled to True — freezing
        # its pre-migration implicit "always taxed" behavior.
        assert after[ids["org_no_row"]] is True
        # Orgs that already had an explicit row are completely untouched.
        assert after[ids["org_explicit_true"]] is True
        assert after[ids["org_explicit_false"]] is False

        # The column's own default is now false — a genuinely new
        # organization's first lazy-created row gets taxation off.
        assert "false" in _column_default().lower()

        # --- Downgrade ---------------------------------------------------
        _alembic("downgrade", _PRE)
        # The backfilled rows are deliberately left in place on downgrade
        # (see migration's own docstring) — only the column default reverts.
        assert "true" in _column_default().lower()
        restored = _settings_rows(org_ids)
        assert restored[ids["org_explicit_true"]] is True
        assert restored[ids["org_explicit_false"]] is False

        # --- Re-upgrade: idempotent, same end state -----------------------
        _alembic("upgrade", _POST)
        reupgraded = _settings_rows(org_ids)
        assert reupgraded[ids["org_no_row"]] is True
        assert reupgraded[ids["org_explicit_true"]] is True
        assert reupgraded[ids["org_explicit_false"]] is False
    finally:
        # Leave the shared test database at heads for any other
        # alembic_roundtrip test that runs in the same session.
        _alembic("upgrade", "heads")
