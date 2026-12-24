"""ReconciliationService — activation-cutoff-scoped gap detection and
resolution (financial architecture program, F6, Tasks 28/29).

**A real, scoped dependency exception, decided directly, documented
here rather than silently assumed.** Detecting "a payment/refund that
should have been posted to treasury but wasn't" structurally requires
reading ``payments.models.Payment``/``Refund`` — there is no way to
reconcile what treasury's own ledger is *missing* using only treasury's
own data, by definition (an unposted item never fired an event, so it
left no trace here at all). ``treasury.manifest.depends`` gains
``payments`` for exactly this. This is judged safe specifically because
``payments.manifest`` is ``auto_install=True``/``removable=False`` —
every deployment already has it installed unconditionally, so this
formalizes an existing reality rather than creating a new installation
constraint.

**``expenses`` is deliberately NOT added as a dependency, and
``unposted_expense`` detection is deliberately left unimplemented
(always an empty list) as a result.** Unlike ``payments``, ``expenses``
is genuinely optional (``installable=True``, ``removable=True``) — widening
``treasury.manifest.depends`` to include it would force every future
``treasury`` install to also install ``expenses``, a real behavioral
change to this module's own optionality that no recovered plan text or
product-owner conversation in this program actually authorizes. Flagged
here as a real, surfaced gap (not silently guessed past) for whoever
makes that call next — see ``ReconciliationReport.unposted_expenses``'s
own docstring.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.core.utils.currency import organization_currency_pair
from app.modules.payments.models import Payment, Refund

from .models import TreasuryEntry, TreasuryModuleActivation

RESOLUTION_ITEM_TYPES = (
    "account_currency",
    "unposted_payment",
    "unposted_expense",
    "unposted_refund",
)
RESOLUTION_TYPES = ("confirmed_currency", "marked_already_settled", "flagged_unresolvable")


@dataclass
class ReconciliationReport:
    """The output of :func:`ReconciliationService.plan_activation` —
    evidence gathered for a human (or ``apply_safe_backfill``, F6 Task
    29) to act on, never itself a posting."""

    clinic_id: UUID

    #: True only when this clinic has real historical `Payment` rows
    #: recorded in a currency other than its organization's base
    #: currency — evidence-based, not merely "an exchange-rate history
    #: row happens to exist" (a clinic can configure a secondary
    #: currency and a rate history and never actually use it).
    currency_mismatch_evidence: bool

    #: Every `TreasuryEntry` with no `source_type` at all — a manual
    #: transfer/correction/opening-balance entry, as opposed to one an
    #: automated posting (Tasks 12-23) created. These predate/bypass
    #: event-driven posting entirely and are not "missing" anything;
    #: they're surfaced so a human reviewing this clinic's books can
    #: see what was entered by hand.
    manual_entries: list[TreasuryEntry]

    #: Payment/Refund ids with `created_at`/`refunded_at` inside a real
    #: activation gap (before the clinic's first activation, or between
    #: a deactivation and the next reactivation) with no matching
    #: `TreasuryEntry` (`source_type`/`source_id`).
    unposted_payments: list[UUID]
    unposted_refunds: list[UUID]

    #: Always empty — `expenses` is not a declared dependency of this
    #: module (see this file's own module docstring for why). Present
    #: in the report's shape so a future resolution of that dependency
    #: question doesn't need a new report field, only a new query.
    unposted_expenses: list[UUID] = field(default_factory=list)

    #: A gap-shaped item (no treasury entry) whose own timestamp falls
    #: *after* the clinic's current, still-open activation period —
    #: treasury was installed and should have posted it. A live defect
    #: to investigate, never silently treated as a reconciliation item
    #: or backfilled.
    defects: list[str] = field(default_factory=list)


class ReconciliationService:
    @staticmethod
    async def _activation_periods(
        db: AsyncSession, clinic_id: UUID
    ) -> list[TreasuryModuleActivation]:
        return list(
            (
                await db.execute(
                    select(TreasuryModuleActivation)
                    .where(TreasuryModuleActivation.clinic_id == clinic_id)
                    .order_by(TreasuryModuleActivation.activated_at)
                )
            )
            .scalars()
            .all()
        )

    @staticmethod
    def _in_a_gap(at: datetime, periods: list[TreasuryModuleActivation]) -> bool:
        """True when ``at`` falls before the first activation, or
        strictly between a deactivation and the next reactivation.
        False when ``at`` falls inside any activation period, including
        the current open one (``deactivated_at IS NULL``)."""
        if not periods:
            return True
        if at < periods[0].activated_at:
            return True
        for i, period in enumerate(periods):
            if period.deactivated_at is None:
                continue
            if period.activated_at <= at <= period.deactivated_at:
                return False
            next_period = periods[i + 1] if i + 1 < len(periods) else None
            if next_period is None:
                # After this (closed) period with no later reactivation
                # — still a gap, the clinic has no open period at all.
                if at > period.deactivated_at:
                    return True
            elif period.deactivated_at < at < next_period.activated_at:
                return True
        return False

    @staticmethod
    def _after_current_period(at: datetime, periods: list[TreasuryModuleActivation]) -> bool:
        """True when ``at`` falls after the clinic's own CURRENT (open)
        activation period's ``activated_at`` — i.e. treasury was already
        installed when this item's own event should have fired, so a
        missing posting is a live defect, not a reconciliation-eligible
        historical gap."""
        if not periods:
            return False
        current = periods[-1]
        return current.deactivated_at is None and at >= current.activated_at

    @staticmethod
    async def plan_activation(db: AsyncSession, clinic_id: UUID) -> ReconciliationReport:
        """Evidence-gathering only — never creates or mutates a
        `TreasuryEntry`, `TreasuryModuleActivation`, or
        `ReconciliationResolution` row. Safe to call repeatedly."""
        organization_id = (
            await db.execute(select(Clinic.organization_id).where(Clinic.id == clinic_id))
        ).scalar_one_or_none()
        base_currency, _secondary = (
            await organization_currency_pair(db, organization_id)
            if organization_id is not None
            else ("USD", None)
        )
        currency_mismatch_evidence = (
            await db.execute(
                select(Payment.id)
                .where(Payment.clinic_id == clinic_id, Payment.currency != base_currency)
                .limit(1)
            )
        ).first() is not None

        manual_entries = list(
            (
                await db.execute(
                    select(TreasuryEntry).where(
                        TreasuryEntry.clinic_id == clinic_id,
                        TreasuryEntry.source_type.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )

        periods = await ReconciliationService._activation_periods(db, clinic_id)

        posted_payment_ids = {
            row[0]
            for row in (
                await db.execute(
                    select(TreasuryEntry.source_id).where(
                        TreasuryEntry.clinic_id == clinic_id,
                        TreasuryEntry.source_type == "payment",
                    )
                )
            ).all()
        }
        posted_refund_ids = {
            row[0]
            for row in (
                await db.execute(
                    select(TreasuryEntry.source_id).where(
                        TreasuryEntry.clinic_id == clinic_id,
                        TreasuryEntry.source_type == "refund",
                    )
                )
            ).all()
        }

        unposted_payments: list[UUID] = []
        unposted_refunds: list[UUID] = []
        defects: list[str] = []

        payment_rows = (
            await db.execute(
                select(Payment.id, Payment.created_at).where(Payment.clinic_id == clinic_id)
            )
        ).all()
        for payment_id, created_at in payment_rows:
            if payment_id in posted_payment_ids:
                continue
            if ReconciliationService._after_current_period(created_at, periods):
                defects.append(
                    f"payment {payment_id} has no treasury entry despite being created "
                    "during the clinic's current activation period"
                )
            elif ReconciliationService._in_a_gap(created_at, periods):
                unposted_payments.append(payment_id)

        refund_rows = (
            await db.execute(
                select(Refund.id, Refund.refunded_at).where(Refund.clinic_id == clinic_id)
            )
        ).all()
        for refund_id, refunded_at in refund_rows:
            if refund_id in posted_refund_ids:
                continue
            if ReconciliationService._after_current_period(refunded_at, periods):
                defects.append(
                    f"refund {refund_id} has no treasury entry despite being created "
                    "during the clinic's current activation period"
                )
            elif ReconciliationService._in_a_gap(refunded_at, periods):
                unposted_refunds.append(refund_id)

        return ReconciliationReport(
            clinic_id=clinic_id,
            currency_mismatch_evidence=currency_mismatch_evidence,
            manual_entries=manual_entries,
            unposted_payments=unposted_payments,
            unposted_refunds=unposted_refunds,
            unposted_expenses=[],
            defects=defects,
        )

    # resolve() / apply_safe_backfill() are F6 Task 29 — added there,
    # alongside the router/schemas wiring that task's own brief names,
    # to keep this task's own commit scoped to plan_activation and the
    # two new tables/activation lifecycle it introduces.
