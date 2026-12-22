"""Financial architecture program F2 correction (2026-12-17): the
organization-currency-change advisory lock must actually serialize
against every financial writer, not just against itself.

``lock_organization_currency_change`` (``core/utils/currency.py``)
takes ``pg_advisory_xact_lock`` — before this correction, nothing else
in the codebase ever took that same lock, so it only ever contended
with a second, concurrent currency-change request; a real financial
write (a payment, an issued invoice, an accepted budget, an expense, a
treasury entry, an earned entry) could land in the race window between
the base-currency check and the change with no serialization at all.

The fix is a shared Postgres trigger function
(``fn_lock_org_currency_change()``, migration ``0025`` + one trigger
per table in each owning module's own branch — ``pay_0006``,
``bil_0008``, ``bud_0005``, ``exp_0003``, ``tre_0002``) that makes every
insert into one of the six financial-activity tables take a **shared**
advisory lock on the same key before proceeding.

**Why this test drives Alembic directly instead of using the shared
``db_session`` fixture**: ``db_session`` builds its schema via
``Base.metadata.create_all()`` (ORM model reflection) — which has no
notion of a raw-SQL Postgres function or trigger defined inside an
Alembic migration's ``op.execute(...)``. A trigger created only by a
migration is invisible to a ``create_all()``-built test database, so a
test against ``db_session`` would silently pass with the trigger never
firing at all (confirmed directly: this was the first version of this
test, and it "passed" — actually proving nothing — for exactly this
reason before being rewritten to run against a properly migrated
database). This mirrors ``test_organization_currency_migration.py``'s
own reasoning for driving Alembic via subprocess against the real test
database, with raw ``asyncpg`` for setup — not achievable through
``db_session``.

Marked ``alembic_roundtrip`` and excluded from the default pytest run
(same policy as its siblings) — it depends on the real migrated schema,
not the ORM-reflected one.
"""

from __future__ import annotations

import asyncio
import subprocess
import time
import uuid
from datetime import date
from pathlib import Path

import asyncpg
import pytest

from app.config import settings

pytestmark = pytest.mark.alembic_roundtrip

BACKEND_ROOT = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_ROOT / "alembic.ini"


def _alembic(*args: str) -> None:
    subprocess.run(["alembic", "-c", str(ALEMBIC_INI), *args], cwd=BACKEND_ROOT, check=True)


def _dsn() -> str:
    return settings.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")


async def _seed() -> dict[str, uuid.UUID]:
    conn = await asyncpg.connect(_dsn())
    try:
        org_id = uuid.uuid4()
        clinic_id = uuid.uuid4()
        user_id = uuid.uuid4()
        patient_id = uuid.uuid4()
        await conn.execute(
            "INSERT INTO organizations (id, name, base_currency, created_at, updated_at) "
            "VALUES ($1, $2, 'USD', now(), now())",
            org_id,
            "Currency Concurrency Test Org",
        )
        await conn.execute(
            "INSERT INTO clinics "
            "(id, organization_id, name, tax_id, timezone, address, settings, "
            "created_at, updated_at) "
            "VALUES ($1, $2, $3, $4, 'UTC', '{}', '{}', now(), now())",
            clinic_id,
            org_id,
            "Currency Concurrency Test Clinic",
            f"B{uuid.uuid4().int % 10**8:08d}",
        )
        await conn.execute(
            "INSERT INTO users "
            "(id, email, password_hash, first_name, last_name, is_active, "
            "token_version, created_at, updated_at) "
            "VALUES ($1, $2, 'x', 'Conc', 'Tester', true, 0, now(), now())",
            user_id,
            f"currency-concurrency-{uuid.uuid4().hex[:8]}@example.com",
        )
        await conn.execute(
            "INSERT INTO patients "
            "(id, clinic_id, first_name, last_name, status, preferred_language, "
            "do_not_contact, created_at, updated_at) "
            "VALUES ($1, $2, 'Conc', 'Patient', 'active', 'en', false, now(), now())",
            patient_id,
            clinic_id,
        )
        return {
            "organization_id": org_id,
            "clinic_id": clinic_id,
            "user_id": user_id,
            "patient_id": patient_id,
        }
    finally:
        await conn.close()


