"""AccountRoutingService — which ``TreasuryAccount`` a payment method's
money actually lands in.

``METHOD_TO_KIND`` is the complete, deliberately-explicit routing table
from a ``payments.PAYMENT_METHODS`` value to a ``TreasuryAccount.kind``.
Every entry is a considered decision, not a default fallthrough — read
each one before adding a new payment method anywhere in the codebase:

- ``"cash"`` → ``"cash"``. The direct case.
- ``"card"`` → ``"card_clearing"``. A card payment is pending-settlement
  money (see ``CardSettlement``/``FundConsumption`` in ``models.py``) —
  it lands in a *clearing* account, not straight into ``bank``, until a
  later settlement task actually confirms the payout.
- ``"bank_transfer"`` / ``"direct_debit"`` → ``"bank"``, but **not
  directly reachable through this table today**: both methods actually
  route through the staged-collection mechanism a later F6 task builds
  (a pending/confirmed holding state before the money is ever treated as
  settled cash) — this mapping is what they resolve to *once confirmed*
  by that mechanism, not what happens at the moment the payment is
  recorded.
- ``"insurance"`` / ``"upi"`` / ``"netbanking"`` → ``"bank"``, confirmed
  **immediately** — but only when recording an actual, verified receipt
  of funds. This is explicitly not a claims-tracking feature: this
  system has no mechanism for tracking an insurance claim's lifecycle
  (submitted → adjudicated → paid), so routing an insurance payment here
  assumes the money has genuinely already arrived, exactly like a UPI or
  netbanking transfer confirmation would.
- ``"other"`` → ``"bank"``, confirmed immediately. Its risk profile is
  genuinely unknowable — "other" exists precisely because the real
  settlement behaviour of whatever method a clinic picked isn't modeled
  by any of the methods above. That is stated here plainly rather than
  silently defaulted to ``"bank"`` without comment.

``list_eligible_accounts``/``resolve_account``/``_create_default_account``
implement the actual routing + just-in-time default-account creation,
with ``_create_default_account`` serialized via a deterministic Postgres
advisory lock (``func.hashtextextended``, the same idiom as
``core/utils/currency.py``'s ``lock_organization_currency_change`` —
never Python's built-in ``hash()``, which is per-process-salted and does
not agree across two different processes/connections) so two concurrent
callers that both see zero eligible accounts can never create two
competing defaults.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import TreasuryAccount
from .service import TreasuryService

#: payments.PAYMENT_METHODS value → TreasuryAccount.kind. See the module
#: docstring above for the reasoning behind every entry.
METHOD_TO_KIND: dict[str, str] = {
    "cash": "cash",
    "card": "card_clearing",
    "bank_transfer": "bank",
    "direct_debit": "bank",
    "insurance": "bank",
    "upi": "bank",
    "netbanking": "bank",
    "other": "bank",
}

#: expenses.EXPENSE_METHODS value -> TreasuryAccount.kind (F6 Task 23).
#: Deliberately a separate table from METHOD_TO_KIND above, never a
#: lookup into ``payments.PAYMENT_METHODS`` — ``expenses.EXPENSE_METHODS``
#: describes how a *clinic pays a vendor/rent/payroll*, a different set
#: of real-world methods from how a *patient pays the clinic*
#: (expenses/CLAUDE.md's own "Data model" section, and
#: expenses/models.py's own module comment, already state this for the
#: same reason). ``"cash"`` is the direct case. Every other
#: method (``bank_transfer``/``card``/``check``/``other``) resolves to
#: ``"bank"``, confirmed immediately: unlike an *incoming* card payment
#: (pending-settlement money — see ``METHOD_TO_KIND["card"]`` above), an
#: *outgoing* expense paid by card/check/transfer debits a real bank
#: account the moment it's recorded, with no clearing delay to model.
#: ``"other"``'s risk profile is stated plainly as unknowable, same
#: reasoning as ``METHOD_TO_KIND["other"]``.
EXPENSE_METHOD_TO_KIND: dict[str, str] = {
    "cash": "cash",
    "bank_transfer": "bank",
    "card": "bank",
    "check": "bank",
    "other": "bank",
}


async def list_eligible_accounts(
    db: AsyncSession, clinic_id: UUID, kind: str, currency: str
) -> list[TreasuryAccount]:
    """Active accounts for this clinic/kind/currency combination."""
    stmt = select(TreasuryAccount).where(
        TreasuryAccount.clinic_id == clinic_id,
        TreasuryAccount.kind == kind,
        TreasuryAccount.currency == currency,
        TreasuryAccount.is_active.is_(True),
    )
    return list((await db.execute(stmt)).scalars().all())


async def resolve_account(
    db: AsyncSession,
    clinic_id: UUID,
    kind: str,
    currency: str,
    override_account_id: UUID | None = None,
    caller_can_override: bool = False,
) -> TreasuryAccount:
    """Pick the ``TreasuryAccount`` a confirmed movement of this
    kind/currency should post against.

    An explicit ``override_account_id`` is only ever honored from an
    authorized caller (``caller_can_override=True``), and even then only
    when the named account is active, belongs to this same clinic, and
    matches both ``kind`` and ``currency`` — any mismatch is a
    :class:`ValueError`, never a silent fallback to automatic routing.

    Without an override, routing is automatic: a single eligible account
    is used as-is; zero eligible accounts triggers just-in-time default
    creation (:func:`_create_default_account`); more than one requires
    exactly one of them to be flagged ``is_default`` — anything else is a
    data-integrity state this code defends against but should not
    normally occur, and also raises :class:`ValueError`.
    """
    if override_account_id is not None:
        if not caller_can_override:
            raise ValueError("Caller is not authorized to override automatic account routing")
        account = await db.get(TreasuryAccount, override_account_id)
        if (
            account is None
            or account.clinic_id != clinic_id
            or not account.is_active
            or account.kind != kind
            or account.currency != currency
        ):
            raise ValueError(
                f"Account {override_account_id} is not a valid override target for "
                f"clinic={clinic_id} kind={kind!r} currency={currency!r} "
                "(must be active, same clinic, same kind, same currency)"
            )
        return account

    eligible = await list_eligible_accounts(db, clinic_id, kind, currency)
    if len(eligible) == 1:
        return eligible[0]
    if not eligible:
        return await _create_default_account(db, clinic_id, kind, currency)
    for account in eligible:
        if account.is_default:
            return account
    raise ValueError(
        f"Multiple eligible accounts for clinic={clinic_id} kind={kind!r} "
        f"currency={currency!r} but none is flagged is_default — data integrity issue"
    )


async def _create_default_account(
    db: AsyncSession, clinic_id: UUID, kind: str, currency: str
) -> TreasuryAccount:
    """Just-in-time creation of the routing-default account for a
    clinic/kind/currency combination that currently has none.

    Takes a deterministic Postgres advisory transaction lock, keyed on
    the exact combination, *before* re-checking eligibility — this is
    what closes the race where two concurrent callers both observe zero
    eligible accounts and both attempt to create one. The lock is held
    for the remainder of the caller's transaction (``pg_advisory_xact_
    lock`` releases automatically on commit/rollback), so a second
    concurrent caller blocks here until the first either commits (and
    this re-check then finds the account it just created) or rolls back
    (and this re-check still finds nothing, so this caller creates it).
    """
    await db.execute(
        select(
            func.pg_advisory_xact_lock(func.hashtextextended(f"{clinic_id}:{kind}:{currency}", 0))
        )
    )
    eligible = await list_eligible_accounts(db, clinic_id, kind, currency)
    if eligible:
        return eligible[0]
    return await TreasuryService.create_account(
        db,
        clinic_id,
        {
            "name": f"Default {kind} ({currency})",
            "kind": kind,
            "currency": currency,
            "is_default": True,
        },
    )
