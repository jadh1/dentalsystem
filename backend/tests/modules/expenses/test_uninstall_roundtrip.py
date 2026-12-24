"""expenses round-trip uninstall test.

Mirrors patient_relationships/recalls/whatsapp_kapso: install -> uninstall
-> reinstall must drop ONLY the expenses module's own tables and leave
every other module untouched. The branch now owns seven revisions
(exp_0001..exp_0007 — F6 Task 21 added ``expense_corrections`` (exp_0006),
F6 Task 24 added ``expense_receipts`` (exp_0007)), so a single
``expenses@-1`` step only reaches the most recent one. Walk the branch
down one revision at a time until all three tables are actually gone
(documents/inventory's pattern) — never a hardcoded step count, never
``@base`` (resolves across the whole merged multi-head graph, not just
this branch). Marked ``alembic_roundtrip`` and excluded from the
default pytest run.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path

import asyncpg
import pytest

from app.config import settings

pytestmark = pytest.mark.alembic_roundtrip

BACKEND_ROOT = Path(__file__).resolve().parents[3]
ALEMBIC_INI = BACKEND_ROOT / "alembic.ini"

EXPENSES_TABLES = {"expenses", "expense_corrections", "expense_receipts"}


def _alembic(*args: str) -> None:
    subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(ALEMBIC_INI), *args],
        cwd=BACKEND_ROOT,
        check=True,
    )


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


def test_expenses_uninstall_roundtrip_is_branch_scoped() -> None:
    _alembic("upgrade", "heads")
    before = _list_tables()
    assert EXPENSES_TABLES.issubset(before), (
        f"expected expenses table at heads; missing: {EXPENSES_TABLES - before}"
    )
    baseline_other = before - EXPENSES_TABLES

    after_down = before
    for _ in range(10):
        _alembic("downgrade", "expenses@-1")
        after_down = _list_tables()
        if EXPENSES_TABLES.isdisjoint(after_down):
            break
    else:
        raise AssertionError(
            f"expenses table survived full downgrade: {EXPENSES_TABLES & after_down}"
        )
    assert baseline_other <= after_down, (
        f"downgrade leaked into other modules; missing: {baseline_other - after_down}"
    )

    _alembic("upgrade", "expenses@head")
    after_up = _list_tables()
    assert before <= after_up, (
        f"reinstall did not restore every table; missing: {before - after_up}"
    )
