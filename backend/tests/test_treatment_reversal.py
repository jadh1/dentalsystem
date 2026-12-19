"""FIN-13 (financial architecture program F3/F5/§4): treatment
reversal, all four cases.

End-to-end through the real event chain:
`POST /odontogram/treatments/{id}/reverse` ->
`odontogram.treatment.reversed` -> payments' `on_treatment_reversed`
(compensating negative `PatientEarnedEntry`) and billing's
`on_treatment_reversed` (removes a still-draft invoice line; or, for
an issued/partial/paid line, raises and issues a credit note covering
it and settles it automatically — F5).

Fixture setup mirrors `test_taxation_enforcement.py`'s own
Organization/User/Clinic/Patient/InvoiceSeries recipe (not the shared
`auth_headers` fixture) specifically because the issued-invoice cases
need a real `POST /invoices/{id}/issue` to succeed, which needs a
patient with `billing_tax_id` and FAC/RECT series.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID, uuid4

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import (
    Clinic,
    ClinicMembership,
    Organization,
    OrganizationMembership,
    Role,
    User,
)
from app.core.auth.service import create_access_token, hash_password
from app.modules.billing.models import CreditNoteSettlementPortion, Invoice, InvoiceSeries
from app.modules.catalog.models import (
    CatalogItemSession,
    TreatmentCatalogItem,
    TreatmentCategory,
    VatType,
)
from app.modules.patients.models import Patient
from app.modules.payments.models import PatientEarnedEntry
from app.modules.treatment_plan.models import PlannedTreatmentItem


def _headers(user: User) -> dict[str, str]:
    token = create_access_token(user.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}


async def _setup(db: AsyncSession) -> dict:
    org = Organization(id=uuid4(), name="Reversal Test Org")
    db.add(org)
    await db.flush()

    user = User(
        id=uuid4(),
        email=f"reversal-{uuid4().hex[:8]}@example.com",
        password_hash=hash_password("Str0ngPassw0rd!!"),
        first_name="Reversal",
        last_name="Tester",
    )
    db.add(user)
    await db.flush()

    role = (
        await db.execute(select(Role).where(Role.name == "org_admin", Role.scope == "organization"))
    ).scalar_one()
    db.add(
        OrganizationMembership(id=uuid4(), user_id=user.id, organization_id=org.id, role_id=role.id)
    )

    clinic = Clinic(
        id=uuid4(),
        name="Reversal Test Clinic",
        tax_id=f"B{uuid4().int % 10**8:08d}",
        organization_id=org.id,
        address={},
        settings={},
    )
    db.add(clinic)
    await db.flush()
    db.add(ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=clinic.id, role="admin"))

    vat_type = VatType(
        id=uuid4(),
        clinic_id=clinic.id,
        names={"es": "General", "en": "Standard"},
        rate=Decimal("21"),
        is_default=True,
        is_system=True,
    )
    db.add(vat_type)
    await db.flush()

    category = TreatmentCategory(
        id=uuid4(), clinic_id=clinic.id, key="reversal_test", names={"es": "T", "en": "T"}
    )
    db.add(category)
    await db.flush()

    catalog_item = TreatmentCatalogItem(
        id=uuid4(),
        clinic_id=clinic.id,
        category_id=category.id,
        internal_code="REV-001",
        names={"es": "Tratamiento", "en": "Treatment"},
        default_price=Decimal("100.00"),
        vat_type_id=vat_type.id,
        treatment_scope="whole_tooth",
    )
    db.add(catalog_item)

    patient = Patient(
        id=uuid4(),
        clinic_id=clinic.id,
        first_name="Reversal",
        last_name="Patient",
        billing_tax_id=f"X{uuid4().int % 10**7:07d}Z",
    )
    db.add(patient)

    db.add(
        InvoiceSeries(
            id=uuid4(), clinic_id=clinic.id, prefix="FAC", series_type="invoice", is_default=True
        )
    )
    db.add(
        InvoiceSeries(
            id=uuid4(),
            clinic_id=clinic.id,
            prefix="RECT",
            series_type="credit_note",
            is_default=True,
        )
    )
    await db.commit()

    return {
        "headers": _headers(user),
        "clinic_id": str(clinic.id),
        "catalog_item_id": str(catalog_item.id),
        "patient_id": str(patient.id),
    }


async def _create_treatment(client: AsyncClient, ctx: dict, *, tooth: int = 11) -> str:
    created = await client.post(
        f"/api/v1/odontogram/patients/{ctx['patient_id']}/treatments",
        headers=ctx["headers"],
        json={
            "catalog_item_id": ctx["catalog_item_id"],
            "clinical_type": "filling_composite",
            "tooth_numbers": [tooth],
            "status": "planned",
        },
    )
    assert created.status_code == 201, created.text
    return created.json()["data"]["id"]


async def _perform_treatment(client: AsyncClient, ctx: dict, *, tooth: int = 11) -> str:
    treatment_id = await _create_treatment(client, ctx, tooth=tooth)
    performed = await client.patch(
        f"/api/v1/odontogram/treatments/{treatment_id}/perform",
        headers=ctx["headers"],
        json={},
    )
    assert performed.status_code == 200, performed.text
    return treatment_id


async def _earned_entry_id(client: AsyncClient, ctx: dict) -> str:
    eligible = await client.get(
        f"/api/v1/billing/patients/{ctx['patient_id']}/uninvoiced-earned-entries",
        headers=ctx["headers"],
    )
    assert eligible.status_code == 200, eligible.text
    return eligible.json()["data"][0]["id"]


async def test_reverse_treatment_with_no_invoice_line_creates_compensating_entry(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    ctx = await _setup(db_session)
    treatment_id = await _perform_treatment(client, ctx)

    response = await client.post(
        f"/api/v1/odontogram/treatments/{treatment_id}/reverse",
        headers=ctx["headers"],
        json={"reason": "Clinical error — wrong tooth charted"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["status"] == "reversed"

    entries = (
        (
            await db_session.execute(
                select(PatientEarnedEntry)
                .where(PatientEarnedEntry.treatment_id == treatment_id)
                .order_by(PatientEarnedEntry.created_at)
            )
        )
        .scalars()
        .all()
    )
    assert len(entries) == 2
    original, compensating = entries
    assert original.reverses_entry_id is None
    assert original.amount == Decimal("100.00")
    assert compensating.reverses_entry_id == original.id
    assert compensating.amount == Decimal("-100.00")
    assert compensating.vat_rate == original.vat_rate
    assert original.amount + compensating.amount == Decimal("0.00")


async def test_reverse_treatment_with_draft_invoice_line_removes_it(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    ctx = await _setup(db_session)
    treatment_id = await _perform_treatment(client, ctx)
    earned_entry_id = await _earned_entry_id(client, ctx)

    invoice = await client.post(
        "/api/v1/billing/invoices", headers=ctx["headers"], json={"patient_id": ctx["patient_id"]}
    )
    assert invoice.status_code == 201, invoice.text
    invoice_id = invoice.json()["data"]["id"]

    item = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/items/from-earned-entry",
        headers=ctx["headers"],
        json={"earned_entry_id": earned_entry_id},
    )
    assert item.status_code == 201, item.text

    response = await client.post(
        f"/api/v1/odontogram/treatments/{treatment_id}/reverse",
        headers=ctx["headers"],
        json={"reason": "Patient declined treatment after the fact"},
    )
    assert response.status_code == 200, response.text

    after = await client.get(f"/api/v1/billing/invoices/{invoice_id}", headers=ctx["headers"])
    assert after.status_code == 200, after.text
    assert after.json()["data"]["items"] == []

    compensating_count = (
        (
            await db_session.execute(
                select(PatientEarnedEntry).where(
                    PatientEarnedEntry.treatment_id == treatment_id,
                    PatientEarnedEntry.reverses_entry_id.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(compensating_count) == 1
    assert compensating_count[0].amount == Decimal("-100.00")


async def _issued_invoice_from_earned_entry(
    client: AsyncClient, ctx: dict, treatment_id: str
) -> str:
    earned_entry_id = await _earned_entry_id(client, ctx)
    invoice = await client.post(
        "/api/v1/billing/invoices", headers=ctx["headers"], json={"patient_id": ctx["patient_id"]}
    )
    invoice_id = invoice.json()["data"]["id"]
    item = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/items/from-earned-entry",
        headers=ctx["headers"],
        json={"earned_entry_id": earned_entry_id},
    )
    assert item.status_code == 201, item.text
    issued = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/issue", headers=ctx["headers"], json={}
    )
    assert issued.status_code == 200, issued.text
    return invoice_id


async def test_reverse_treatment_with_issued_unpaid_invoice_line_settles_via_reduction(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """FIN-13 Case 3 (financial architecture program F5, §4): an issued,
    never-paid line — the whole credit note settles as a reduction,
    nothing to refund or credit since nothing was ever collected."""
    ctx = await _setup(db_session)
    treatment_id = await _perform_treatment(client, ctx)
    invoice_id = await _issued_invoice_from_earned_entry(client, ctx, treatment_id)

    response = await client.post(
        f"/api/v1/odontogram/treatments/{treatment_id}/reverse",
        headers=ctx["headers"],
        json={"reason": "Clinical error, already issued"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["status"] == "reversed"

    original = await client.get(f"/api/v1/billing/invoices/{invoice_id}", headers=ctx["headers"])
    assert original.status_code == 200, original.text
    assert len(original.json()["data"]["items"]) == 1, "the issued line is never deleted"
    assert Decimal(str(original.json()["data"]["balance_due"])) == Decimal("0.00")

    credit_notes = (
        (
            await db_session.execute(
                select(Invoice).where(Invoice.credit_note_for_id == UUID(invoice_id))
            )
        )
        .scalars()
        .all()
    )
    assert len(credit_notes) == 1
    credit_note = credit_notes[0]
    assert credit_note.status == "issued"
    assert credit_note.total == Decimal("-100.00")

    portions = (
        (
            await db_session.execute(
                select(CreditNoteSettlementPortion).where(
                    CreditNoteSettlementPortion.credit_note_id == credit_note.id
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(portions) == 1
    assert portions[0].settlement_type == "reduction"
    assert portions[0].amount == Decimal("100.00")
    assert portions[0].status == "executed"

    compensating = (
        (
            await db_session.execute(
                select(PatientEarnedEntry).where(
                    PatientEarnedEntry.treatment_id == UUID(treatment_id),
                    PatientEarnedEntry.reverses_entry_id.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(compensating) == 1


async def test_reverse_treatment_with_issued_paid_invoice_line_settles_as_credit_by_default(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """FIN-13 Case 4 (F5, §4): an issued, fully-paid line — the credit
    note's whole value is the paid share, settled as patient credit by
    default (never an automatic cash refund without an explicit
    settlement_preference)."""
    ctx = await _setup(db_session)
    treatment_id = await _perform_treatment(client, ctx)
    invoice_id = await _issued_invoice_from_earned_entry(client, ctx, treatment_id)

    paid = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/payments",
        headers=ctx["headers"],
        json={"amount": "100.00", "method": "cash", "payment_date": "2026-12-18"},
    )
    assert paid.status_code == 201, paid.text

    response = await client.post(
        f"/api/v1/odontogram/treatments/{treatment_id}/reverse",
        headers=ctx["headers"],
        json={"reason": "Clinical error, already paid"},
    )
    assert response.status_code == 200, response.text

    credit_note = (
        await db_session.execute(
            select(Invoice).where(Invoice.credit_note_for_id == UUID(invoice_id))
        )
    ).scalar_one()
    portions = (
        (
            await db_session.execute(
                select(CreditNoteSettlementPortion).where(
                    CreditNoteSettlementPortion.credit_note_id == credit_note.id
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(portions) == 1
    assert portions[0].settlement_type == "credit"
    assert portions[0].amount == Decimal("100.00")

    summary = await client.get(
        f"/api/v1/billing/patients/{ctx['patient_id']}/receivable-summary",
        headers=ctx["headers"],
    )
    assert Decimal(str(summary.json()["data"]["available_credit"])) == Decimal("100.00")


async def test_reverse_treatment_with_issued_paid_invoice_line_refunds_when_requested(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """FIN-13 Case 4 (F5, §4): same as above, but the authorized user
    explicitly asks for a real refund instead of patient credit."""
    ctx = await _setup(db_session)
    treatment_id = await _perform_treatment(client, ctx)
    invoice_id = await _issued_invoice_from_earned_entry(client, ctx, treatment_id)

    paid = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/payments",
        headers=ctx["headers"],
        json={"amount": "100.00", "method": "cash", "payment_date": "2026-12-18"},
    )
    assert paid.status_code == 201, paid.text
    payment_id = paid.json()["data"]["payment_id"]

    response = await client.post(
        f"/api/v1/odontogram/treatments/{treatment_id}/reverse",
        headers=ctx["headers"],
        json={"reason": "Clinical error, refund requested", "settlement_preference": "refund"},
    )
    assert response.status_code == 200, response.text

    credit_note = (
        await db_session.execute(
            select(Invoice).where(Invoice.credit_note_for_id == UUID(invoice_id))
        )
    ).scalar_one()
    portions = (
        (
            await db_session.execute(
                select(CreditNoteSettlementPortion).where(
                    CreditNoteSettlementPortion.credit_note_id == credit_note.id
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(portions) == 1
    assert portions[0].settlement_type == "refund"
    assert portions[0].amount == Decimal("100.00")
    assert portions[0].payment_id == UUID(payment_id)
    assert portions[0].refund_id is not None

    refunds = (
        await client.get(f"/api/v1/payments/{payment_id}/refunds", headers=ctx["headers"])
    ).json()["data"]
    assert len(refunds) == 1
    assert Decimal(str(refunds[0]["amount"])) == Decimal("100.00")


async def test_delete_performed_treatment_is_rejected_directs_to_reverse(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    ctx = await _setup(db_session)
    treatment_id = await _perform_treatment(client, ctx)

    response = await client.delete(
        f"/api/v1/odontogram/treatments/{treatment_id}", headers=ctx["headers"]
    )
    assert response.status_code == 400, response.text
    assert "reverse" in response.json()["message"].lower()


async def test_reverse_already_reversed_treatment_is_rejected(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    ctx = await _setup(db_session)
    treatment_id = await _perform_treatment(client, ctx)

    first = await client.post(
        f"/api/v1/odontogram/treatments/{treatment_id}/reverse",
        headers=ctx["headers"],
        json={"reason": "First reversal"},
    )
    assert first.status_code == 200, first.text

    second = await client.post(
        f"/api/v1/odontogram/treatments/{treatment_id}/reverse",
        headers=ctx["headers"],
        json={"reason": "Second attempt"},
    )
    assert second.status_code == 400, second.text
    # The treatment's own status (now "reversed") is what rejects a
    # second attempt here — the dedicated "already reversed" check
    # against TreatmentReversal exists as defense-in-depth for a
    # concurrent double-reversal race, not reachable sequentially like
    # this (see test_reverse_is_exactly_once_under_concurrency below).
    assert "reversed" in second.json()["message"].lower()


async def test_reverse_is_exactly_once_under_concurrency(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """Genuine concurrency: two independent connections race a reversal
    of the same treatment. Both pass the pre-check (status ==
    performed, no existing TreatmentReversal row) before either
    commits — only the DB's own unique constraint
    (``uq_treatment_reversal_treatment``) can arbitrate. Exactly one
    must succeed; the loser gets a clean rejection, not a crash or a
    second compensating entry.

    Mirrors `test_treatment_plan.py`'s
    `test_fin16_concurrent_direct_perform_and_session_completion_never_overbook`:
    real independent connections via `async_session_maker()`, not the
    shared single-connection `db_session`, so the constraint's actual
    behaviour — not test orchestration — is what serializes the two
    attempts.
    """
    import asyncio

    from app.database import async_session_maker
    from app.modules.odontogram.service import TreatmentService

    ctx = await _setup(db_session)
    treatment_id = await _perform_treatment(client, ctx)
    await db_session.commit()

    clinic_id = UUID(ctx["clinic_id"])
    treatment_uuid = UUID(treatment_id)
    # Both connections authorize as the same user — irrelevant to the
    # race; any authenticated staff member could issue either call.
    me = await client.get("/api/v1/auth/me", headers=ctx["headers"])
    user_id = UUID(me.json()["data"]["user"]["id"])

    async def _reverse(reason: str) -> str:
        async with async_session_maker() as db:
            try:
                await TreatmentService.reverse(db, clinic_id, treatment_uuid, user_id, reason)
                await db.commit()
                return "reversed"
            except ValueError:
                await db.rollback()
                return "lost_race"

    results = await asyncio.gather(
        _reverse("First racer"), _reverse("Second racer"), return_exceptions=True
    )
    for outcome in results:
        assert not isinstance(outcome, Exception), outcome
    assert sorted(results) == ["lost_race", "reversed"]

    async with async_session_maker() as verify_db:
        reversal_count = (
            (
                await verify_db.execute(
                    select(PatientEarnedEntry).where(
                        PatientEarnedEntry.treatment_id == treatment_uuid,
                        PatientEarnedEntry.reverses_entry_id.is_not(None),
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(reversal_count) == 1


async def test_reverse_never_performed_treatment_is_rejected(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    ctx = await _setup(db_session)
    treatment_id = await _create_treatment(client, ctx)

    response = await client.post(
        f"/api/v1/odontogram/treatments/{treatment_id}/reverse",
        headers=ctx["headers"],
        json={"reason": "Never performed"},
    )
    assert response.status_code == 400, response.text


async def _create_staged_catalog_item(db_session: AsyncSession, ctx: dict) -> str:
    """A catalog item with 2 billing sessions (Crown-shaped), so a plan
    item built from it produces 2 ``PlannedTreatmentItemSession`` rows —
    the multi-session shape ``test_reverse_...`` below needs, distinct
    from every other test in this file (which uses the single
    auto-synthesized session every plain catalog item gets)."""
    vat_type_id = (
        await db_session.execute(
            select(VatType).where(VatType.clinic_id == UUID(ctx["clinic_id"]), VatType.is_default)
        )
    ).scalar_one()

    category = (
        await db_session.execute(
            select(TreatmentCategory).where(
                TreatmentCategory.clinic_id == UUID(ctx["clinic_id"]),
                TreatmentCategory.key == "reversal_test",
            )
        )
    ).scalar_one()

    item = TreatmentCatalogItem(
        id=uuid4(),
        clinic_id=UUID(ctx["clinic_id"]),
        category_id=category.id,
        internal_code=f"REV-STAGED-{uuid4().hex[:6]}",
        names={"es": "Tratamiento por etapas", "en": "Staged treatment"},
        default_price=Decimal("300.00"),
        vat_type_id=vat_type_id.id,
        treatment_scope="whole_tooth",
    )
    db_session.add(item)
    await db_session.flush()

    db_session.add_all(
        [
            CatalogItemSession(
                id=uuid4(),
                catalog_item_id=item.id,
                sequence=1,
                labels={"en": "Impressions"},
                default_price=Decimal("100.00"),
            ),
            CatalogItemSession(
                id=uuid4(),
                catalog_item_id=item.id,
                sequence=2,
                labels={"en": "Placement"},
                default_price=Decimal("200.00"),
            ),
        ]
    )
    await db_session.commit()
    return str(item.id)


async def test_reverse_multi_session_staged_treatment_compensates_every_entry(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """FIN-13 generalization: a staged, plan-linked treatment completed
    session-by-session has one earned entry *per session*, not the
    single direct-completion entry every other test in this file
    exercises. Reversing it must compensate *every* entry (not silently
    leave the others untouched while reporting success), remove the
    draft invoice line drawn from one of them, and mirror the reversal
    onto the plan item's own status for clinical consistency.
    """
    staged_catalog_item_id = await _create_staged_catalog_item(
        db_session, ctx := await _setup(db_session)
    )

    treatment = await client.post(
        f"/api/v1/odontogram/patients/{ctx['patient_id']}/treatments",
        headers=ctx["headers"],
        json={
            "catalog_item_id": staged_catalog_item_id,
            "clinical_type": "filling_composite",
            "tooth_numbers": [16],
            "status": "planned",
        },
    )
    assert treatment.status_code == 201, treatment.text
    treatment_id = treatment.json()["data"]["id"]

    plan = await client.post(
        "/api/v1/treatment_plan/treatment-plans",
        headers=ctx["headers"],
        json={"patient_id": ctx["patient_id"], "title": "Staged reversal test"},
    )
    assert plan.status_code == 201, plan.text
    plan_id = plan.json()["data"]["id"]

    added = await client.post(
        f"/api/v1/treatment_plan/treatment-plans/{plan_id}/items",
        headers=ctx["headers"],
        json={"treatment_id": treatment_id},
    )
    assert added.status_code == 201, added.text
    item = added.json()["data"]
    item_id = item["id"]
    sessions = sorted(item["sessions"], key=lambda s: s["sequence"])
    assert len(sessions) == 2
    assert Decimal(sessions[0]["amount"]) == Decimal("100.00")
    assert Decimal(sessions[1]["amount"]) == Decimal("200.00")

    for status in ("pending", "active"):
        resp = await client.patch(
            f"/api/v1/treatment_plan/treatment-plans/{plan_id}/status",
            headers=ctx["headers"],
            json={"status": status},
        )
        assert resp.status_code == 200, resp.text

    for session in sessions:
        completed = await client.patch(
            f"/api/v1/treatment_plan/treatment-plans/{plan_id}/items/{item_id}"
            f"/sessions/{session['id']}/complete",
            headers=ctx["headers"],
            json={},
        )
        assert completed.status_code == 200, completed.text

    # The treatment is now `performed` (both sessions terminal). Invoice
    # just the first session's earned entry as a draft line, leaving the
    # second uninvoiced — the reversal must handle both shapes at once.
    eligible = await client.get(
        f"/api/v1/billing/patients/{ctx['patient_id']}/uninvoiced-earned-entries",
        headers=ctx["headers"],
    )
    assert eligible.status_code == 200, eligible.text
    entries = sorted(eligible.json()["data"], key=lambda e: Decimal(e["amount"]))
    assert len(entries) == 2
    assert [Decimal(e["amount"]) for e in entries] == [Decimal("100.00"), Decimal("200.00")]

    invoice = await client.post(
        "/api/v1/billing/invoices", headers=ctx["headers"], json={"patient_id": ctx["patient_id"]}
    )
    assert invoice.status_code == 201, invoice.text
    invoice_id = invoice.json()["data"]["id"]
    invoice_item = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/items/from-earned-entry",
        headers=ctx["headers"],
        json={"earned_entry_id": entries[0]["id"]},
    )
    assert invoice_item.status_code == 201, invoice_item.text

    response = await client.post(
        f"/api/v1/odontogram/treatments/{treatment_id}/reverse",
        headers=ctx["headers"],
        json={"reason": "Entire staged treatment abandoned"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["status"] == "reversed"

    all_entries = (
        (
            await db_session.execute(
                select(PatientEarnedEntry)
                .where(PatientEarnedEntry.treatment_id == treatment_id)
                .order_by(PatientEarnedEntry.created_at)
            )
        )
        .scalars()
        .all()
    )
    originals = [e for e in all_entries if e.reverses_entry_id is None]
    compensating = [e for e in all_entries if e.reverses_entry_id is not None]
    assert len(originals) == 2, "both session entries must exist"
    assert len(compensating) == 2, (
        "every original entry must get its own compensating entry — not just "
        "the direct-completion shape"
    )
    assert sum(e.amount for e in originals) + sum(e.amount for e in compensating) == Decimal("0.00")
    for original in originals:
        matches = [c for c in compensating if c.reverses_entry_id == original.id]
        assert len(matches) == 1
        assert matches[0].amount == -original.amount
        assert matches[0].source_session_id == original.source_session_id

    after_invoice = await client.get(
        f"/api/v1/billing/invoices/{invoice_id}", headers=ctx["headers"]
    )
    assert after_invoice.status_code == 200, after_invoice.text
    assert after_invoice.json()["data"]["items"] == [], (
        "the draft line drawn from one of the two session entries must be removed too"
    )

    plan_item = await db_session.get(PlannedTreatmentItem, UUID(item_id))
    await db_session.refresh(plan_item)
    assert plan_item.status == "reversed", (
        "the plan item must mirror the treatment's reversal, not stay 'completed' forever"
    )


async def test_reversed_original_entry_is_never_invoiceable_as_new_work(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    """GitHub #81 (DF-80): an uninvoiced treatment that gets reversed
    before anyone invoices it must not become billable afterward — the
    treatment it represents no longer stands, even though
    `InvoiceItem.earned_entry_id` never pointed at it. And its
    compensating entry (the negative correction row) must never surface
    as billable work of its own either."""
    ctx = await _setup(db_session)
    treatment_id = await _perform_treatment(client, ctx)
    original_entry_id = await _earned_entry_id(client, ctx)

    response = await client.post(
        f"/api/v1/odontogram/treatments/{treatment_id}/reverse",
        headers=ctx["headers"],
        json={"reason": "Charted before the patient actually consented"},
    )
    assert response.status_code == 200, response.text

    eligible = await client.get(
        f"/api/v1/billing/patients/{ctx['patient_id']}/uninvoiced-earned-entries",
        headers=ctx["headers"],
    )
    assert eligible.status_code == 200, eligible.text
    assert eligible.json()["data"] == [], (
        "neither the reversed original nor its compensating entry may appear as billable work"
    )

    invoice = await client.post(
        "/api/v1/billing/invoices", headers=ctx["headers"], json={"patient_id": ctx["patient_id"]}
    )
    assert invoice.status_code == 201, invoice.text
    invoice_id = invoice.json()["data"]["id"]

    direct_link = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/items/from-earned-entry",
        headers=ctx["headers"],
        json={"earned_entry_id": original_entry_id},
    )
    assert direct_link.status_code == 400, direct_link.text
    assert "reversed" in direct_link.json()["message"].lower()

    compensating_entry_id = str(
        (
            await db_session.execute(
                select(PatientEarnedEntry.id).where(
                    PatientEarnedEntry.reverses_entry_id == UUID(original_entry_id)
                )
            )
        ).scalar_one()
    )
    compensation_link = await client.post(
        f"/api/v1/billing/invoices/{invoice_id}/items/from-earned-entry",
        headers=ctx["headers"],
        json={"earned_entry_id": compensating_entry_id},
    )
    assert compensation_link.status_code == 400, compensation_link.text
    assert "compensation" in compensation_link.json()["message"].lower()
