"""GitHub #50 (DF-49 · B10): a bundle-tagged BudgetItem's provenance
columns copy straight through to the InvoiceItem create_from_budget
produces — with zero change to that method's existing discount/
proration math. A bundle member line is invoiced identically to an
ordinary line.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.modules.billing.helpers import accepted_budget, invoice_from_budget


async def _tag_budget_item_as_bundle_member(
    db_session: AsyncSession, item_id: str, clinic_id: str
) -> tuple[str, str]:
    from app.modules.budget.models import BudgetItem
    from app.modules.catalog.models import TreatmentBundle

    bundle = TreatmentBundle(
        clinic_id=clinic_id, names={"en": "Invoiced bundle"}, bundle_price=Decimal("50.00")
    )
    db_session.add(bundle)
    await db_session.flush()

    item = await db_session.get(BudgetItem, item_id)
    instance_id = uuid4()
    item.bundle_instance_id = instance_id
    item.bundle_id = bundle.id
    item.bundle_name_snapshot = {"en": "Invoiced bundle"}
    await db_session.commit()
    return str(bundle.id), str(instance_id)


@pytest.mark.asyncio
async def test_invoice_from_budget_copies_bundle_tags_from_budget_item(
    client: AsyncClient, auth_headers: dict, budget_clinic_setup: dict, db_session: AsyncSession
) -> None:
    budget_id, item_id = await accepted_budget(client, auth_headers, budget_clinic_setup)
    # accepted_budget already accepted the budget -- tag the item
    # directly, as if it had come from BudgetService.add_bundle.
    bundle_id, instance_id = await _tag_budget_item_as_bundle_member(
        db_session, item_id, budget_clinic_setup["clinic_id"]
    )

    invoice = await invoice_from_budget(client, auth_headers, budget_id, item_id)
    line = invoice["items"][0]

    assert line["bundle_id"] == bundle_id
    assert line["bundle_instance_id"] == instance_id
    assert line["bundle_name_snapshot"] == {"en": "Invoiced bundle"}


@pytest.mark.asyncio
async def test_invoice_from_bundle_member_prorates_discount_identically_to_non_bundle_line(
    client: AsyncClient, auth_headers: dict, budget_clinic_setup: dict, db_session: AsyncSession
) -> None:
    """Qty 2, 30 absolute line discount, invoice 1 unit -> 15 on that
    invoice (the exact existing non-bundle regression case) -- proven to
    behave identically once the line is tagged as a bundle member."""
    budget_id, item_id = await accepted_budget(
        client,
        auth_headers,
        budget_clinic_setup,
        quantity=2,
        line_discount={"discount_type": "absolute", "discount_value": 30},
    )
    await _tag_budget_item_as_bundle_member(db_session, item_id, budget_clinic_setup["clinic_id"])

    invoice = await invoice_from_budget(client, auth_headers, budget_id, item_id, quantity=1)
    line = invoice["items"][0]

    assert Decimal(line["discount_value"]) == Decimal("15.00")
    assert Decimal(invoice["total"]) == Decimal("85.00")
    assert line["bundle_id"] is not None


@pytest.mark.asyncio
async def test_resync_invoiced_quantities_ignores_bundle_grouping(
    client: AsyncClient, auth_headers: dict, budget_clinic_setup: dict, db_session: AsyncSession
) -> None:
    """invoiced_quantity tracks this one BudgetItem's own
    quantity/invoiced_quantity -- never anything about which bundle, if
    any, it's tagged with."""
    budget_id, item_id = await accepted_budget(
        client, auth_headers, budget_clinic_setup, quantity=2
    )
    await _tag_budget_item_as_bundle_member(db_session, item_id, budget_clinic_setup["clinic_id"])

    await invoice_from_budget(client, auth_headers, budget_id, item_id, quantity=1)

    from app.modules.budget.models import BudgetItem

    db_session.expire_all()
    item = await db_session.get(BudgetItem, item_id)
    assert item.invoiced_quantity == 1
    assert item.quantity == 2
    assert item.bundle_id is not None
