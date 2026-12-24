"""Expenses module — fixed/recurring office cost tracking.

Standalone module: no dependency on any other module. Sensitive by
nature (rent, salaries), so ``role_permissions`` defaults to admin-only;
clinics can widen it from the module admin UI.
"""

from fastapi import APIRouter

from app.core.events.types import EventType
from app.core.plugins import BaseModule

from .events import on_treasury_fee_adjusted, on_treasury_fee_recorded, on_treasury_fee_reversed
from .models import Expense, ExpenseCorrection
from .router import router


class ExpensesModule(BaseModule):
    """Fixed office expense tracking (rent, utilities, salaries, ...)."""

    manifest = {
        "name": "expenses",
        "version": "0.1.0",
        "summary": "Fixed/recurring office expense tracking with monthly category totals.",
        "author": "Dentisflow Core Team",
        "license": "BSL-1.1",
        "category": "community",
        "depends": [],
        "installable": True,
        # Optional module: ships inactive, the admin activates it from the
        # module admin UI (repo policy for new non-core modules).
        "auto_install": False,
        "removable": True,
        # Rent and salaries are sensitive — default to admin-only and let
        # each clinic widen it deliberately.
        "role_permissions": {
            "admin": ["*"],
        },
        "frontend": {
            "layer_path": "frontend",
            "navigation": [
                {
                    "label": "nav.expenses",
                    "section": "financials",
                    "icon": "i-lucide-wallet",
                    "to": "/expenses",
                    "permission": "expenses.read",
                    "order": 90,
                },
            ],
        },
    }

    def get_models(self) -> list:
        return [Expense, ExpenseCorrection]

    def get_router(self) -> APIRouter:
        return router

    def get_permissions(self) -> list[str]:
        return ["read", "write"]

    def get_tools(self) -> list:
        from . import tools

        return tools.get_tools()

    def get_event_handlers(self) -> dict:
        # F6 Task 23 — the other direction of treasury/__init__.py's own
        # EXPENSE_RECORDED/_CORRECTED/_REVERSED subscription: treasury
        # *publishes* its own settlement-fee events
        # (TREASURY_FEE_RECORDED/_ADJUSTED/_REVERSED, settlement.py),
        # and this module optionally subscribes to them to keep a
        # reportable fee-expense row in sync — see events.py's own
        # module docstring. Payload-only; this module still never
        # imports treasury.models.
        return {
            EventType.TREASURY_FEE_RECORDED: on_treasury_fee_recorded,
            EventType.TREASURY_FEE_ADJUSTED: on_treasury_fee_adjusted,
            EventType.TREASURY_FEE_REVERSED: on_treasury_fee_reversed,
        }
