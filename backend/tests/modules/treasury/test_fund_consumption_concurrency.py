"""``fn_check_fund_consumption_bounds()`` must actually serialize two
concurrent consumptions against the same source entry — not merely reject
over-consumption when the two arrive one after the other (financial
architecture program, F6, migration ``tre_0008``).

**The claim under test.** The trigger reads the source ``treasury_entries``
row ``FOR NO KEY UPDATE`` *before* summing the existing ledger. Without
that lock the invariant it exists to enforce is not actually enforced
under concurrency: under READ COMMITTED, two transactions inserting at the
same instant would each take their own snapshot of
``SELECT SUM(amount) FROM fund_consumptions``, both read the same stale
total, both compute a non-negative ``remaining``, and both commit — leaving
120.000 consumed against a 100.000 source entry, with no error anywhere.
``tre_0008``'s own docstring, ``treasury/CLAUDE.md``, and the function's
inline comment all assert this is handled; this file is what makes that a
*proven* claim rather than prose. (Convention this follows: root
``CLAUDE.md``'s ``begin_nested()`` section, ``test_organization_currency_
concurrency.py``, and ``uq_treatment_reversal_treatment``'s own race test —
a concurrency-correctness claim in this codebase gets a real
two-connection test.)

**Why real, independent connections and real Alembic.** Two reasons, both
load-bearing:

1. A same-session simulation cannot reach this risk at all — the race only
   exists *between* transactions, so both halves need their own real
   Postgres connection with their own transaction and their own snapshot.
   (Same reasoning, written out at length, as
   ``test_notifications_gateway.py::test_concurrent_settings_creation_
   never_rolls_back_the_callers_earlier_work``.)
2. The trigger and its function are created by raw SQL inside
   ``tre_0008``'s ``op.execute(...)``. The shared ``db_session`` fixture
   builds its schema via ``Base.metadata.create_all()``, which has no
   notion of either — a test against it would silently pass with nothing
   ever firing (the exact trap ``test_organization_currency_concurrency
   .py``'s module docstring documents, where the first version of that
   test "passed" while proving nothing). So this drives a real
   ``alembic upgrade heads`` instead.

Marked ``alembic_roundtrip`` and excluded from the default pytest run
(same policy as its siblings) — it needs the real migrated schema.
Unlike ``whatsapp_kapso``'s 90-connection load test, this needs exactly
**two** connections, so this sandbox's documented ``db_test`` memory
ceiling does not apply to it.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
import time
import uuid
from decimal import Decimal
from pathlib import Path

import asyncpg
import pytest

from app.config import settings

pytestmark = pytest.mark.alembic_roundtrip

BACKEND_ROOT = Path(__file__).resolve().parents[3]
ALEMBIC_INI = BACKEND_ROOT / "alembic.ini"

# A holds its transaction open this long after inserting, so B is
# guaranteed to arrive while A is still uncommitted — the only window in
# which the race exists at all.
HOLD_SECONDS = 1.0
# B is started this far behind A, so "which one wins" is deterministic and
# the blocking assertion below has a fixed reference point. The outcome
# assertions themselves are written order-independently anyway.
HEAD_START_SECONDS = 0.3


def _alembic(*args: str) -> None:
    subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(ALEMBIC_INI), *args],
        cwd=BACKEND_ROOT,
        check=True,
    )


def _dsn() -> str:
    return settings.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")


async def _seed(entry_amount: str) -> dict[str, uuid.UUID]:
    """One organization → clinic → card-clearing account → one *pending*
    ``treasury_entries`` row of ``entry_amount``, the fund both halves of
    the race will try to draw from.

    ``organization_id`` is populated because the real migrated schema has
    it NOT NULL (migration 0011) — unlike the ``create_all()`` test schema,
    where it is deliberately left nullable (see ``Clinic``'s own comment).
    """
    conn = await asyncpg.connect(_dsn())
    try:
        org_id = uuid.uuid4()
        clinic_id = uuid.uuid4()
        account_id = uuid.uuid4()
        entry_id = uuid.uuid4()
        await conn.execute(
            "INSERT INTO organizations (id, name, base_currency, created_at, updated_at) "
            "VALUES ($1, $2, 'USD', now(), now())",
            org_id,
            f"Fund Consumption Race Org {uuid.uuid4().hex[:8]}",
        )
        await conn.execute(
            "INSERT INTO clinics "
            "(id, organization_id, name, tax_id, timezone, address, settings, "
            "created_at, updated_at) "
            "VALUES ($1, $2, $3, $4, 'Asia/Beirut', '{}', '{}', now(), now())",
            clinic_id,
            org_id,
            "Fund Consumption Race Clinic",
            f"B{uuid.uuid4().int % 10**8:08d}",
        )
        await conn.execute(
            "INSERT INTO treasury_accounts "
            "(id, clinic_id, name, kind, opening_balance, is_active, currency, "
            "is_default, created_at, updated_at) "
            "VALUES ($1, $2, $3, 'card_clearing', 0, true, 'USD', false, now(), now())",
            account_id,
            clinic_id,
            f"Clearing {uuid.uuid4().hex[:8]}",
        )
        await conn.execute(
            "INSERT INTO treasury_entries "
            "(id, clinic_id, account_id, group_id, kind, amount, at, status, "
            "source_type, source_id, created_at, updated_at) "
            "VALUES ($1, $2, $3, $4, 'transfer_in', $5, now(), 'pending', "
            "'payment', $6, now(), now())",
            entry_id,
            clinic_id,
            account_id,
            uuid.uuid4(),
            Decimal(entry_amount),
            uuid.uuid4(),
        )
        return {
            "organization_id": org_id,
            "clinic_id": clinic_id,
            "account_id": account_id,
            "entry_id": entry_id,
        }
    finally:
        await conn.close()


async def _cleanup(ctx: dict[str, uuid.UUID]) -> None:
    """Remove this test's own rows. Deletion order matters: both
    ``fund_consumptions.source_entry_id`` and ``treasury_entries
    .account_id`` are ON DELETE RESTRICT, so children go first."""
    conn = await asyncpg.connect(_dsn())
    try:
        await conn.execute(
            "DELETE FROM fund_consumptions WHERE source_entry_id = $1", ctx["entry_id"]
        )
        await conn.execute("DELETE FROM treasury_entries WHERE id = $1", ctx["entry_id"])
        await conn.execute("DELETE FROM treasury_accounts WHERE id = $1", ctx["account_id"])
        await conn.execute("DELETE FROM clinics WHERE id = $1", ctx["clinic_id"])
        await conn.execute("DELETE FROM organizations WHERE id = $1", ctx["organization_id"])
    finally:
        await conn.close()


async def _consumed_total(entry_id: uuid.UUID) -> Decimal:
    conn = await asyncpg.connect(_dsn())
    try:
        return await conn.fetchval(
            "SELECT COALESCE(SUM(amount), 0) FROM fund_consumptions WHERE source_entry_id = $1",
            entry_id,
        )
    finally:
        await conn.close()


async def _attempt_consumption(
    ctx: dict[str, uuid.UUID],
    *,
    amount: str,
    delay_before_start: float,
    hold_after_insert: float,
    label: str,
    results: dict[str, dict[str, object]],
) -> None:
    """One half of the race, on its own connection and its own
    transaction: insert a ``FundConsumption``, optionally hold the
    transaction open, then commit. Records what happened and when,
    instead of raising — the assertions live in the test body."""
    if delay_before_start:
        await asyncio.sleep(delay_before_start)
    conn = await asyncpg.connect(_dsn())
    try:
        tr = conn.transaction()
        await tr.start()
        started_at = time.monotonic()
        try:
            await conn.execute(
                "INSERT INTO fund_consumptions "
                "(id, clinic_id, source_entry_id, consumer_type, consumer_id, amount, "
                "consumed_at, created_at, updated_at) "
                "VALUES ($1, $2, $3, 'settlement', $4, $5, now(), now(), now())",
                uuid.uuid4(),
                ctx["clinic_id"],
                ctx["entry_id"],
                uuid.uuid4(),
                Decimal(amount),
            )
        except asyncpg.PostgresError as exc:
            resolved_at = time.monotonic()
            await tr.rollback()
            results[label] = {
                "outcome": "rejected",
                "error": str(exc),
                "started_at": started_at,
                "resolved_at": resolved_at,
            }
            return
        insert_returned_at = time.monotonic()
        if hold_after_insert:
            await asyncio.sleep(hold_after_insert)
        await tr.commit()
        results[label] = {
            "outcome": "committed",
            "error": None,
            "started_at": started_at,
            "resolved_at": insert_returned_at,
            "committed_at": time.monotonic(),
        }
    finally:
        await conn.close()


def test_fund_consumption_bounds_trigger_exists() -> None:
    """Cheap sanity check before the real concurrency proof below, same
    shape as ``test_organization_currency_lock_triggers_exist``: confirms
    ``tre_0008``'s function *and* trigger actually landed on this
    database, so a failure in the race test below can't be misread as
    "the trigger was never created" rather than "the trigger exists but
    doesn't serialize correctly"."""
    _alembic("upgrade", "heads")

    async def _check() -> tuple[list[str], list[str]]:
        conn = await asyncpg.connect(_dsn())
        try:
            functions = [
                r["proname"]
                for r in await conn.fetch(
                    "SELECT proname FROM pg_proc WHERE proname = 'fn_check_fund_consumption_bounds'"
                )
            ]
            triggers = [
                r["tgname"]
                for r in await conn.fetch(
                    "SELECT tgname FROM pg_trigger WHERE tgname = "
                    "'trg_check_fund_consumption_bounds' "
                    "AND tgrelid = 'fund_consumptions'::regclass"
                )
            ]
            return functions, triggers
        finally:
            await conn.close()

    functions, triggers = asyncio.run(_check())
    assert functions == ["fn_check_fund_consumption_bounds"]
    assert triggers == ["trg_check_fund_consumption_bounds"]


def test_two_concurrent_consumptions_cannot_jointly_over_consume_one_source_entry() -> None:
    """The core proof. A 100.000 source entry; two *independent*
    connections each try to consume 60.000 at the same time, while the
    first is still uncommitted.

    Expected values, computed independently of the trigger: 60 + 60 = 120
    > 100, so the two are jointly impossible — exactly one must succeed
    and the ledger must end at 60.000, never 120.000. Without the
    ``FOR NO KEY UPDATE`` lock both would commit: each would read
    ``SUM = 0`` from its own READ COMMITTED snapshot and compute
    ``remaining = 100 - (0 + 60) = 40``, which passes.

    Three independent assertions, because the outcome alone is weaker
    evidence than it looks (a trigger with no lock at all could still
    produce one rejection if the two happened to be scheduled far enough
    apart): the outcome, the **persisted** total re-read on a fresh
    connection, and the *timing* — the loser must have been blocked for
    roughly the hold duration, which is only possible if it genuinely
    waited on the winner's row lock rather than failing instantly on an
    already-committed total.
    """
    _alembic("upgrade", "heads")
    ctx = asyncio.run(_seed("100.000"))
    results: dict[str, dict[str, object]] = {}

    async def _run() -> None:
        await asyncio.gather(
            _attempt_consumption(
                ctx,
                amount="60.000",
                delay_before_start=0.0,
                hold_after_insert=HOLD_SECONDS,
                label="a",
                results=results,
            ),
            _attempt_consumption(
                ctx,
                amount="60.000",
                delay_before_start=HEAD_START_SECONDS,
                hold_after_insert=0.0,
                label="b",
                results=results,
            ),
        )

    try:
        asyncio.run(_run())

        assert set(results) == {"a", "b"}
        outcomes = sorted(str(r["outcome"]) for r in results.values())
        assert outcomes == ["committed", "rejected"], (
            "exactly one of two jointly-impossible concurrent consumptions must "
            f"succeed, got {outcomes} — results: {results}"
        )

        loser = next(r for r in results.values() if r["outcome"] == "rejected")
        assert "over-consumption" in str(loser["error"]), (
            "the losing consumption must be refused by the bounds trigger itself, "
            f"not by some unrelated error: {loser['error']}"
        )

        total = asyncio.run(_consumed_total(ctx["entry_id"]))
        assert total == Decimal("60.000"), (
            f"ledger ended at {total} against a 100.000 source entry — 120.000 "
            "would mean both consumptions committed and the invariant was never "
            "actually enforced"
        )

        # The timing half: the loser's INSERT must have been parked on the
        # winner's row lock for ~HOLD_SECONDS. If it had not blocked at
        # all, it would have resolved within milliseconds of starting.
        blocked_for = float(loser["resolved_at"]) - float(loser["started_at"])  # type: ignore[arg-type]
        assert blocked_for >= HOLD_SECONDS - HEAD_START_SECONDS - 0.15, (
            f"the losing consumption resolved {blocked_for:.3f}s after it started — "
            f"expected it to block for ~{HOLD_SECONDS - HEAD_START_SECONDS:.1f}s on "
            "the winner's FOR NO KEY UPDATE row lock. Resolving immediately means "
            "it was never serialized at all and only happened to lose"
        )
    finally:
        asyncio.run(_cleanup(ctx))


def test_two_concurrent_consumptions_that_fit_are_both_accepted() -> None:
    """The lock must serialize without *over*-rejecting: 60.000 + 40.000 =
    100.000 exactly fits a 100.000 source entry, so two concurrent
    consumptions of those amounts must both commit (the second simply
    waits for the first) and the ledger must end at exactly 100.000 —
    fully drawn, nothing lost to rounding, no spurious deadlock or
    serialization failure.

    Without this companion case, the test above would still pass against
    a trigger that rejected *every* concurrent second insert for the
    wrong reason.
    """
    _alembic("upgrade", "heads")
    ctx = asyncio.run(_seed("100.000"))
    results: dict[str, dict[str, object]] = {}

    async def _run() -> None:
        await asyncio.gather(
            _attempt_consumption(
                ctx,
                amount="60.000",
                delay_before_start=0.0,
                hold_after_insert=HOLD_SECONDS,
                label="a",
                results=results,
            ),
            _attempt_consumption(
                ctx,
                amount="40.000",
                delay_before_start=HEAD_START_SECONDS,
                hold_after_insert=0.0,
                label="b",
                results=results,
            ),
        )

    try:
        asyncio.run(_run())

        assert set(results) == {"a", "b"}
        assert [r["outcome"] for r in results.values()] == ["committed", "committed"], (
            f"both consumptions fit within the source entry: {results}"
        )

        total = asyncio.run(_consumed_total(ctx["entry_id"]))
        assert total == Decimal("100.000"), (
            f"ledger ended at {total} — 60.000 + 40.000 must draw the 100.000 "
            "source entry down to exactly zero remaining"
        )

        # Same timing evidence from the other direction: the second insert
        # was genuinely serialized behind the first (it waited), and still
        # succeeded.
        second = results["b"]
        blocked_for = float(second["resolved_at"]) - float(second["started_at"])  # type: ignore[arg-type]
        assert blocked_for >= HOLD_SECONDS - HEAD_START_SECONDS - 0.15, (
            f"the second consumption resolved {blocked_for:.3f}s after it started — "
            "expected it to wait on the first's row lock before succeeding"
        )
    finally:
        asyncio.run(_cleanup(ctx))
