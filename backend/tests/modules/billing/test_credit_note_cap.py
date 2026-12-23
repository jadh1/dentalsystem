"""A credit note cannot credit more than its invoice's total (#769).

Credit notes counted against the cap are every other live one of the same
invoice, drafts included; voided and deleted ones are not.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.auth.models import Clinic
from app.modules.billing.models import Invoice, InvoiceItem
from app.modules.billing.workflow import InvoiceWorkflowService
from app.modules.patients.models import Patient
from tests.modules.billing.helpers import accepted_budget, invoice_from_budget

B = "/api/v1/billing/invoices"


async def _issued_invoice(client: AsyncClient, h: dict, setup: dict) -> dict:
    """An issued invoice of one line, quantity 2."""
    budget_id, item_id = await accepted_budget(client, h, setup, quantity=2)
    r = await client.put(
        f"/api/v1/patients/{setup['patient_id']}", json={"billing_tax_id": "12345678Z"}, headers=h
    )
    assert r.status_code == 200, r.text
    for prefix, series_type in (("FAC", "invoice"), ("RECT", "credit_note")):
        r = await client.post(
            "/api/v1/billing/series",
            json={"prefix": prefix, "series_type": series_type, "is_default": True},
            headers=h,
        )
        assert r.status_code == 201, r.text
    inv = await invoice_from_budget(client, h, budget_id, item_id)
    r = await client.post(f"{B}/{inv['id']}/issue", json={}, headers=h)
    assert r.status_code == 200, r.text
    return (await client.get(f"{B}/{inv['id']}", headers=h)).json()["data"]


def _one_unit(inv: dict) -> dict:
    return {
        "reason": "partial",
        "items": [{"invoice_item_id": inv["items"][0]["id"], "quantity": 1}],
    }


@pytest.mark.asyncio
async def test_second_full_credit_note_is_refused(
    client: AsyncClient, auth_headers: dict, budget_clinic_setup: dict
) -> None:
    h = auth_headers
    inv = await _issued_invoice(client, h, budget_clinic_setup)

    r = await client.post(f"{B}/{inv['id']}/credit-note", json={"reason": "error"}, headers=h)
    assert r.status_code == 201, r.text
    first = r.json()["data"]["id"]
    r = await client.post(f"{B}/{first}/issue", json={}, headers=h)
    assert r.status_code == 200, r.text

    r = await client.post(f"{B}/{inv['id']}/credit-note", json={"reason": "again"}, headers=h)
    assert r.status_code == 400
    # GitHub #180: the per-original-line credited-quantity cap now
    # catches this before the older aggregate monetary cap
    # (`assert_within_creditable`, "creditable") even gets a chance to
    # — both reject correctly, but the per-line check is earlier and
    # more precise about *why*.
    assert "already has" in r.json()["message"] and "credited" in r.json()["message"]


@pytest.mark.asyncio
async def test_partial_credit_notes_add_up_to_the_total_and_no_further(
    client: AsyncClient, auth_headers: dict, budget_clinic_setup: dict
) -> None:
    h = auth_headers
    inv = await _issued_invoice(client, h, budget_clinic_setup)

    for _ in range(2):
        r = await client.post(f"{B}/{inv['id']}/credit-note", json=_one_unit(inv), headers=h)
        assert r.status_code == 201, r.text
    # Two drafts already cover the whole invoice.
    r = await client.post(f"{B}/{inv['id']}/credit-note", json=_one_unit(inv), headers=h)
    assert r.status_code == 400


@pytest.mark.asyncio
async def test_a_deleted_draft_frees_its_amount(
    client: AsyncClient, auth_headers: dict, budget_clinic_setup: dict
) -> None:
    h = auth_headers
    inv = await _issued_invoice(client, h, budget_clinic_setup)

    r = await client.post(f"{B}/{inv['id']}/credit-note", json={"reason": "error"}, headers=h)
    assert r.status_code == 201, r.text
    r = await client.delete(f"{B}/{r.json()['data']['id']}", headers=h)
    assert r.status_code == 204, r.text

    r = await client.post(f"{B}/{inv['id']}/credit-note", json={"reason": "redo"}, headers=h)
    assert r.status_code == 201, r.text


@pytest.mark.asyncio
async def test_issue_refuses_a_draft_grown_past_the_remaining_amount(
    client: AsyncClient, auth_headers: dict, budget_clinic_setup: dict
) -> None:
    h = auth_headers
    inv = await _issued_invoice(client, h, budget_clinic_setup)

    drafts = []
    for _ in range(2):
        r = await client.post(f"{B}/{inv['id']}/credit-note", json=_one_unit(inv), headers=h)
        assert r.status_code == 201, r.text
        draft_id = r.json()["data"]["id"]
        drafts.append((await client.get(f"{B}/{draft_id}", headers=h)).json()["data"])
    grown = drafts[0]
    r = await client.put(
        f"{B}/{grown['id']}/items/{grown['items'][0]['id']}", json={"quantity": 2}, headers=h
    )
    assert r.status_code == 200, r.text

    r = await client.post(f"{B}/{grown['id']}/issue", json={}, headers=h)
    assert r.status_code == 400
    # Back within the remaining amount, it issues.
    r = await client.put(
        f"{B}/{grown['id']}/items/{grown['items'][0]['id']}", json={"quantity": 1}, headers=h
    )
    assert r.status_code == 200, r.text
    r = await client.post(f"{B}/{grown['id']}/issue", json={}, headers=h)
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_editing_a_credit_note_lines_price_is_rejected(
    client: AsyncClient, auth_headers: dict, budget_clinic_setup: dict
) -> None:
    """GitHub #181: a credit-note line is created with a negative price
    (-100 on a 100 original). Flipping it to +20 through the generic
    item-update path would make the cap compare -20 against the
    original's 100, inflating how much allowance appears available to
    OTHER credit notes against the same invoice. Price/discount edits
    on a credit-note line must be rejected outright; the draft must
    stay exactly as issued it."""
    h = auth_headers
    inv = await _issued_invoice(client, h, budget_clinic_setup)

    r = await client.post(f"{B}/{inv['id']}/credit-note", json={"reason": "error"}, headers=h)
    assert r.status_code == 201, r.text
    credit_note_id = r.json()["data"]["id"]
    credit_note = (await client.get(f"{B}/{credit_note_id}", headers=h)).json()["data"]
    item_id = credit_note["items"][0]["id"]
    assert Decimal(credit_note["items"][0]["unit_price"]) == Decimal("-100.00")

    r = await client.put(
        f"{B}/{credit_note_id}/items/{item_id}", json={"unit_price": "20.00"}, headers=h
    )
    assert r.status_code == 400, r.text

    unchanged = (await client.get(f"{B}/{credit_note_id}", headers=h)).json()["data"]
    assert Decimal(unchanged["items"][0]["unit_price"]) == Decimal("-100.00"), (
        "a rejected price edit must leave the credit-note line exactly as it was"
    )


async def _issued_two_line_invoice(client: AsyncClient, h: dict, setup: dict) -> dict:
    """An issued invoice with two distinct lines: $10 (qty 1) + $90 (qty 1).

    Every other fixture in this file is single-line, so the aggregate
    monetary cap (`assert_within_creditable`) and the per-line quantity cap
    (`InvoiceWorkflowService.create_credit_note`'s `already_credited_qty`)
    can never be told apart by a test built on it — crediting too many
    units of the one line always also exceeds the invoice's whole total.
    This fixture exists specifically so a test can credit 2 units of the
    $10 line (well within the $100 total) while still exceeding that
    line's own original quantity of 1 — the case the aggregate cap alone
    cannot catch.
    """
    r = await client.post(
        "/api/v1/budget/budgets",
        json={"patient_id": setup["patient_id"], "valid_from": "2024-01-01"},
        headers=h,
    )
    assert r.status_code == 201, r.text
    budget_id = r.json()["data"]["id"]

    item_ids = []
    for price in ("10.00", "90.00"):
        r = await client.post(
            f"/api/v1/budget/budgets/{budget_id}/items",
            json={"catalog_item_id": setup["catalog_item_id"], "quantity": 1, "unit_price": price},
            headers=h,
        )
        assert r.status_code == 201, r.text
        item_ids.append(r.json()["data"]["id"])

    r = await client.post(
        f"/api/v1/budget/budgets/{budget_id}/accept",
        headers=h,
        json={"signature": {"signed_by_name": "Test", "relationship_to_patient": "patient"}},
    )
    assert r.status_code == 200, r.text

    r = await client.put(
        f"/api/v1/patients/{setup['patient_id']}", json={"billing_tax_id": "12345678Z"}, headers=h
    )
    assert r.status_code == 200, r.text
    for prefix, series_type in (("FAC", "invoice"), ("RECT", "credit_note")):
        r = await client.post(
            "/api/v1/billing/series",
            json={"prefix": prefix, "series_type": series_type, "is_default": True},
            headers=h,
        )
        assert r.status_code == 201, r.text

    r = await client.post(
        "/api/v1/billing/invoices/from-budget/" + budget_id,
        json={"items": [{"budget_item_id": i} for i in item_ids]},
        headers=h,
    )
    assert r.status_code == 201, r.text
    invoice_id = r.json()["data"]["id"]
    r = await client.post(f"{B}/{invoice_id}/issue", json={}, headers=h)
    assert r.status_code == 200, r.text
    return (await client.get(f"{B}/{invoice_id}", headers=h)).json()["data"]


@pytest.mark.asyncio
async def test_growing_a_partial_credit_notes_quantity_past_its_own_line_is_rejected(
    client: AsyncClient, auth_headers: dict, budget_clinic_setup: dict
) -> None:
    """GitHub #180 follow-up: the per-line quantity cap is enforced when a
    credit note is *created* (`already_credited_qty` in
    `InvoiceWorkflowService.create_credit_note`) but was never re-checked
    when an existing draft's line quantity is *grown afterward*.
    `test_issue_refuses_a_draft_grown_past_the_remaining_amount` above
    exercises that same "grow a draft, then issue" shape, but on a
    single-line invoice — there, the aggregate monetary cap and the
    per-line quantity cap trip at the same point, so that test cannot
    distinguish "the per-line cap caught this" from "only the aggregate
    cap happened to catch this too."

    Independently computed expected values: the $10 line was bought in
    quantity 1. A credit note crediting 2 units of it is credit for a unit
    that was never sold, regardless of the invoice's $100 total — the
    monetary comparison (2 * $10 = $20 <= $100 remaining) has no way to
    see that. The per-line cap is the only check that can.

    The edit itself (growing the draft to 2) must still succeed — same
    "a draft may be edited freely, issuing is the real gate" timing
    `test_issue_refuses_a_draft_grown_past_the_remaining_amount` already
    establishes for the aggregate cap. Only the *issue* is rejected.
    """
    h = auth_headers
    inv = await _issued_two_line_invoice(client, h, budget_clinic_setup)
    ten_dollar_item = next(i for i in inv["items"] if Decimal(i["unit_price"]) == Decimal("10.00"))

    r = await client.post(
        f"{B}/{inv['id']}/credit-note",
        json={
            "reason": "test",
            "items": [{"invoice_item_id": ten_dollar_item["id"], "quantity": 1}],
        },
        headers=h,
    )
    assert r.status_code == 201, r.text
    credit_note_id = r.json()["data"]["id"]
    credit_note = (await client.get(f"{B}/{credit_note_id}", headers=h)).json()["data"]
    credit_item_id = credit_note["items"][0]["id"]

    # Grow the draft credit note's line to 2 units — double what the
    # original $10 line ever had. Still only $20 against a $100 invoice,
    # so the aggregate cap alone would wave this through. The edit itself
    # is allowed (drafts can be freely edited); the gate is at issue.
    r = await client.put(
        f"{B}/{credit_note_id}/items/{credit_item_id}", json={"quantity": 2}, headers=h
    )
    assert r.status_code == 200, r.text

    r = await client.post(f"{B}/{credit_note_id}/issue", json={}, headers=h)
    assert r.status_code == 400, (
        "issuing a credit note that credits more units of one line than that line ever "
        f"had must be rejected, even though the invoice-wide total is still within cap; "
        f"got {r.status_code}: {r.text}"
    )

    # Back within the original line's own quantity, it issues cleanly.
    r = await client.put(
        f"{B}/{credit_note_id}/items/{credit_item_id}", json={"quantity": 1}, headers=h
    )
    assert r.status_code == 200, r.text
    r = await client.post(f"{B}/{credit_note_id}/issue", json={}, headers=h)
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_a_legitimate_own_clinic_credit_note_issues_normally_with_the_clinic_filter(
    client: AsyncClient, auth_headers: dict, budget_clinic_setup: dict
) -> None:
    """Behavioral tenant-isolation test, part 1/2 (CI repair #203/#204/#384):
    the `Invoice.clinic_id`/`InvoiceItem.clinic_id` filters added to
    `assert_credit_note_quantities_within_line_caps` as defense-in-depth
    must not break the ordinary, entirely-within-one-clinic workflow they
    were added alongside. A same-clinic credit note within its own line's
    quantity cap must issue cleanly.
    """
    h = auth_headers
    inv = await _issued_two_line_invoice(client, h, budget_clinic_setup)
    ten_dollar_item = next(i for i in inv["items"] if Decimal(i["unit_price"]) == Decimal("10.00"))

    r = await client.post(
        f"{B}/{inv['id']}/credit-note",
        json={
            "reason": "legitimate same-clinic credit",
            "items": [{"invoice_item_id": ten_dollar_item["id"], "quantity": 1}],
        },
        headers=h,
    )
    assert r.status_code == 201, r.text
    credit_note_id = r.json()["data"]["id"]

    r = await client.post(f"{B}/{credit_note_id}/issue", json={}, headers=h)
    assert r.status_code == 200, (
        f"a legitimate, within-cap same-clinic credit note must issue cleanly; got "
        f"{r.status_code}: {r.text}"
    )


@pytest.mark.asyncio
async def test_another_clinics_rows_never_count_toward_this_clinics_credit_note_cap(
    client: AsyncClient,
    auth_headers: dict,
    budget_clinic_setup: dict,
    db_session: AsyncSession,
) -> None:
    """Behavioral tenant-isolation test, part 2/2 (CI repair #203/#204/#384).

    `assert_credit_note_quantities_within_line_caps`'s two queries gained
    explicit `clinic_id` filters as defense-in-depth (see billing's own
    CHANGELOG) — reachable attacker input can't actually produce a
    cross-clinic collision here, since `credit_note.clinic_id` is always
    derived from an already clinic-authorized original invoice, never
    attacker-supplied directly. That means the only way to prove the
    filter actually matters is to construct the cross-clinic collision
    directly at the ORM layer (bypassing the HTTP authorization boundary
    on purpose) rather than through the API — exactly what this test does.

    Builds a second clinic with its own `Invoice`/`InvoiceItem` row whose
    `credit_note_for_id`/`credit_for_item_id` are deliberately set to
    point at the FIRST clinic's own original invoice/item ids (nothing at
    the FK level stops this — neither column is itself clinic-scoped).
    The rogue row claims 5 units against a line whose own original
    quantity is 1. Without the `clinic_id` filters, this would either let
    another clinic's phantom quantity count against this clinic's cap, or
    (as constructed here) inflate "already credited by others" so far
    that crediting even 1 legitimate unit would wrongly be rejected.

    Calls `assert_credit_note_quantities_within_line_caps` directly
    (service layer) since no HTTP endpoint can produce this input shape.
    """
    h = auth_headers
    inv = await _issued_two_line_invoice(client, h, budget_clinic_setup)
    ten_dollar_item = next(i for i in inv["items"] if Decimal(i["unit_price"]) == Decimal("10.00"))

    r = await client.post(
        f"{B}/{inv['id']}/credit-note",
        json={
            "reason": "legitimate same-clinic credit",
            "items": [{"invoice_item_id": ten_dollar_item["id"], "quantity": 1}],
        },
        headers=h,
    )
    assert r.status_code == 201, r.text
    credit_note_id = r.json()["data"]["id"]

    # A second clinic, with its own patient, and a rogue "credit note"
    # row that cross-references the FIRST clinic's own invoice/item ids.
    other_clinic = Clinic(id=uuid4(), name="Other Clinic", tax_id="B-ISO-1")
    db_session.add(other_clinic)
    await db_session.flush()
    other_patient = Patient(
        id=uuid4(),
        clinic_id=other_clinic.id,
        first_name="Other",
        last_name="Patient",
        email="other@example.com",
        phone="+34600000000",
    )
    db_session.add(other_patient)
    await db_session.flush()
    rogue_credit_note = Invoice(
        id=uuid4(),
        clinic_id=other_clinic.id,
        patient_id=other_patient.id,
        credit_note_for_id=inv["id"],  # points at clinic A's own original invoice
        status="issued",
        created_by=budget_clinic_setup["user_id"],  # real user id; not exercised by this check
    )
    db_session.add(rogue_credit_note)
    await db_session.flush()
    rogue_item = InvoiceItem(
        id=uuid4(),
        invoice_id=rogue_credit_note.id,
        clinic_id=other_clinic.id,
        description="rogue cross-clinic credit",
        quantity=5,  # far more than the $10 line's own original quantity of 1
        unit_price=Decimal("-10.00"),
        credit_for_item_id=ten_dollar_item["id"],  # clinic A's own original item id
    )
    db_session.add(rogue_item)
    await db_session.commit()

    credit_note = (
        await db_session.execute(
            select(Invoice)
            .options(selectinload(Invoice.items))
            .where(Invoice.id == credit_note_id)
        )
    ).scalar_one()

    # Must not raise: the other clinic's rogue 5-unit row must never be
    # counted against this clinic's own 1-unit, within-cap credit note.
    await InvoiceWorkflowService.assert_credit_note_quantities_within_line_caps(
        db_session, credit_note
    )

    r = await client.post(f"{B}/{credit_note_id}/issue", json={}, headers=h)
    assert r.status_code == 200, (
        "another clinic's rows must never inflate this clinic's own credit-note cap "
        f"calculation; got {r.status_code}: {r.text}"
    )
