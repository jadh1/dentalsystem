"""Centralized, fail-closed guard for destructive test-database fixtures.

Context (P0 incident, 2026-11-19): ``backend/tests/conftest.py`` used to
set ``TEST_DATABASE_URL = settings.DATABASE_URL`` with no safety check at
all, so the ``db_session`` fixture's per-test ``Base.metadata.create_all``
/ ``drop_all`` ran directly against whatever the real application database
happened to be. A single local ``pytest`` run silently wiped every
application table from the shared dev database — ``alembic_version``
survived only because it is Alembic's own bookkeeping table, never part
of ``Base.metadata``, so the loss wasn't even visible until something
else tried to query a missing table much later.

This module is the one authoritative place that decides whether it is
safe to run those destructive fixtures. Every failure mode here raises
``UnsafeTestDatabaseError`` with a message that says exactly what to fix.
There is no bypass flag and no silent fallback.

Two checks, not one, and they run at different times:

``assert_safe_test_database_static`` — string/URL-only, no network. Runs
unconditionally, synchronously, at ``conftest.py`` import time, *before*
``app.database``/``app.main`` are imported (those construct module-level
engines at import time — see conftest.py's comment for why that ordering
matters). This is what guarantees ``DATABASE_URL`` never silently points
at a real database for the rest of the process, even for a pytest run
that happens not to touch the database at all (manifest/catalog CI
jobs use a deliberately unreachable ``DATABASE_URL=.../stub`` and must
keep working without a live Postgres anywhere in the job).

``assert_safe_test_database_live`` — actually connects (read-only) to
verify server identity. Requires a reachable ``TEST_DATABASE_URL``, so
it is deliberately **not** run unconditionally; call it lazily, once,
the first time something that will actually touch the database runs
(``db_session`` does this, memoized via ``ensure_live_verified``).
"""

from __future__ import annotations

import asyncio
import os

import asyncpg
from sqlalchemy.engine import make_url


class UnsafeTestDatabaseError(RuntimeError):
    """Raised when a destructive test fixture would target an unverified database."""


def _identity(url: str) -> tuple[str, int, str]:
    """``(host, port, database name)`` from a SQLAlchemy URL string, with
    Postgres's default port filled in when the URL omits it."""
    parsed = make_url(url)
    return (parsed.host or "", parsed.port or 5432, parsed.database or "")


def _asyncpg_dsn(url: str) -> str:
    """Any ``postgresql+<driver>://…`` URL → a DSN ``asyncpg.connect`` accepts."""
    return make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)


def assert_safe_test_database_static(test_url: str | None, app_url: str, environment: str) -> None:
    """Fail closed using only string/URL comparisons — no network needed.

    Checks, in order (every one is a hard stop):

    1. Refuse outright in a production environment.
    2. ``TEST_DATABASE_URL`` must be explicitly set — no fallback to
       ``DATABASE_URL``.
    3. ``TEST_DATABASE_URL`` must not resolve to the same
       ``(host, port, database)`` as ``DATABASE_URL``.
    4. The database name must contain ``test`` — a floor, not the primary
       guard (see ``assert_safe_test_database_live`` for the check that
       doesn't rely on naming alone).
    """
    if environment == "production":
        raise UnsafeTestDatabaseError(
            "Refusing to run destructive database test fixtures with ENVIRONMENT=production."
        )

    if not test_url:
        raise UnsafeTestDatabaseError(
            "TEST_DATABASE_URL is not set. Tests must never fall back to DATABASE_URL — "
            "point TEST_DATABASE_URL at a dedicated, disposable test database (see "
            "docker-compose.yml's db_test service locally, or CI's isolated postgres service)."
        )

    test_id = _identity(test_url)
    app_id = _identity(app_url)
    if test_id == app_id:
        raise UnsafeTestDatabaseError(
            f"TEST_DATABASE_URL resolves to the same database as DATABASE_URL "
            f"({test_id[0]}:{test_id[1]}/{test_id[2]}) — refusing to run destructive "
            "test fixtures against it."
        )

    if "test" not in test_id[2].lower():
        raise UnsafeTestDatabaseError(
            f"TEST_DATABASE_URL's database name ({test_id[2]!r}) doesn't look like a "
            "test database (expected it to contain 'test'). Refusing to run destructive "
            "test fixtures against a database that doesn't even claim to be disposable."
        )


async def _server_identity(url: str) -> tuple[str, str, int] | None:
    """Ask Postgres who it actually is (strictly read-only — no DDL/DML).

    Returns ``None`` if the target can't be reached at all.
    """
    try:
        conn = await asyncpg.connect(_asyncpg_dsn(url), timeout=5)
    except Exception:
        return None
    try:
        row = await conn.fetchrow(
            "SELECT current_database(), inet_server_addr(), inet_server_port()"
        )
        return (row[0], str(row[1]) if row[1] is not None else "local", row[2])
    finally:
        await conn.close()


