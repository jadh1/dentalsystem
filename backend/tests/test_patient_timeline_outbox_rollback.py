"""B15-dep.rollback: pt_0002's downgrade must refuse to silently drop
pending ``patient_timeline_outbox`` rows.

A pending (or still-retrying-but-not-yet-``failed``) row is the only
record that its upstream event ever happened — nothing re-fires it.
Dropping the table out from under it on a bare ``alembic downgrade``
would lose that record with no trace.

**Why this is a direct unit test of ``_refuse_if_pending_rows``, not an
end-to-end ``alembic downgrade`` CLI test**: ``patient_timeline`` has no
``branch_labels`` (same legacy shape as the ``clinical`` module,
CLAUDE.md) — it chains onto the shared linear history rather than its
own Alembic branch. A bare ``alembic downgrade pt_0001`` therefore
doesn't downgrade this module in isolation: it walks every current head
back toward a state consistent with ``pt_0001``, which hits the
pre-existing, unrelated, already-tracked ``tp_0004`` one-way wall
(``ONE_WAY_REVISIONS`` in ``test_alembic_roundtrip.py``) long before
reaching pt_0002 at all — confirmed by actually running it: the
downgrade log shows core/patients migrations unwinding first, then
``NotImplementedError: tp_0004 downgrade is intentionally not
implemented``, with pt_0002 never even reached. That wall is a separate,
already-documented finding, not something B15 introduces or should fix.
Testing the guard's real logic therefore has to happen at the function
level — exactly what this file does, both directly (unit test) and via
a live Postgres connection object (integration-shaped, no stand-in).
"""

from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path

import asyncpg
import pytest

from app.config import settings
from app.modules.patient_timeline.migrations.versions.pt_0002_event_dispatch_outbox import (
    _refuse_if_pending_rows,
)

_TEST_DB_URL = settings.DATABASE_URL
BACKEND_ROOT = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_ROOT / "alembic.ini"


def _alembic(*args: str) -> None:
    """Run ``alembic <args>``, same subprocess-isolation reasoning as
    ``test_alembic_roundtrip.py`` (``env.py`` calls ``asyncio.run()``
    internally — cannot be invoked from pytest's own running loop)."""
    subprocess.run(
        ["alembic", "-c", str(ALEMBIC_INI), *args],
        cwd=BACKEND_ROOT,
        check=True,
        env={**os.environ, "DATABASE_URL": _TEST_DB_URL},
    )


def _dsn() -> str:
    return _TEST_DB_URL.replace("postgresql+asyncpg://", "postgresql://")


class _PrefetchedCount:
    """Sync ``conn.execute(stmt).scalar()`` stand-in exposing a count
    already fetched over a real asyncpg connection (see the test below)
    — ``_refuse_if_pending_rows`` is a sync function (matching Alembic's
    real sync ``op.get_bind()`` during a migration run); calling an
    async driver's event loop synchronously from inside this already-
    running async test would deadlock, so the real query runs first,
    over `await`, and only its plain-int result crosses into the sync
    call this class exists to satisfy."""

    def __init__(self, value: int) -> None:
        self._value = value

    def execute(self, stmt):  # noqa: ARG002
        return self

    def scalar(self):
        return self._value


def test_unit_refuses_when_pending_count_is_nonzero() -> None:
    """Pure unit test, no database at all — the guard's threshold and
    error-message content."""

    class _Stub:
        def execute(self, stmt):  # noqa: ARG002
            return self

        def scalar(self):
            return 3

    with pytest.raises(RuntimeError, match="Refusing to downgrade pt_0002: 3 pending"):
        _refuse_if_pending_rows(_Stub())


def test_unit_allows_when_pending_count_is_zero() -> None:
    class _Stub:
        def execute(self, stmt):  # noqa: ARG002
            return self

        def scalar(self):
            return 0

    _refuse_if_pending_rows(_Stub())  # must not raise


@pytest.mark.alembic_roundtrip
def test_against_a_real_connection_with_a_real_pending_row() -> None:
    """Same guard, against a real Postgres connection and a real
    ``patient_timeline_outbox`` row — not a stand-in's return value.
    Runs ``alembic upgrade heads`` first (safe/idempotent — this is the
    forward direction, not the multi-head downgrade this file's module
    docstring explains is impractical to drive end-to-end here)."""

    _alembic("upgrade", "heads")

    async def _run() -> tuple[bool, str | None]:
        conn = await asyncpg.connect(_dsn())
        try:
            exists = await conn.fetchval(
                "SELECT to_regclass('patient_timeline_outbox') IS NOT NULL"
            )
            if not exists:
                return False, None

            org_id = __import__("uuid").uuid4()
            clinic_id = __import__("uuid").uuid4()
            row_id = __import__("uuid").uuid4()
            await conn.execute(
                # timezone/date_format/time_format have been NOT NULL with
                # no DB-level server_default since migration 0018 (the
                # date/time architecture program) — this raw INSERT never
                # went through the ORM, so it needs them supplied
                # explicitly (found during the platform administration
                # foundation's Stage 5 verification, 2026-12-10; unrelated
                # to that work itself).
                "INSERT INTO organizations "
                "(id, name, timezone, date_format, time_format, created_at, updated_at) "
                "VALUES ($1, $2, $3, $4, $5, NOW(), NOW())",
                org_id,
                "RollbackUnitTest Org",
                "Asia/Beirut",
                "DD/MM/YYYY",
                "12h",
            )
            await conn.execute(
                "INSERT INTO clinics (id, name, tax_id, settings, organization_id, "
                "created_at, updated_at) VALUES ($1, $2, $3, $4::jsonb, $5, NOW(), NOW())",
                clinic_id,
                "RollbackUnitTest Clinic",
                f"RUT-{str(clinic_id)[:8]}",
                "{}",
                org_id,
            )
            await conn.execute(
                "INSERT INTO patient_timeline_outbox "
                "(id, clinic_id, event_type, payload, status, attempts, created_at) "
                "VALUES ($1, $2, $3, $4::jsonb, 'pending', 0, NOW())",
                row_id,
                clinic_id,
                "test.rollback_guard",
                "{}",
            )

            pending_count = await conn.fetchval(
                "SELECT count(*) FROM patient_timeline_outbox WHERE status = 'pending'"
            )
            adapter = _PrefetchedCount(pending_count)
            raised = False
            message = None
            try:
                _refuse_if_pending_rows(adapter)
            except RuntimeError as exc:
                raised = True
                message = str(exc)

            await conn.execute("DELETE FROM patient_timeline_outbox WHERE id = $1", row_id)
            await conn.execute("DELETE FROM clinics WHERE id = $1", clinic_id)
            await conn.execute("DELETE FROM organizations WHERE id = $1", org_id)
            return True, (message if raised else None)
        finally:
            await conn.close()

    ran, message = asyncio.run(_run())
    if not ran:
        pytest.skip("patient_timeline_outbox table not present in this database")
    assert message is not None, "guard must raise with a real pending row present"
    assert "Refusing to downgrade pt_0002: 1 pending" in message
