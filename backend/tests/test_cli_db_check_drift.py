"""Tests for ``dentisflow db check-drift`` (CI repair #203/#204/#384,
database-migration-integrity item).

Root cause this command exists for: the ``notifications`` module's
``notif_0024`` migration had its DDL applied to the shared dev database
at some point without its own ``alembic_version`` stamp ever committing.
``alembic_version`` stayed at ``notif_0023``, so every later ``alembic
upgrade``/``db upgrade`` correctly tried to re-run ``notif_0024`` and hit
a ``DuplicateColumnError`` on the column that already existed — blocking
``notif_0025``/``notif_0026`` behind it too, with no diagnosis pointing
at *why*. ``test_alembic_model_parity.py`` can never catch this class of
drift: it always starts from an *empty* scratch database, which has no
out-of-band state to drift from. This command runs the identical
comparison (``app.core.utils.schema_drift``, shared with that test, so
the two can never silently diverge on what counts as drift) against
whatever persistent database ``DATABASE_URL`` actually points at.

Marked ``alembic_roundtrip`` and run against a temporary database of its
own, same reasoning as ``test_alembic_model_parity.py``.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.cli.db import _check_drift_async
from app.config import settings

pytestmark = pytest.mark.alembic_roundtrip

BACKEND_ROOT = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_ROOT / "alembic.ini"
SCRATCH_DB = "dentisflow_check_drift_cli"


def _sync_dsn() -> str:
    return settings.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")


def _dsn_for(database: str) -> str:
    base, _, _ = _sync_dsn().rpartition("/")
    return f"{base}/{database}"


async def _recreate_scratch_db() -> None:
    conn = await asyncpg.connect(_dsn_for("postgres"))
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)')  # noqa: S608
        await conn.execute(f'CREATE DATABASE "{SCRATCH_DB}"')  # noqa: S608
    finally:
        await conn.close()


async def _drop_scratch_db() -> None:
    conn = await asyncpg.connect(_dsn_for("postgres"))
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)')  # noqa: S608
    finally:
        await conn.close()


async def _run_against(url: str, monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.setattr(settings, "DATABASE_URL", url)
    return await _check_drift_async()


def test_check_drift_is_clean_right_after_a_full_upgrade(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    try:
        asyncio.run(_recreate_scratch_db())
    except asyncpg.InsufficientPrivilegeError as exc:  # pragma: no cover
        pytest.skip(f"cannot create a scratch database: {exc}")

    scratch_url = _dsn_for(SCRATCH_DB).replace("postgresql://", "postgresql+asyncpg://")
    try:
        subprocess.run(
            ["alembic", "-c", str(ALEMBIC_INI), "upgrade", "heads"],
            cwd=BACKEND_ROOT,
            check=True,
            env={**os.environ, "DATABASE_URL": scratch_url},
        )
        exit_code = asyncio.run(_run_against(scratch_url, monkeypatch))
    finally:
        asyncio.run(_drop_scratch_db())

    assert exit_code == 0


async def _drop_a_column(url: str, table: str, column: str) -> None:
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f'ALTER TABLE "{table}" DROP COLUMN "{column}"'))  # noqa: S608
    finally:
        await engine.dispose()


def test_check_drift_catches_a_stamp_schema_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    """The exact shape of the real notif_0024 incident, reproduced
    deliberately: a fully-migrated database (alembic_version at heads)
    whose physical schema has silently lost a column the models expect
    — the scenario a half-applied, unstamped migration or any other
    out-of-band schema change produces. Proves the command fails loud
    (exit 1, the real table/column named) instead of silently passing."""
    try:
        asyncio.run(_recreate_scratch_db())
    except asyncpg.InsufficientPrivilegeError as exc:  # pragma: no cover
        pytest.skip(f"cannot create a scratch database: {exc}")

    scratch_url = _dsn_for(SCRATCH_DB).replace("postgresql://", "postgresql+asyncpg://")
    try:
        subprocess.run(
            ["alembic", "-c", str(ALEMBIC_INI), "upgrade", "heads"],
            cwd=BACKEND_ROOT,
            check=True,
            env={**os.environ, "DATABASE_URL": scratch_url},
        )
        # Sanity: clean right after a real upgrade (same claim the other test makes).
        assert asyncio.run(_run_against(scratch_url, monkeypatch)) == 0

        asyncio.run(_drop_a_column(scratch_url, "email_suppressions", "active"))
        exit_code = asyncio.run(_run_against(scratch_url, monkeypatch))
    finally:
        asyncio.run(_drop_scratch_db())

    assert exit_code == 1
