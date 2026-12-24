"""treasury — cash/bank accounts, transfers, and manual corrections."""

from datetime import UTC, datetime

from fastapi import APIRouter
from sqlalchemy import select

from app.core.auth.models import Clinic
from app.core.events.types import EventType
from app.core.plugins import BaseModule, ModuleContext

from .events import (
    on_expense_corrected,
    on_expense_recorded,
    on_expense_reversed,
    on_payment_recorded,
    on_payment_refunded,
)
from .models import (
    CardSettlement,
    FundConsumption,
    ReconciliationResolution,
    TreasuryAccount,
    TreasuryEntry,
    TreasuryModuleActivation,
)
from .router import router


class TreasuryModule(BaseModule):
    """Where the money sits (expenses tracks where it went)."""

    manifest = {
        "name": "treasury",
        "version": "0.1.0",
        "summary": "Cash/bank accounts, transfers, and manual corrections.",
        "author": "Dentisflow Core Team",
        "license": "BSL-1.1",
        "category": "community",
        # F6 Task 28: payments — ReconciliationService.plan_activation
        # reads Payment/Refund directly (see reconciliation.py's own
        # module docstring for why this is structurally unavoidable,
        # and why it's judged safe: payments is auto_install=True/
        # removable=False, so every deployment already has it
        # unconditionally — this formalizes an existing reality rather
        # than creating a new installation constraint). expenses is
        # deliberately NOT added — it is genuinely optional, and
        # unposted_expense detection is deliberately left unbuilt as a
        # documented, surfaced gap rather than forcing that dependency.
        "depends": ["payments"],
        "installable": True,
        # Optional module: ships inactive, the admin activates it from the
        # module admin UI (repo policy for new non-core modules).
        "auto_install": False,
        "removable": True,
        # Money balances keep the payroll-grade blast radius: admin only
        # until a clinic widens grants via the roles UI (#46).
        "role_permissions": {
            "admin": ["*"],
        },
        "frontend": {
            "layer_path": "frontend",
            "navigation": [
                {
                    "label": "treasury.nav.title",
                    "to": "/treasury",
                    "icon": "i-lucide-wallet",
                    "permission": "treasury.read",
                    "section": "financials",
                    "order": 94,
                }
            ],
        },
    }

    def get_models(self) -> list:
        return [
            TreasuryAccount,
            TreasuryEntry,
            CardSettlement,
            FundConsumption,
            TreasuryModuleActivation,
            ReconciliationResolution,
        ]

    def get_router(self) -> APIRouter:
        return router

    def get_permissions(self) -> list[str]:
        # Registry namespaces with the module name -> final perms are
        # ``treasury.read`` / ``treasury.write`` / ``treasury.confirm`` /
        # ``treasury.reverse``.
        return ["read", "write", "confirm", "reverse"]

    def get_event_handlers(self) -> dict:
        # F6 Task 14 (payment events) + Task 23 (expense events) — wires
        # the payload-only posting functions in posting.py to the real
        # payment/expense lifecycle. TREASURY_FEE_RECORDED/_ADJUSTED/
        # _REVERSED are the other direction of this same relationship:
        # treasury *publishes* those (settlement.py), it never
        # subscribes to its own fee events.
        return {
            EventType.PAYMENT_RECORDED: on_payment_recorded,
            EventType.PAYMENT_REFUNDED: on_payment_refunded,
            EventType.EXPENSE_RECORDED: on_expense_recorded,
            EventType.EXPENSE_CORRECTED: on_expense_corrected,
            EventType.EXPENSE_REVERSED: on_expense_reversed,
        }

    async def install(self, ctx: ModuleContext) -> None:
        """F6 Task 28: opens one `TreasuryModuleActivation` row per
        existing clinic — the real, queryable activation-cutoff log
        `ReconciliationService.plan_activation`'s gap-scoped detection
        depends on. A clinic created *after* this install naturally
        gets no row at all here; its own first activation period starts
        implicitly at `created_at` as far as reconciliation is
        concerned (there is no gap before a clinic exists)."""
        now = datetime.now(UTC)
        clinic_ids = (await ctx.db.execute(select(Clinic.id))).scalars().all()
        for clinic_id in clinic_ids:
            ctx.db.add(TreasuryModuleActivation(clinic_id=clinic_id, activated_at=now))
        await ctx.db.flush()

    async def uninstall(self, ctx: ModuleContext) -> None:
        """F6 Task 28: closes every currently-open activation period."""
        now = datetime.now(UTC)
        open_periods = (
            (
                await ctx.db.execute(
                    select(TreasuryModuleActivation).where(
                        TreasuryModuleActivation.deactivated_at.is_(None)
                    )
                )
            )
            .scalars()
            .all()
        )
        for period in open_periods:
            period.deactivated_at = now
        await ctx.db.flush()