async def _hold_exclusive_lock(
    org_id: uuid.UUID, hold_seconds: float, acquired_at: list[float]
) -> None:
    conn = await asyncpg.connect(_dsn())
    try:
        tr = conn.transaction()
        await tr.start()
        await conn.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended("
            "'organization_currency_change:' || $1, 0))",
            str(org_id),
        )
        acquired_at.append(time.monotonic())
        await asyncio.sleep(hold_seconds)
        await tr.commit()
    finally:
        await conn.close()


def test_organization_currency_lock_triggers_exist() -> None:
    """Cheap sanity check before the real concurrency proof below:
    confirms migration 0025 + its module-branch triggers actually
    landed on this database, so a failure in the timing test below can't
    be mistaken for "triggers were never created" vs. "triggers exist
    but don't block correctly". GitHub #195 added
    ``trg_lock_currency_treasury_accounts`` — an account's
    ``opening_balance`` is real funded money with no corresponding
    ``treasury_entries`` row, so it needed its own trigger alongside
    the movements-only one."""
    _alembic("upgrade", "heads")

    async def _check() -> list[str]:
        conn = await asyncpg.connect(_dsn())
        try:
            rows = await conn.fetch(
                "SELECT DISTINCT trigger_name FROM information_schema.triggers "
                "WHERE trigger_name LIKE 'trg_lock_currency_%' ORDER BY trigger_name"
            )
            return [r["trigger_name"] for r in rows]
        finally:
            await conn.close()

    names = asyncio.run(_check())
    assert names == [
        "trg_lock_currency_budgets",
        "trg_lock_currency_expenses",
        "trg_lock_currency_invoices",
        "trg_lock_currency_patient_earned_entries",
        "trg_lock_currency_payments",
        "trg_lock_currency_treasury_accounts",
        "trg_lock_currency_treasury_entries",
    ]


def test_payment_insert_blocks_while_currency_change_lock_is_held() -> None:
    _alembic("upgrade", "heads")
    ctx = asyncio.run(_seed())

    hold_seconds = 1.0
    acquired_at: list[float] = []
    completed_at: list[float] = []

    async def _insert_payment() -> None:
        await asyncio.sleep(0.3)  # head start so the holder locks first
        conn = await asyncpg.connect(_dsn())
        try:
            tr = conn.transaction()
            await tr.start()
            await conn.execute(
                "INSERT INTO payments "
                "(id, clinic_id, patient_id, amount, currency, base_currency_equivalent, "
                "method, payment_date, recorded_by, created_at, updated_at) "
                "VALUES ($1, $2, $3, 10.00, 'USD', 10.00, 'cash', $4, $5, now(), now())",
                uuid.uuid4(),
                ctx["clinic_id"],
                ctx["patient_id"],
                date.today(),
                ctx["user_id"],
            )
            await tr.commit()
            completed_at.append(time.monotonic())
        finally:
            await conn.close()

    async def _run() -> None:
        await asyncio.gather(
            _hold_exclusive_lock(ctx["organization_id"], hold_seconds, acquired_at),
            _insert_payment(),
        )

    asyncio.run(_run())

    assert len(acquired_at) == 1
    assert len(completed_at) == 1
    elapsed = completed_at[0] - acquired_at[0]
    assert elapsed >= hold_seconds - 0.15, (
        f"payment insert completed {elapsed:.3f}s after the exclusive lock was "
        f"acquired — expected it to block for ~{hold_seconds}s, proving the "
        "shared-lock trigger did not actually serialize against the "
        "currency-change lock"
    )