async def _assert_safe_test_database_live_async(test_url: str, app_url: str) -> None:
    """Defense-in-depth beyond the static check: connect to both URLs
    (read-only) and compare what Postgres itself reports as
    ``current_database()`` + server address + server port.

    Catches a service alias, "localhost" vs "127.0.0.1", or a proxy in
    front of the same Postgres presenting as two different-looking URLs
    — not infallible across every possible network topology, but a real,
    independent signal beyond the URL text. ``TEST_DATABASE_URL`` must be
    reachable for this to run at all; if it isn't, that's itself a
    configuration error worth failing loudly on, since a destructive
    fixture is about to try to use it regardless.

    Async core, shared by the sync and async public entry points below —
    an async fixture (``db_session``) already runs inside pytest-asyncio's
    event loop, where ``asyncio.run()`` would raise "cannot be called from
    a running event loop"; a sync fixture (the ``alembic_roundtrip``-marker
    one) has no loop running yet, so it needs the ``asyncio.run()`` wrapper.
    """
    test_server = await _server_identity(test_url)
    if test_server is None:
        test_id = _identity(test_url)
        raise UnsafeTestDatabaseError(
            f"Could not connect to TEST_DATABASE_URL ({test_id[0]}:{test_id[1]}/{test_id[2]}) "
            "to verify it's safe. Refusing to run destructive test fixtures without a "
            "reachable, verified test database."
        )

    app_server = await _server_identity(app_url)
    if app_server is not None and test_server == app_server:
        raise UnsafeTestDatabaseError(
            f"TEST_DATABASE_URL and DATABASE_URL resolve to the same physical Postgres "
            f"database ({test_server[0]} on {test_server[1]}:{test_server[2]}) despite "
            "different-looking URLs — refusing to run destructive test fixtures against it."
        )


def assert_safe_test_database_live(test_url: str, app_url: str) -> None:
    """Sync entry point for ``_assert_safe_test_database_live_async`` —
    only safe to call where no event loop is already running."""
    asyncio.run(_assert_safe_test_database_live_async(test_url, app_url))


_live_verified = False


def ensure_live_verified(test_url: str, app_url: str) -> None:
    """Run the live check exactly once per process, from a *sync* context
    with no event loop running yet (e.g. a sync pytest fixture).

    Call this from any fixture that is about to actually touch the
    database — not from module-import time, so a pytest run that never
    touches the database (manifest/catalog CI jobs use an unreachable
    ``DATABASE_URL=.../stub`` and have no Postgres in the job at all)
    never needs a reachable TEST_DATABASE_URL either.
    """
    global _live_verified
    if _live_verified:
        return
    assert_safe_test_database_live(test_url, app_url)
    _live_verified = True


async def ensure_live_verified_async(test_url: str, app_url: str) -> None:
    """Same contract as ``ensure_live_verified``, but ``await``-ed from an
    *async* context that already has an event loop running (``db_session``
    is itself an async fixture) — see
    ``_assert_safe_test_database_live_async``'s docstring for why these
    can't share one implementation."""
    global _live_verified
    if _live_verified:
        return
    await _assert_safe_test_database_live_async(test_url, app_url)
    _live_verified = True


# --------------------------------------------------------------------------- #
# Alembic migration guard — distinct problem from the fixture guard above.
#
# The checks above protect `db_session`'s in-process `create_all`/`drop_all`.
# They do nothing for a *raw* `alembic` CLI invocation that never goes
# through `conftest.py` at all — e.g. a human (or agent) running
# `alembic downgrade <rev>` directly in a container whose `DATABASE_URL`
# happens to be a real development or production database. That is exactly
# how a near-miss happened in practice: a destructive downgrade was issued
# assuming pytest-style redirection applied, when it does not apply outside
# a pytest process. `alembic/env.py` is the one chokepoint every invocation
# passes through — CLI, the module processor's `_alembic_cmd` subprocess,
# and pytest's own subprocess calls — so the guard lives here and is wired
# in from there.
# --------------------------------------------------------------------------- #

#: Env var the module lifecycle processor (`_alembic_cmd`) sets on its own
#: subprocess so this guard can tell "the running application, already
#: gated by RBAC + an admin confirmation dialog + an automatic table
#: backup (see processor.py's `_dump_tables`), issued this downgrade" apart
#: from "a human ran `alembic downgrade` directly, with none of that."
#: Only code that already carries that authorization sets it — a bare
#: terminal session doesn't have it unless someone deliberately exports it,
#: which is itself an explicit, visible decision.
MIGRATION_SOURCE_ENV = "DENTISFLOW_MIGRATION_SOURCE"
AUTHORIZED_MIGRATION_SOURCE = "module_lifecycle"

