"""GitHub #<e2e payments regression, CI repair #203/#204/#384>: every locale
variant of ``scripts/seed_demo.py``'s clinic creation must leave the seeded
``Organization.base_currency`` and ``Clinic.currency`` override agreeing with
each other.

Found via a real CI e2e failure (`payments-new-patient-search.spec.ts`,
``--lang es``): ``seed_clinic`` built ``Organization(name=...)`` with no
``base_currency`` (falling back to the column's own ``"USD"`` default), while
``clinic_data["currency"]`` is locale-dependent (``EUR`` for es/fr, ``INR``
for ta/te/hi, only ``USD`` for en) — so every non-English locale variant
seeded a clinic whose own effective currency (``effective_currency()`` reads
the clinic's override first) was never actually valid against its own
organization's base/secondary currency pair. The very first payment created
with no explicit ``currency`` (the common case) then 422s with "<currency>
is neither the organization's base nor secondary currency" — reproduced
directly against CI's own trace before this fix, not assumed.
"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Organization
from app.seeds.demo_data import SupportedLang, set_language


@pytest.mark.asyncio
@pytest.mark.parametrize("lang", ["es", "en", "fr", "ta", "te", "hi"])
async def test_seeded_clinic_currency_agrees_with_its_organizations_base_currency(
    db_session: AsyncSession, lang: SupportedLang
) -> None:
    from scripts.seed_demo import seed_clinic

    set_language(lang)
    try:
        clinic = await seed_clinic(db_session)
        organization = await db_session.get(Organization, clinic.organization_id)
        assert organization is not None
        assert clinic.currency == organization.base_currency, (
            f"lang={lang!r}: clinic.currency={clinic.currency!r} disagrees with "
            f"organization.base_currency={organization.base_currency!r} — the very first "
            f"payment with no explicit currency would 422 against this seeded clinic"
        )
    finally:
        # LANG is a module-level global shared across the whole test process —
        # never leave a later test (or a later parametrize case) running
        # under a non-default language.
        set_language("en")
