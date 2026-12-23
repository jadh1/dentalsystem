"""whatsapp_kapso round-trip uninstall test.

Mirrors calendar_sync/patient_relationships/sdi_it/leads/integrations: install
-> uninstall -> reinstall must drop ONLY the whatsapp_kapso tables and leave
every other module untouched. Marked ``alembic_roundtrip`` and excluded from
the default pytest run.

**Architectural fix, 2026-12-23 (CI repair #203/#204/#384):** this test used
to hardcode its own downgrade step count (``whatsapp_kapso@-N``) directly,
duplicating logic the real uninstall path
(``app.core.plugins.processor._downgrade_target_for``) already computes
dynamically by counting the module's own migration files
(``_count_owned_revisions``). That duplication is exactly what went stale
twice (``-4`` during the platform administration foundation's Stage 5
verification, then ``-10`` once ``wak_0011`` landed) — a hardcoded count
can ONLY go stale the moment a new revision is added, by construction, and
nothing re-derives it automatically. A repo-wide audit of every module's
own ``test_uninstall_roundtrip.py`` (2026-12-23) found the exact same
hardcoded-literal pattern in 25 other modules (currently correct, but
equally fragile) and a loop-until-gone workaround in 12 more — but 5
modules (``calendar_sync``, ``patient_relationships``, ``sdi_it``,
``leads``, ``integrations``) already call the production resolver
directly, which can never go stale since it reads the real file count
every time. Switched to that same, already-proven pattern instead of
bumping the number a third time.
"""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

import asyncpg
import pytest

from app.config import settings
from app.core.plugins.processor import _downgrade_target_for
from app.modules.whatsapp_kapso import KAPSO_TABLES

pytestmark = pytest.mark.alembic_roundtrip

BACKEND_ROOT = Path(__file__).resolve().parents[3]
ALEMBIC_INI = BACKEND_ROOT / "alembic.ini"

# Architectural fix, 2026-12-23 (GitHub #389 shared-sender work): this used
# to be a second, hand-copied literal set here — the module's own
# __init__.py explicitly warned "kept in sync ... by hand, since nothing
# currently does [import it]". That warning was exactly right: adding
# wak_0012's three new tables to __init__.py's KAPSO_TABLES and forgetting
# this file's separate copy made this test fail with "downgrade leaked
# into other modules" (a false positive — the real downgrade worked fine;
# only this test's own stale baseline was wrong). Same root-cause shape,
# and the same fix, as this file's own docstring already describes for the
# hardcoded-step-count bug above: import the single source of truth
# instead of duplicating it, so it can never go stale again.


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

    # Dynamic, not hardcoded: `_downgrade_target_for` counts this
    # branch's own migration files at call time
    # (`_count_owned_revisions`), the same mechanism the real uninstall
    # endpoint uses — this can never go stale when a new revision is
    # added to this branch, unlike a literal step count. `@base` looks
    # more correct on paper, but in this codebase it isn't viable:
    # Alembic's branch-qualified `@base` resolves against the full
    # revision graph, which drags in clinical_notes' `cn_0002` — a
    # migration that deliberately raises `NotImplementedError` on
    # downgrade (pre-prod, no rollback path provided) — and aborts the
    # whole command. `_downgrade_target_for` already avoids that
    # (`<label>@-<count>`, branch-scoped, never `@base`).
    _alembic("downgrade", _downgrade_target_for("whatsapp_kapso", "wak_0001"))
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
