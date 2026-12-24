"""Expenses module event subscribers (financial architecture program, F6,
Task 23).

Reacts to ``treasury``'s own ``TREASURY_FEE_RECORDED``/``_ADJUSTED``/
``_REVERSED`` events (``treasury/settlement.py``'s
``SettlementService.confirm_settlement``/``reverse_settlement``) to
keep a reportable, ``source_ref``-tagged ``Expense`` row in sync with a
card-processor settlement fee — via the internal, non-public functions
in ``service.py`` (:func:`~app.modules.expenses.service.record_fee_expense`
/ :func:`~app.modules.expenses.service.reduce_fee_expense`) that
deliberately bypass ``ExpenseService``'s own ``SystemGeneratedExpenseError``
guard (Task 22) — this is the one legal path that guard exists to carve
out.

Payload-only, zero-``depends``, same shape as ``treasury/events.py``'s
own handlers: this module never imports ``treasury.models`` — the real
event payloads' shapes (documented on each ``service.py`` function) are
the only contract. ``expenses.manifest.depends`` stays ``[]`` except
``media``.

Registered in
:class:`~app.modules.expenses.ExpensesModule.get_event_handlers`.

All three handlers are **transactional** (ADR 0019): they declare
``db`` and run inside the publisher's own session. Unlike
``treasury/events.py``'s payment handlers, a failure here rolling back
the *settlement* confirmation/reversal would be the wrong blast radius
for what is, by design, a pure reporting artifact — but this program's
own raise-not-swallow convention (root ``CLAUDE.md``) still applies:
these handlers catch nothing themselves, trusting
``record_fee_expense``/``reduce_fee_expense`` to already be narrowly
scoped (an `IntegrityError` recovered as an idempotent replay, nothing
else) rather than adding a second, duplicate safety net here.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from .service import record_fee_expense, reduce_fee_expense


async def on_treasury_fee_recorded(data: dict[str, Any], *, db: AsyncSession) -> None:
    """Create the reportable fee-expense row for a newly-confirmed
    settlement. Transactional: the return value is discarded — nothing
    downstream of the event path itself needs the created row, only its
    side effect."""
    await record_fee_expense(db, data)


async def on_treasury_fee_adjusted(data: dict[str, Any], *, db: AsyncSession) -> None:
    """Reduce the reportable fee-expense row by a partial fee waiver.
    Transactional, same reasoning as :func:`on_treasury_fee_recorded`."""
    await reduce_fee_expense(db, data)


async def on_treasury_fee_reversed(data: dict[str, Any], *, db: AsyncSession) -> None:
    """Reduce (to zero — soft-deleting it) the reportable fee-expense
    row for a fully-reversed settlement fee. Transactional, same
    reasoning as :func:`on_treasury_fee_recorded`."""
    await reduce_fee_expense(db, data)
