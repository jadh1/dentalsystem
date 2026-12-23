"""``alembic upgrade heads`` produces the columns the models declare.

``test_alembic_roundtrip`` compares two *database* rebuilds against each
other, so it catches a non-deterministic graph but not a migration that
disagrees with ``get_models()``: both rebuilds are equally wrong. Nothing
else closes that loop either — the test suite builds its schema from
metadata, so a column the migrations never create (or create with the
wrong nullability) is invisible until a real deployment runs
``dentisflow db upgrade``.

Alembic can answer the question directly: ``compare_metadata`` diffs the
live schema against ``Base.metadata``. Two tables were drifting when this
was written — ``medication_catalog_items`` and ``treatment_consumables``
had ``created_at`` / ``updated_at`` nullable in the database while
``TimestampMixin`` declares them ``Mapped[datetime]``, i.e. NOT NULL, and
every response schema types them as a required ``datetime``.

**Scope: columns and tables, not indexes.** Index and unique-constraint
differences are reported in bulk by autogenerate for reasons that are not
drift — a single-column ``index=True`` whose migration created a
composite with the same leading column, a unique constraint the model
spells as a unique index, partial and expression indexes it cannot
compare. All 37 ``add_index`` entries on a clean tree were of that shape
(e.g. the model's ``ix_payments_clinic_id`` against the migration's
``idx_payments_clinic_date (clinic_id, payment_date)``, which serves the
same lookups). Asserting on them would mean an allowlist of pure noise;
asserting on columns means every entry is a real finding.

Marked ``alembic_roundtrip`` and run against a **temporary database of
its own**: the other tests in that step hold install state and seeded
rows in the shared one, and dropping the schema under them turns this
check into six unrelated failures (measured — it did).
"""

from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path

import asyncpg
import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import settings
from app.core.utils.schema_drift import (
    app_tables as _app_tables,
)
from app.core.utils.schema_drift import (
    column_level_drift,
    compare_live_connection,
)

pytestmark = pytest.mark.alembic_roundtrip

BACKEND_ROOT = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_ROOT / "alembic.ini"


def _sync_dsn() -> str:
    return settings.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")


SCRATCH_DB = "dentisflow_model_parity"


def _dsn_for(database: str) -> str:
    base, _, _ = _sync_dsn().rpartition("/")
    return f"{base}/{database}"


async def _recreate_scratch_db() -> None:
    conn = await asyncpg.connect(_dsn_for("postgres"))
    try:
        await conn.execute(
            f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)'  # noqa: S608
        )
        await conn.execute(f'CREATE DATABASE "{SCRATCH_DB}"')  # noqa: S608
    finally:
        await conn.close()


async def _drop_scratch_db() -> None:
    conn = await asyncpg.connect(_dsn_for("postgres"))
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)')  # noqa: S608
    finally:
        await conn.close()


async def _compare(url: str) -> list:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            return await compare_live_connection(conn)
    finally:
        await engine.dispose()


def test_migrated_schema_matches_the_models() -> None:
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

        owned_tables = _app_tables()
        assert len(owned_tables) > 150, f"model metadata looks wrong: {len(owned_tables)} tables"

        # No synchronous driver is installed (asyncpg only), and
        # ``compare_metadata`` wants a sync connection — so run it inside
        # ``run_sync`` on the async engine, the same way ``env.py`` runs the
        # migrations themselves.
        diffs = asyncio.run(_compare(scratch_url))
    finally:
        asyncio.run(_drop_scratch_db())

    drift = column_level_drift(diffs, owned_tables)
    assert not drift, "\n".join(
        [
            "`alembic upgrade heads` does not produce the schema the models declare:",
            *(f"  entry: {entry}" for entry in drift),
            "",
            "Add the migration the model is missing (or fix the model). "
            "Index and constraint spelling is out of scope here — see the "
            "module docstring.",
        ]
    )
