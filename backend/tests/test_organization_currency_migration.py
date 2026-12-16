"""Migration 0021 — Organization becomes the currency authority.

Proves the one property that actually matters for a migration like this:
**no existing clinic's effective (resolved) currency changes** as a side
effect of the upgrade, across every shape an organization's clinics can
take (none, one, several agreeing, several disagreeing) — plus
upgrade/downgrade/re-upgrade behavior. Mirrors
``test_organization_timezone_migration.py`` (migration 0018) line for
line — same proof shape for the identical pattern.

Drives Alembic via subprocess (same reason as ``test_alembic_roundtrip.py``:
``env.py`` runs its own ``asyncio.run()``, which cannot nest inside
pytest's running loop) against the real test database, with data seeded
directly via ``asyncpg`` at the pre-migration schema shape — this is not
achievable through ``db_session`` (that fixture builds the *current*
model shape via ``create_all``, not the historical pre-0021 one).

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

_PRE = "0020"  # immediately before this migration
_POST = "0021"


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


async def _drop_public_schema_async() -> None:
    conn = await asyncpg.connect(_dsn())
    try:
        rows = await conn.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        for row in rows:
            await conn.execute(f'DROP TABLE IF EXISTS "{row["tablename"]}" CASCADE')
    finally:
        await conn.close()


def _drop_public_schema() -> None:
    """Same drop-and-rebuild workaround as test_organization_timezone_
    migration.py's — see that file's identical comment for why a plain
    ``alembic downgrade base`` can't be used here either."""
    asyncio.run(_drop_public_schema_async())


def _seed_pre_migration_data() -> dict[str, uuid.UUID]:
    """Four organizations covering every shape the migration must handle:
    zero clinics, one clinic, several agreeing, several disagreeing."""

    async def _do(conn: asyncpg.Connection) -> dict[str, uuid.UUID]:
        ids = {name: uuid.uuid4() for name in ("org_empty", "org_one", "org_same", "org_diff")}
        for key in ("org_empty", "org_one", "org_same", "org_diff"):
            await conn.execute(
                "INSERT INTO organizations (id, name, created_at, updated_at) "
                "VALUES ($1, $2, now(), now())",
                ids[key],
                key,
            )

        clinic_ids: dict[str, uuid.UUID] = {}

        async def _clinic(key: str, org_key: str, currency: str) -> None:
            cid = uuid.uuid4()
            clinic_ids[key] = cid
            await conn.execute(
                """
                INSERT INTO clinics
                    (id, organization_id, name, tax_id, timezone, currency,
                     address, settings, created_at, updated_at)
                VALUES ($1, $2, $3, 'B00000000', 'UTC', $4, '{}', '{}', now(), now())
                """,
                cid,
                ids[org_key],
                f"{org_key}-{key}",
                currency,
            )

        await _clinic("one", "org_one", "GBP")
        await _clinic("same_a", "org_same", "LBP")
        await _clinic("same_b", "org_same", "LBP")
        await _clinic("diff_a", "org_diff", "EUR")
        await _clinic("diff_b", "org_diff", "INR")
        return {**ids, **{f"clinic_{k}": v for k, v in clinic_ids.items()}}

    return asyncio.run(_run(_do))


