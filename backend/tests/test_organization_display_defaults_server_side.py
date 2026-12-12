"""Migration 0020 — organizations.timezone/date_format/time_format get a
real database-level ``server_default``.

Found during the comprehensive system-wide audit, 2026-12-11: the
``Organization`` model (``app/core/auth/models.py``) declares
``server_default="Asia/Beirut"`` / ``"DD/MM/YYYY"`` / ``"12h"`` on these
three columns, but migration 0018 (which added them) only backfilled
*existing* rows via a one-time ``UPDATE`` — it never set a database-level
default. Confirmed live via
``SELECT column_default FROM information_schema.columns ...`` returning
NULL for all three before this fix, which is why a plain INSERT that
omits them (e.g. ``seed_demo.py``'s ``Organization(id=..., name=...)``)
raised a NOT NULL violation despite the model "declaring" a default.

Drives Alembic via subprocess (same reason as
``test_organization_timezone_migration.py``: ``env.py`` runs its own
``asyncio.run()``, which cannot nest inside pytest's running loop).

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

_PRE = "0019"  # immediately before this migration
_POST = "0020"

_COLUMNS = ("timezone", "date_format", "time_format")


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


def _column_defaults() -> dict[str, str | None]:
    async def _do(conn: asyncpg.Connection) -> dict[str, str | None]:
        rows = await conn.fetch(
            "SELECT column_name, column_default FROM information_schema.columns "
            "WHERE table_name = 'organizations' AND column_name = ANY($1::text[])",
            list(_COLUMNS),
        )
        return {row["column_name"]: row["column_default"] for row in rows}

    return asyncio.run(_run(_do))


def _insert_organization_without_display_columns() -> uuid.UUID:
    """Mirrors seed_demo.py's own bare ``Organization(id=..., name=...)``
    insert shape at the SQL level, without going through the ORM (which
    would mask the real server-default gap by supplying its own
    Python-level default)."""
    org_id = uuid.uuid4()

    async def _do(conn: asyncpg.Connection) -> None:
        await conn.execute(
            "INSERT INTO organizations (id, name, created_at, updated_at) "
            "VALUES ($1, $2, now(), now())",
            org_id,
            f"audit-seed-{org_id}",
        )

    asyncio.run(_run(_do))
    return org_id


def _fetch_display_columns(org_id: uuid.UUID) -> tuple[str, str, str]:
    async def _do(conn: asyncpg.Connection) -> tuple[str, str, str]:
        row = await conn.fetchrow(
            "SELECT timezone, date_format, time_format FROM organizations WHERE id = $1",
            org_id,
        )
        return (row["timezone"], row["date_format"], row["time_format"])

    return asyncio.run(_run(_do))


def test_organizations_display_columns_get_a_real_server_default() -> None:
    try:
        # Other `alembic_roundtrip` tests leave the shared DB at heads when
        # they finish (see this test's own `finally` below) — `upgrade` is a
        # no-op if we're already past `_PRE`, so this must walk backwards.
        _alembic("downgrade", _PRE)

        before = _column_defaults()
        for col in _COLUMNS:
            assert before[col] is None, f"expected no server_default on {col} before 0020"

        # --- Upgrade -----------------------------------------------------
        _alembic("upgrade", _POST)

        after = _column_defaults()
        for col in _COLUMNS:
            assert after[col] is not None, f"0020 did not set a server_default on {col}"

        org_id = _insert_organization_without_display_columns()
        tz, date_fmt, time_fmt = _fetch_display_columns(org_id)
        assert tz == "Asia/Beirut"
        assert date_fmt == "DD/MM/YYYY"
        assert time_fmt == "12h"

        # --- Downgrade: defaults removed again ----------------------------
        _alembic("downgrade", _PRE)
        restored = _column_defaults()
        for col in _COLUMNS:
            assert restored[col] is None, f"downgrade did not remove server_default on {col}"
    finally:
        # Leave the shared test database at heads for any other
        # alembic_roundtrip test that runs in the same session.
        _alembic("upgrade", "heads")