#: Set this to the exact database name from the error message to proceed
#: with a destructive downgrade against a non-test database outside the
#: authorized application path. A value, not a boolean — the operator must
#: read the real target name and type it back, which a copy-pasted "yes"
#: or a stray `true` cannot satisfy by accident.
CONFIRM_MIGRATION_DB_ENV = "DENTISFLOW_CONFIRM_MIGRATION_DB"

#: Alembic commands that mutate schema in a way that can destroy data.
#: `upgrade` is deliberately excluded — module installs/upgrades run
#: automatically in production via the lifecycle processor, and blocking
#: those would require changing that deployment workflow, which is a
#: separate, approval-gated decision, not an accidental-destructive-command
#: problem.
_DESTRUCTIVE_ACTIONS = frozenset({"downgrade"})


class UnsafeMigrationError(RuntimeError):
    """Raised when a migration command would run against an unverified or
    ambiguous target without the explicit confirmation this guard requires."""


def classify_database_role(database_url: str, environment: str) -> str:
    """Classify a migration target as ``"test"``, ``"staging"``,
    ``"production"`` or ``"development"``.

    Deliberately not a single `if ENVIRONMENT == "production"` check (the
    hardening requirement is to avoid relying solely on an env var name):
    the database's own name is the primary signal, cross-checked against
    `ENVIRONMENT`. A database that looks disposable is always treated as
    disposable regardless of what `ENVIRONMENT` claims, and a contradiction
    between the two (production env var pointed at a test-named database)
    is rejected outright rather than guessed at — see `assert_safe_migration`.
    """
    name = _identity(database_url)[2].lower()
    if "test" in name:
        return "test"
    if "staging" in name or "stage" in name:
        return "staging"
    if environment == "production" or "prod" in name:
        return "production"
    return "development"


def assert_safe_migration(
    action: str,
    database_url: str,
    test_database_url: str | None,
    environment: str,
) -> None:
    """Fail-closed guard for every Alembic invocation, called from
    `alembic/env.py` before any migration runs. String/URL-only — no
    network — so it can and does run during this module's own tests
    without ever touching a real database, destructively or otherwise.

    Order of checks:
    1. Reject outright if `DATABASE_URL` and `TEST_DATABASE_URL` resolve to
       the same (host, port, database) but the name doesn't look like a
       test database — an ambiguous configuration this guard refuses to
       guess at (not currently reachable through normal docker-compose
       wiring, but a raw CLI invocation can set either independently).
    2. Reject outright if `ENVIRONMENT=production` but the database name
       looks like a test database, or vice versa — a direct contradiction
       between the two signals this guard cross-checks.
    3. For a destructive action (`downgrade`) against anything other than
       a test database: allow unconditionally if the already-authorized
       application path (`_alembic_cmd`) issued it; otherwise require
       `DENTISFLOW_CONFIRM_MIGRATION_DB` to equal the target database name
       exactly.
    """
    db_name = _identity(database_url)[2]

    if test_database_url:
        test_id = _identity(test_database_url)
        app_id = _identity(database_url)
        if test_id == app_id and "test" not in db_name.lower():
            raise UnsafeMigrationError(
                f"DATABASE_URL and TEST_DATABASE_URL both resolve to "
                f"{app_id[0]}:{app_id[1]}/{app_id[2]!r}, which doesn't look like a "
                "test database. Refusing an ambiguous migration target — fix "
                "TEST_DATABASE_URL (or DATABASE_URL) so they point at distinct "
                "databases."
            )

    role = classify_database_role(database_url, environment)
    if environment == "production" and role == "test":
        raise UnsafeMigrationError(
            f"ENVIRONMENT=production but the target database ({db_name!r}) looks "
            "like a test database. Refusing a contradictory migration target."
        )
    if environment != "production" and role == "production":
        raise UnsafeMigrationError(
            f"The target database ({db_name!r}) looks like a production database "
            f"but ENVIRONMENT={environment!r}. Refusing a contradictory migration "
            "target."
        )

    if action not in _DESTRUCTIVE_ACTIONS or role == "test":
        return

    if os.environ.get(MIGRATION_SOURCE_ENV) == AUTHORIZED_MIGRATION_SOURCE:
        return

    confirmed = os.environ.get(CONFIRM_MIGRATION_DB_ENV)
    if confirmed != db_name:
        raise UnsafeMigrationError(
            f"Refusing destructive '{action}' against a {role} database "
            f"({db_name!r}) run outside the application's own migration path. "
            f"To proceed deliberately, set {CONFIRM_MIGRATION_DB_ENV}={db_name} "
            "and re-run — this must name the exact target database, not a "
            "boolean flag."
        )
