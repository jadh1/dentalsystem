"""treasury round-trip uninstall test.

Install → uninstall → reinstall must drop ONLY the module's tables
(``treasury_accounts``, ``treasury_entries``, and — as of ``tre_0008`` —
``card_settlements`` and ``fund_consumptions``) and leave every other
module untouched.

**Corrected 2026-12-17**: the branch grew a second revision
(``tre_0002`` — the organization-currency-change lock trigger,
financial architecture program F2 correction) on top of the
single-revision ``tre_0001`` this docstring used to describe. A single
hardcoded ``treasury@-1`` downgrade — exactly what this test used
before this correction — now only peels off ``tre_0002`` and leaves
``tre_0001`` (and both tables) still installed, so the "tables are gone
after uninstall" assertion below would fail. Walks the branch down one
revision at a time until the tables are actually gone instead (same
fix already applied to expenses' sibling test for the identical
reason, documents/inventory's original pattern) — never a hardcoded
step count, never ``@base`` (resolves across the whole merged
multi-head graph, not just this branch). Marked ``alembic_roundtrip``
and excluded from the default pytest run.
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

TRE_TABLES = {
    "treasury_accounts",
    "treasury_entries",
    # tre_0008 (financial architecture program, F6).
    "card_settlements",
    "fund_consumptions",
    # tre_0015 (F6 Task 28).
    "treasury_module_activations",
    "treasury_reconciliation_resolutions",
}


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


def test_treasury_uninstall_roundtrip_is_branch_scoped() -> None:
    _alembic("upgrade", "heads")
    before = _list_tables()
    assert TRE_TABLES.issubset(before), "treasury tables missing after upgrade"
    baseline_other = before - TRE_TABLES

    after_down = before
    # Generous runaway guard, deliberately NOT a step count: the loop
    # already stops the moment the tables are actually gone. It was
    # ``range(10)`` until F6 Task 13 added ``tre_0011``, at which point the
    # branch needed 11 steps to peel back to the table-dropping revision
    # and this guard silently became the failure — the same stale-step-
    # count defect already repaired once in ``whatsapp_kapso`` after
    # ``wak_0011``. Sized so no future revision has to touch it again.
    for _ in range(50):
        _alembic("downgrade", "treasury@-1")
        after_down = _list_tables()
        if TRE_TABLES.isdisjoint(after_down):
            break
    else:
        raise AssertionError(f"treasury tables survived full downgrade: {TRE_TABLES & after_down}")
    assert baseline_other <= after_down, "downgrade leaked beyond treasury branch"

    _alembic("upgrade", "heads")
    after_up = _list_tables()
    assert TRE_TABLES.issubset(after_up), "treasury tables missing after re-upgrade"
    assert before == after_up, "round-trip left schema in a different state"
