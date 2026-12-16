"""Organization-level taxation enforcement (financial architecture
program F2, §10).

``OrganizationFinancialSettings.taxation_enabled`` is checked at
calculation time, every time, by every consumer that computes VAT —
never by mutating a stored classification (``VatType.rate``,
``vat_type_id``). When disabled, the *effective* rate a calculation
uses is forced to 0; what is stored on the item/catalog row is
untouched, so re-enabling taxation later reproduces the original
totals exactly. See ``budget/pricing.py``'s ``_effective_vat_rate`` and
``billing/service.py``/``budget/service.py``'s own direct tax
computations for where this flows into an actual number.
"""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, OrganizationFinancialSettings


async def taxation_enabled_for_clinic(db: AsyncSession, clinic_id: UUID) -> bool:
    """Whether VAT calculations should apply for this clinic's
    organization — ``True`` (the historical, always-taxed behavior) when
    no ``OrganizationFinancialSettings`` row exists at all, same lazy-
    create convention as every other organization-settings table in
    this codebase (no row is never treated as "unconfigured/off").
    """
    row = (
        await db.execute(
            select(OrganizationFinancialSettings.taxation_enabled)
            .join(Clinic, Clinic.organization_id == OrganizationFinancialSettings.organization_id)
            .where(Clinic.id == clinic_id)
        )
    ).scalar_one_or_none()
    return True if row is None else row
