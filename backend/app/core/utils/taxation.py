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
    organization.

    **Corrected 2026-12-17, with a second correction caught the same
    day**: no ``OrganizationFinancialSettings`` row ever materializes
    for an organization that never opens the financial-settings page —
    this fallback, not the column's own DB default, is what almost
    every real tax calculation actually experiences for an organization
    that hasn't configured taxation yet. For a clinic that *has* an
    organization, that fallback now returns ``False`` (opt-in taxation
    for a new organization), matching migration
    ``0023_taxation_default_off``'s correction — every organization
    that already existed when that migration ran was explicitly
    backfilled with its own ``taxation_enabled=true`` row, so a missing
    settings row for an org-having clinic can only belong to a
    genuinely new organization.

    **A clinic with no organization at all (``Clinic.organization_id``
    is nullable) is a different case, not a "new organization"** — the
    JOIN below finds no row either way, but flipping that fallback to
    ``False`` globally would have silently turned off taxation for
    every such clinic, which is exactly the kind of blanket historical-
    behavior change this correction is supposed to avoid (caught via a
    real regression: `test_global_discount_vat_on_discounted_base`,
    which uses the test suite's organization-less `test_clinic`
    fixture, started computing 0 tax instead of the real VAT it had
    always computed). So: no organization at all still resolves to
    ``True``, unchanged from before this correction — only a clinic
    that *does* belong to an organization can ever see the new
    off-by-default behavior.
    """
    organization_id = (
        await db.execute(select(Clinic.organization_id).where(Clinic.id == clinic_id))
    ).scalar_one_or_none()
    if organization_id is None:
        return True
    row = (
        await db.execute(
            select(OrganizationFinancialSettings.taxation_enabled).where(
                OrganizationFinancialSettings.organization_id == organization_id
            )
        )
    ).scalar_one_or_none()
    return False if row is None else row