def _effective_currencies(clinic_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    """Post-migration effective currency — mirrors
    ``core/utils/currency.py``'s ``effective_clinic_currency`` exactly, as
    a raw query (this test must not import application code tied to the
    *current* model shape while asserting against a specific historical
    migration step)."""

    async def _do(conn: asyncpg.Connection) -> dict[uuid.UUID, str]:
        rows = await conn.fetch(
            """
            SELECT c.id, COALESCE(c.currency, o.base_currency, 'USD') AS effective
            FROM clinics c
            LEFT JOIN organizations o ON o.id = c.organization_id
            WHERE c.id = ANY($1::uuid[])
            """,
            clinic_ids,
        )
        return {row["id"]: row["effective"] for row in rows}

    return asyncio.run(_run(_do))


def _raw_clinic_currencies(clinic_ids: list[uuid.UUID]) -> dict[uuid.UUID, str | None]:
    async def _do(conn: asyncpg.Connection) -> dict[uuid.UUID, str | None]:
        rows = await conn.fetch(
            "SELECT id, currency FROM clinics WHERE id = ANY($1::uuid[])", clinic_ids
        )
        return {row["id"]: row["currency"] for row in rows}

    return asyncio.run(_run(_do))


def _org_currencies(org_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    async def _do(conn: asyncpg.Connection) -> dict[uuid.UUID, str]:
        rows = await conn.fetch(
            "SELECT id, base_currency FROM organizations WHERE id = ANY($1::uuid[])",
            org_ids,
        )
        return {row["id"]: row["base_currency"] for row in rows}

    return asyncio.run(_run(_do))


def test_organization_currency_migration_preserves_effective_currencies_and_roundtrips() -> None:
    try:
        _drop_public_schema()
        _alembic("stamp", "base")
        _alembic("upgrade", _PRE)

        ids = _seed_pre_migration_data()
        clinic_keys = [
            "clinic_one",
            "clinic_same_a",
            "clinic_same_b",
            "clinic_diff_a",
            "clinic_diff_b",
        ]
        clinic_ids = [ids[k] for k in clinic_keys]

        # Effective currency BEFORE the migration: at this schema version
        # there is no organization-level currency at all, so the raw
        # clinic column IS the effective value.
        before = _raw_clinic_currencies(clinic_ids)
        assert before[ids["clinic_one"]] == "GBP"
        assert before[ids["clinic_same_a"]] == "LBP"
        assert before[ids["clinic_diff_a"]] == "EUR"
        assert before[ids["clinic_diff_b"]] == "INR"

        # --- Upgrade ---------------------------------------------------
        _alembic("upgrade", _POST)

        after = _effective_currencies(clinic_ids)
        for cid in clinic_ids:
            assert after[cid] == before[cid], (
                f"clinic {cid} effective currency changed: {before[cid]!r} -> {after[cid]!r}"
            )

        org_cfg = _org_currencies(
            [ids["org_empty"], ids["org_one"], ids["org_same"], ids["org_diff"]]
        )
        # Zero-clinic org: nothing to promote, gets the product default.
        assert org_cfg[ids["org_empty"]] == "USD"
        # One-clinic org: that clinic's own value is promoted.
        assert org_cfg[ids["org_one"]] == "GBP"
        # Agreeing clinics: their shared value is promoted.
        assert org_cfg[ids["org_same"]] == "LBP"
        # Disagreeing clinics: org falls back to the product default.
        assert org_cfg[ids["org_diff"]] == "USD"

        raw_after = _raw_clinic_currencies(clinic_ids)
        # Promoted clinics now inherit (NULL override).
        assert raw_after[ids["clinic_one"]] is None
        assert raw_after[ids["clinic_same_a"]] is None
        assert raw_after[ids["clinic_same_b"]] is None
        # Disagreeing clinics are untouched — still explicit overrides.
        assert raw_after[ids["clinic_diff_a"]] == "EUR"
        assert raw_after[ids["clinic_diff_b"]] == "INR"

        # --- Downgrade ---------------------------------------------------
        _alembic("downgrade", _PRE)
        restored = _raw_clinic_currencies(clinic_ids)
        for cid in clinic_ids:
            assert restored[cid] == before[cid], (
                f"clinic {cid} did not restore to its pre-migration value on downgrade: "
                f"{before[cid]!r} -> {restored[cid]!r}"
            )

        # --- Re-upgrade: idempotent, same end state -----------------------
        _alembic("upgrade", _POST)
        reupgraded = _effective_currencies(clinic_ids)
        for cid in clinic_ids:
            assert reupgraded[cid] == before[cid]
    finally:
        # Leave the shared test database at heads for any other
        # alembic_roundtrip test that runs in the same session.
        _alembic("upgrade", "heads")
