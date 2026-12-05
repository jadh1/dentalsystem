"""Postgres-backed rate-limiter storage (Q.25.4/Q.27 cross-replica fix).

``core/auth/router.py``'s ``Limiter`` previously defaulted to ``slowapi``'s
in-process ``MemoryStorage`` (no ``storage_uri`` passed) — each replica
counted hits independently, so an attacker got an effective N x budget
across N replicas (`docs/technical/cross-replica-architecture-investigation.md`
finding #3). This module closes that gap the same way the RBAC-cache fix
does: one authoritative row in the Postgres the app already hard-depends
on, no new infrastructure (no Redis).

``slowapi``/``limits`` calls ``Storage`` methods synchronously, inline in
its decorator chain — not awaited, so this cannot use ``asyncpg`` (the
app's async driver) or an ``asyncio.to_thread`` bridge the way the
``media`` module's boto3 calls do. A small dedicated sync connection pool
(``psycopg``) is the correct tool for a genuinely synchronous call site,
not a workaround.
"""

from __future__ import annotations

import time
from typing import Any

import psycopg
from limits.storage.base import Storage
from psycopg_pool import ConnectionPool

from app.config import settings

#: Registered with slowapi via this scheme — see router.py's Limiter(storage_uri=...).
STORAGE_SCHEME = "dentisflow-pg-ratelimit"


def _sync_dsn() -> str:
    """``settings.DATABASE_URL`` is an asyncpg URL; psycopg needs the plain scheme."""
    return settings.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://", 1)


class PostgresRateLimitStorage(Storage):
    """One row per rate-limit key in ``auth_rate_limit_counters`` (migration 0017).

    Fixed-window semantics, matching ``MemoryStorage``'s own contract
    exactly (same one ``slowapi`` builds its default strategy against):
    ``incr`` resets the counter to ``amount`` if the previous window has
    expired, otherwise accumulates; the window's absolute expiry is set
    only when a fresh window starts. The upsert is a single atomic
    statement (``INSERT ... ON CONFLICT ... DO UPDATE``) — correct under
    concurrent hits from any number of replicas without an explicit
    row lock, since Postgres itself serializes the conflicting writes.
    """

    STORAGE_SCHEME = [STORAGE_SCHEME]

    base_exceptions: type[Exception] | tuple[type[Exception], ...] = psycopg.Error

    def __init__(
        self, uri: str | None = None, wrap_exceptions: bool = False, **options: Any
    ) -> None:
        # The URI's authority is a marker only — real connection info comes
        # from settings.DATABASE_URL, the one source of truth for this
        # process's Postgres target (same DB the ORM uses, different driver).
        super().__init__(uri, wrap_exceptions=wrap_exceptions, **options)
        self._pool = ConnectionPool(_sync_dsn(), min_size=1, max_size=5, open=True)

    def incr(self, key: str, expiry: int, amount: int = 1) -> int:
        with self._pool.connection() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO auth_rate_limit_counters (key, count, expires_at)
                VALUES (%(key)s, %(amount)s, now() + %(expiry)s * interval '1 second')
                ON CONFLICT (key) DO UPDATE SET
                    count = CASE
                        WHEN auth_rate_limit_counters.expires_at <= now() THEN %(amount)s
                        ELSE auth_rate_limit_counters.count + %(amount)s
                    END,
                    expires_at = CASE
                        WHEN auth_rate_limit_counters.expires_at <= now()
                        THEN now() + %(expiry)s * interval '1 second'
                        ELSE auth_rate_limit_counters.expires_at
                    END
                RETURNING count
                """,
                {"key": key, "amount": amount, "expiry": expiry},
            )
            row = cur.fetchone()
            conn.commit()
            return row[0] if row else amount

    def get(self, key: str) -> int:
        with self._pool.connection() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT count FROM auth_rate_limit_counters"
                " WHERE key = %(key)s AND expires_at > now()",
                {"key": key},
            )
            row = cur.fetchone()
            return row[0] if row else 0

    def get_expiry(self, key: str) -> float:
        with self._pool.connection() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT EXTRACT(EPOCH FROM expires_at) FROM auth_rate_limit_counters"
                " WHERE key = %(key)s",
                {"key": key},
            )
            row = cur.fetchone()
            return float(row[0]) if row else time.time()

    def check(self) -> bool:
        try:
            with self._pool.connection() as conn, conn.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
            return True
        except psycopg.Error:
            return False

    def reset(self) -> int | None:
        with self._pool.connection() as conn, conn.cursor() as cur:
            cur.execute("TRUNCATE auth_rate_limit_counters")
            conn.commit()
        return None

    def clear(self, key: str) -> None:
        with self._pool.connection() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM auth_rate_limit_counters WHERE key = %(key)s", {"key": key})
            conn.commit()
