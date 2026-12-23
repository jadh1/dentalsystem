"""whatsapp_kapso round-trip uninstall test.

Mirrors recalls/schedules: install → uninstall → reinstall must drop ONLY the
whatsapp_kapso tables and leave every other module untouched. Marked
``alembic_roundtrip`` and excluded from the default pytest run.
"""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

import asyncpg
import pytest

from app.config import settings

pytestmark = pytest.mark.alembic_roundtrip

BACKEND_ROOT = Path(__file__).resolve().parents[3]
ALEMBIC_INI = BACKEND_ROOT / "alembic.ini"

KAPSO_TABLES = {
    "whatsapp_kapso_settings",
    "whatsapp_kapso_templates",
    "whatsapp_kapso_inbound_events",
    "whatsapp_contact_identities",
    "whatsapp_kapso_platform_events",
    # wak_0010 (platform administration foundation, Stage 3, 2026-12-10).
    "whatsapp_kapso_organization_quotas",
}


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


def test_whatsapp_kapso_uninstall_roundtrip_is_branch_scoped() -> None:
    _alembic("upgrade", "heads")
    before = _list_tables()
    assert KAPSO_TABLES.issubset(before), (
        f"expected whatsapp_kapso tables at heads; missing: {KAPSO_TABLES - before}"
    )
    baseline_other = before - KAPSO_TABLES

    # `-11`, not `-1` — the branch now has eleven revisions
    # (wak_0001..wak_0011, the last one added by the provider-usage
    # tracking work, 2026-12-22), so clearing it needs eleven steps.
    # `@base` looks more correct on paper, but in this codebase it isn't
    # viable: Alembic's branch-qualified `@base` resolves against the
    # full revision graph, which drags in clinical_notes' `cn_0002` — a
    # migration that deliberately raises `NotImplementedError` on
    # downgrade (pre-prod, no rollback path provided) — and aborts the
    # whole command. Stepping back by exactly this branch's own revision
    # count avoids that unrelated branch entirely. Bump this number again
    # the next time a revision is added to this branch — confirmed stale
    # at `-4` during the platform administration foundation's Stage 5
    # verification (2026-12-10), and again at `-10` once `wak_0011`
    # landed without updating this count (CI repair #203/#204/#384,
    # 2026-12-23): this test is excluded from the default run
    # (alembic_roundtrip marker), so a stale count here goes undetected
    # until someone runs it explicitly, not on every regular test run.
    _alembic("downgrade", "whatsapp_kapso@-11")
    after_down = _list_tables()
    assert KAPSO_TABLES.isdisjoint(after_down), (
        f"whatsapp_kapso tables survived downgrade: {KAPSO_TABLES & after_down}"
    )
    assert baseline_other <= after_down, (
        f"downgrade leaked into other modules; missing: {baseline_other - after_down}"
    )

    _alembic("upgrade", "whatsapp_kapso@head")
    after_up = _list_tables()
    assert before <= after_up, (
        f"reinstall did not restore every table; missing: {before - after_up}"
    )
