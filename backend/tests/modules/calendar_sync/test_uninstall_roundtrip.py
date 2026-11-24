"""calendar_sync round-trip uninstall test.

Mirrors integrations/whatsapp_kapso/recalls/schedules: install ->
uninstall -> reinstall must drop ONLY the calendar_sync tables and leave
every other module untouched. Marked ``alembic_roundtrip`` and excluded
from the default pytest run (see pyproject.toml addopts).
"""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

import asyncpg
import pytest

from app.config import settings
from app.core.plugins.processor import _downgrade_target_for

pytestmark = pytest.mark.alembic_roundtrip

BACKEND_ROOT = Path(__file__).resolve().parents[3]
ALEMBIC_INI = BACKEND_ROOT / "alembic.ini"

CALENDAR_SYNC_TABLES = {"calendar_connections", "calendar_event_mappings"}


def _alembic(*args: str) -> None:
    subprocess.run(["alembic", "-c", str(ALEMBIC_INI), *args], cwd=BACKEND_ROOT, check=True)


def _dsn() -> str:
    return settings.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")


async def _list_tables_async() -> set[str]:
    conn = await asyncpg.connect(_dsn())
    try:
        rows = await conn.fetch(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_name != 'alembic_version'"
        )
        return {row["table_name"] for row in rows}
    finally:
        await conn.close()


def _list_tables() -> set[str]:
    return asyncio.run(_list_tables_async())


def test_calendar_sync_uninstall_roundtrip_is_branch_scoped() -> None:
    _alembic("upgrade", "heads")
    before = _list_tables()
    assert CALENDAR_SYNC_TABLES.issubset(before), (
        f"expected calendar_sync tables at heads; missing: {CALENDAR_SYNC_TABLES - before}"
    )
    baseline_other = before - CALENDAR_SYNC_TABLES

    _alembic("downgrade", _downgrade_target_for("calendar_sync", "calsync_0001"))
    after_down = _list_tables()
    assert CALENDAR_SYNC_TABLES.isdisjoint(after_down), (
        f"calendar_sync tables survived downgrade: {CALENDAR_SYNC_TABLES & after_down}"
    )
    assert baseline_other <= after_down, (
        f"downgrade leaked into other modules; missing: {baseline_other - after_down}"
    )

    _alembic("upgrade", "calendar_sync@head")
    after_up = _list_tables()
    assert before <= after_up, (
        f"reinstall did not restore every table; missing: {before - after_up}"
    )