def test_funded_treasury_account_insert_blocks_while_currency_change_lock_is_held() -> None:
    """GitHub #195: same proof as the payment test above, for a newly
    created treasury account with a nonzero opening_balance — real
    funded money with no corresponding treasury_entries row, so it
    needed its own trigger (tre_0005) rather than relying on the
    movements-only one from tre_0002."""
    _alembic("upgrade", "heads")
    ctx = asyncio.run(_seed())

    hold_seconds = 1.0
    acquired_at: list[float] = []
    completed_at: list[float] = []

    async def _insert_funded_account() -> None:
        await asyncio.sleep(0.3)  # head start so the holder locks first
        conn = await asyncpg.connect(_dsn())
        try:
            tr = conn.transaction()
            await tr.start()
            await conn.execute(
                "INSERT INTO treasury_accounts "
                "(id, clinic_id, name, kind, opening_balance, is_active, "
                "created_at, updated_at) "
                "VALUES ($1, $2, 'Caja inicial', 'cash', 1000.00, true, now(), now())",
                uuid.uuid4(),
                ctx["clinic_id"],
            )
            await tr.commit()
            completed_at.append(time.monotonic())
        finally:
            await conn.close()

    async def _run() -> None:
        await asyncio.gather(
            _hold_exclusive_lock(ctx["organization_id"], hold_seconds, acquired_at),
            _insert_funded_account(),
        )

    asyncio.run(_run())

    assert len(acquired_at) == 1
    assert len(completed_at) == 1
    elapsed = completed_at[0] - acquired_at[0]
    assert elapsed >= hold_seconds - 0.15, (
        f"funded account insert completed {elapsed:.3f}s after the exclusive lock "
        f"was acquired — expected it to block for ~{hold_seconds}s, proving the "
        "accounts trigger did not actually serialize against the currency-change "
        "lock"
    )


def test_invoice_issuance_blocks_while_draft_invoice_creation_does_not() -> None:
    """Same proof for the conditional (status-gated) trigger on
    ``invoices``: creating a DRAFT invoice must complete immediately
    (unblocked — a draft isn't financial activity, matching
    ``organization_has_financial_activity``'s own ``status <> 'draft'``
    condition), while transitioning that same invoice to ``issued``
    must block on the held exclusive lock exactly like the other
    tables."""
    _alembic("upgrade", "heads")
    ctx = asyncio.run(_seed())
    hold_seconds = 1.0

    async def _create_draft_invoice() -> tuple[uuid.UUID, float]:
        conn = await asyncpg.connect(_dsn())
        try:
            invoice_id = uuid.uuid4()
            t0 = time.monotonic()
            tr = conn.transaction()
            await tr.start()
            await conn.execute(
                "INSERT INTO invoices "
                "(id, clinic_id, patient_id, status, payment_term_days, subtotal, "
                "total_discount, total_tax, total, pdf_stale, created_by, "
                "created_at, updated_at) "
                "VALUES ($1, $2, $3, 'draft', 30, 0, 0, 0, 0, false, $4, now(), now())",
                invoice_id,
                ctx["clinic_id"],
                ctx["patient_id"],
                ctx["user_id"],
            )
            await tr.commit()
            return invoice_id, time.monotonic() - t0
        finally:
            await conn.close()

    invoice_id, draft_elapsed = asyncio.run(_create_draft_invoice())
    # A draft insert takes the WHEN (NEW.status <> 'draft') branch's
    # condition to false — no lock attempt at all, so it must be fast
    # regardless of any other lock state in the system.
    assert draft_elapsed < 0.5, f"draft invoice insert took {draft_elapsed:.3f}s unblocked"

    acquired_at: list[float] = []
    completed_at: list[float] = []

    async def _issue_invoice() -> None:
        await asyncio.sleep(0.3)
        conn = await asyncpg.connect(_dsn())
        try:
            tr = conn.transaction()
            await tr.start()
            await conn.execute("UPDATE invoices SET status = 'issued' WHERE id = $1", invoice_id)
            await tr.commit()
            completed_at.append(time.monotonic())
        finally:
            await conn.close()

    async def _run() -> None:
        await asyncio.gather(
            _hold_exclusive_lock(ctx["organization_id"], hold_seconds, acquired_at),
            _issue_invoice(),
        )

    asyncio.run(_run())

    elapsed = completed_at[0] - acquired_at[0]
    assert elapsed >= hold_seconds - 0.15, (
        f"invoice issuance completed {elapsed:.3f}s after the exclusive lock was "
        f"acquired — expected it to block for ~{hold_seconds}s"
    )
