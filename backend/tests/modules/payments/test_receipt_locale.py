"""GitHub #63 (DF-62): the downloaded receipt must resolve the clinic's
own language the same way the emailed copy already does
(``notifications.service.resolve_clinic_communication_locale``), instead
of always defaulting to Spanish — the same payment used to render two
different languages depending on which path produced the PDF.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, User
from app.modules.patients.models import Patient
from app.modules.payments.models import Payment
from app.modules.payments.receipt import PaymentReceiptService
from app.modules.payments.router import _resolve_receipt_locale


async def _patient(db: AsyncSession, clinic: Clinic) -> Patient:
    patient = Patient(
        id=uuid4(), clinic_id=clinic.id, first_name="Ana", last_name="Test", status="active"
    )
    db.add(patient)
    await db.flush()
    return patient


async def _payment(db: AsyncSession, clinic: Clinic, patient: Patient) -> Payment:
    recorded_by = (await db.execute(select(User.id))).scalars().first()
    payment = Payment(
        id=uuid4(),
        clinic_id=clinic.id,
        patient_id=patient.id,
        amount=Decimal("100.00"),
        currency="EUR",
        base_currency_equivalent=Decimal("100.00"),
        method="card",
        payment_date=date(2026, 12, 18),
        recorded_by=recorded_by,
    )
    db.add(payment)
    await db.flush()
    return payment


class _FakeClinic:
    def __init__(self, settings: dict | None):
        self.settings = settings


def test_explicit_locale_always_wins():
    assert _resolve_receipt_locale("en", _FakeClinic({"communication_language": "fr"})) == "en"


def test_falls_back_to_clinic_communication_language_when_no_override():
    assert _resolve_receipt_locale(None, _FakeClinic({"communication_language": "fr"})) == "fr"


def test_falls_back_to_en_when_clinic_has_no_setting():
    """Corrected 2026-12-19: this used to default to 'es' — a clinic with
    no communication_language set got a Spanish receipt but whatever
    DEFAULT_COMMUNICATION_LOCALE resolved to for the emailed copy, which
    is exactly the two-paths-diverge bug this ticket was filed against,
    just with the mismatch moved to a different pair of locales. 'en' now
    matches notifications.service.DEFAULT_COMMUNICATION_LOCALE."""
    assert _resolve_receipt_locale(None, _FakeClinic({})) == "en"
    assert _resolve_receipt_locale(None, _FakeClinic(None)) == "en"


def test_falls_back_to_en_when_clinic_is_none():
    assert _resolve_receipt_locale(None, None) == "en"


@pytest.mark.asyncio
async def test_download_endpoint_uses_clinic_locale_when_no_override_given(
    db_session: AsyncSession, test_clinic: Clinic, auth_headers: dict, client
) -> None:
    patient = await _patient(db_session, test_clinic)
    payment = await _payment(db_session, test_clinic, patient)
    test_clinic.settings = {"communication_language": "fr"}
    await db_session.commit()

    captured: dict = {}
    original = PaymentReceiptService.generate_pdf

    async def _capture(payment_, clinic_, patient_, *, locale):
        captured["locale"] = locale
        return await original(payment_, clinic_, patient_, locale=locale)

    PaymentReceiptService.generate_pdf = staticmethod(_capture)
    try:
        resp = await client.get(f"/api/v1/payments/{payment.id}/receipt", headers=auth_headers)
    finally:
        PaymentReceiptService.generate_pdf = staticmethod(original)

    assert resp.status_code == 200, resp.text
    assert captured["locale"] == "fr"


@pytest.mark.asyncio
async def test_download_endpoint_explicit_locale_overrides_clinic_setting(
    db_session: AsyncSession, test_clinic: Clinic, auth_headers: dict, client
) -> None:
    patient = await _patient(db_session, test_clinic)
    payment = await _payment(db_session, test_clinic, patient)
    test_clinic.settings = {"communication_language": "fr"}
    await db_session.commit()

    resp = await client.get(
        f"/api/v1/payments/{payment.id}/receipt?locale=en", headers=auth_headers
    )
    assert resp.status_code == 200, resp.text


@pytest.mark.parametrize("locale", ["en", "fr", "ar", "es"])
def test_rendered_labels_match_requested_locale(locale: str) -> None:
    """Downloaded-vs-emailed parity: both paths call the same
    PaymentReceiptService._generate_html with the resolved locale, so
    asserting here that each supported locale actually renders its own
    labels (not a silent Spanish fallback) covers both call sites."""
    payment = Payment(
        id=uuid4(),
        clinic_id=uuid4(),
        patient_id=uuid4(),
        amount=Decimal("100.00"),
        currency="EUR",
        base_currency_equivalent=Decimal("100.00"),
        method="card",
        payment_date=date(2026, 12, 18),
    )
    html = PaymentReceiptService._generate_html(payment, None, None, locale)

    expected_title = {
        "es": "Recibo de pago",
        "en": "Payment receipt",
        "fr": "Reçu de paiement",
        "ar": "إيصال الدفع",
    }[locale]
    assert expected_title in html


@pytest.mark.parametrize(
    "locale,expected_method_label",
    [
        ("es", "Transferencia bancaria"),
        ("en", "Bank transfer"),
        ("fr", "Virement bancaire"),
        ("ar", "حوالة بنكية"),
    ],
)
def test_method_label_matches_requested_locale_not_a_silent_spanish_fallback(
    locale: str, expected_method_label: str
) -> None:
    """GitHub #63 (DF-62): _METHOD_LABELS used to carry only 'es' — every
    non-Spanish receipt rendered its title in the right language but the
    payment METHOD line regardless fell back to Spanish."""
    payment = Payment(
        id=uuid4(),
        clinic_id=uuid4(),
        patient_id=uuid4(),
        amount=Decimal("100.00"),
        currency="EUR",
        base_currency_equivalent=Decimal("100.00"),
        method="bank_transfer",
        payment_date=date(2026, 12, 18),
    )
    html = PaymentReceiptService._generate_html(payment, None, None, locale)
    assert expected_method_label in html


@pytest.mark.parametrize("locale", ["en", "fr", "es"])
def test_non_arabic_receipt_has_no_rtl_attribute(locale: str) -> None:
    payment = Payment(
        id=uuid4(),
        clinic_id=uuid4(),
        patient_id=uuid4(),
        amount=Decimal("100.00"),
        currency="EUR",
        base_currency_equivalent=Decimal("100.00"),
        method="card",
        payment_date=date(2026, 12, 18),
    )
    html = PaymentReceiptService._generate_html(payment, None, None, locale)
    assert "dir=" not in html


def test_arabic_receipt_renders_right_to_left() -> None:
    """GitHub #63 (DF-62): no dir="rtl" was ever set — an Arabic receipt
    rendered left-to-right despite its own labels being correctly
    translated. Same pattern billing.pdf.InvoicePDFService already uses."""
    payment = Payment(
        id=uuid4(),
        clinic_id=uuid4(),
        patient_id=uuid4(),
        amount=Decimal("100.00"),
        currency="EUR",
        base_currency_equivalent=Decimal("100.00"),
        method="card",
        payment_date=date(2026, 12, 18),
    )
    html = PaymentReceiptService._generate_html(payment, None, None, "ar")
    assert '<html lang="ar" dir="rtl">' in html


def test_unknown_locale_falls_back_to_english_not_spanish() -> None:
    """GitHub #63 (DF-62) + the user's explicit instruction, 2026-12-19:
    any unresolvable/unsupported locale string must fall back to
    English, never to a hardcoded Spanish default."""
    payment = Payment(
        id=uuid4(),
        clinic_id=uuid4(),
        patient_id=uuid4(),
        amount=Decimal("100.00"),
        currency="EUR",
        base_currency_equivalent=Decimal("100.00"),
        method="card",
        payment_date=date(2026, 12, 18),
    )
    html = PaymentReceiptService._generate_html(payment, None, None, "de")
    assert "Payment receipt" in html
    assert "Recibo de pago" not in html
