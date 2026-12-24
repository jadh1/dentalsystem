"""Treasury module event subscribers (financial architecture program, F6,
Task 14).

Reacts to ``payments``' own lifecycle events (``payment.recorded`` /
``payment.refunded``) to post the matching treasury leg(s) via the
plain, payload-only functions in ``posting.py``
(:func:`~app.modules.treasury.posting.post_payment_recorded` /
:func:`~app.modules.treasury.posting.post_payment_refunded`). Payload
only, same as ``posting.py`` itself: ``treasury`` stays
``manifest.depends = []`` and never imports ``payments.models`` — the
real event payload's shape (``payments/workflow.py:336-363`` for
``PAYMENT_RECORDED``, ``payments/workflow.py:613-628`` for
``PAYMENT_REFUNDED``) is the only contract.

Registered in
:class:`~app.modules.treasury.TreasuryModule.get_event_handlers`.

Both handlers below are **transactional** (ADR 0019): they declare
``db`` and run inside the publisher's own session, so a posting
failure propagates and rolls back the whole payment/refund, not just
the treasury side — this is the entire point of wiring these events at
all, matching ``posting.py``'s own "raise-not-swallow" module
docstring. ``payments/workflow.py``'s ``PAYMENT_RECORDED`` publish call
had to gain ``db=db`` as a prerequisite for this (it previously
published with no ``db=`` at all, since its only prior subscriber —
``notifications.on_payment_recorded`` — was own-session at the time);
``PAYMENT_REFUNDED`` already passed ``db=db`` and needed no change.
That pre-existing subscriber turned out to be the second instance of
the B34-TX bug class once this task made it concretely reachable
(registered before treasury, so its independent commit of a "payment
received" notification could survive a treasury posting failure that
rolled the payment itself back) — converted to transactional
(``begin_nested`` on this same session) the same day. See
``app/modules/payments/workflow.py:336-363`` and
``app/modules/notifications/handlers.py``'s ``on_payment_recorded``
docstring for the corresponding fix.

Neither handler catches anything: ``post_payment_recorded`` /
``post_payment_refunded``'s own exceptions (a routing failure, a
malformed payload, a genuine idempotency conflict) propagate uncaught.
Catching and logging here would silently detach the treasury ledger
from the payment it's supposed to mirror — exactly the "log-and-
continue on a posting failure" design this program already corrected
once elsewhere (see ``posting.py``'s own module docstring).

**F6 Task 23**: gains three more handlers for ``expenses``' own lifecycle
events (``EXPENSE_RECORDED``/``_CORRECTED``/``_REVERSED``), published by
``expenses/service.py`` since Task 22. Same payload-only, transactional,
raise-not-swallow shape as the payment handlers above — ``treasury``
still imports nothing from ``expenses.models``; the payload's shape
(documented on each ``posting.py`` function) is the only contract.
``TREASURY_FEE_RECORDED``/``_ADJUSTED``/``_REVERSED`` are the *other*
direction of this same relationship — ``treasury`` *publishes* those
(``settlement.py``, Tasks 15/18), and ``expenses``' own new
``events.py`` is what optionally subscribes to them; ``treasury`` never
subscribes to its own fee events.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from .posting import (
    post_expense_corrected,
    post_expense_recorded,
    post_expense_reversed,
    post_payment_recorded,
    post_payment_refunded,
)


async def on_payment_recorded(data: dict[str, Any], *, db: AsyncSession) -> None:
    """Post the matching ``TreasuryEntry`` for a recorded payment.

    Transactional: the return value is discarded — nothing downstream
    of the event path itself needs the posted entry, only its side
    effect (the row existing, idempotently, inside this transaction).
    """
    await post_payment_recorded(db, data)


async def on_payment_refunded(data: dict[str, Any], *, db: AsyncSession) -> None:
    """Post the treasury outflow leg(s) that fund a refund.

    Transactional, same reasoning as :func:`on_payment_recorded`. Never
    passes ``explicit_funding`` — that parameter is for a different,
    non-event-driven caller elsewhere in this program (an authorized
    operator overriding the cascade); the event-driven path always
    uses :func:`~app.modules.treasury.posting.post_payment_refunded`'s
    automatic three-tier cascade.
    """
    await post_payment_refunded(db, data)


async def on_expense_recorded(data: dict[str, Any], *, db: AsyncSession) -> None:
    """Post the matching ``TreasuryEntry`` for a paid expense (F6, Task 23).

    Transactional, same reasoning as :func:`on_payment_recorded`.
    """
    await post_expense_recorded(db, data)


async def on_expense_corrected(data: dict[str, Any], *, db: AsyncSession) -> None:
    """Reverse and repost the matching entries for a corrected expense
    (F6, Task 23). Transactional, same reasoning as
    :func:`on_payment_recorded`."""
    await post_expense_corrected(db, data)


async def on_expense_reversed(data: dict[str, Any], *, db: AsyncSession) -> None:
    """Post the matching reversal ``TreasuryEntry`` for an expense that
    stopped being posted (deleted, or flipped back to unpaid) (F6, Task
    23). Transactional, same reasoning as :func:`on_payment_recorded`."""
    await post_expense_reversed(db, data)
