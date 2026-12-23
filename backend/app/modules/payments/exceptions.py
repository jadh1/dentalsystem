"""Shared exception type for the payments module's transactional workflows.

Split out of ``workflow.py`` (where ``PaymentWorkflowError`` used to be
defined inline) so ``staged_collection.py`` can raise the same error
type without creating an import cycle: ``workflow.py`` imports
``StagedCollection``/``STAGED_COLLECTION_METHODS`` from
``staged_collection.py`` (F6 Task 16 — ``record_payment`` is the
chokepoint that validates a staged bank_transfer/direct_debit
collection), so ``staged_collection.py`` cannot import back from
``workflow.py`` at module load time. ``workflow.py`` re-exports this
name (``from .exceptions import PaymentWorkflowError``), so every
existing ``from app.modules.payments.workflow import
PaymentWorkflowError`` call site is unaffected.
"""

from __future__ import annotations


class PaymentWorkflowError(ValueError):
    """Raised when a payment workflow precondition fails (400/422)."""
