"""treasury — cash/bank accounts, transfers, and manual corrections."""

from fastapi import APIRouter

from app.core.events.types import EventType
from app.core.plugins import BaseModule

from .events import (
    on_expense_corrected,
    on_expense_recorded,
    on_expense_reversed,
    on_payment_recorded,
    on_payment_refunded,
)
from .models import CardSettlement, FundConsumption, TreasuryAccount, TreasuryEntry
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
        "depends": [],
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
        return [TreasuryAccount, TreasuryEntry, CardSettlement, FundConsumption]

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
