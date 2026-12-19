"""Payment receipt generation (GAP-01, financial architecture program F5).

A plain proof-of-payment document — patient name, amount, currency,
method, date, and a reference back to the real ``Payment`` row it
describes. Deliberately *not* a fiscal document: no sequential
numbering, no legal-retention requirement, no immutability guarantee —
unlike an invoice, nothing prevents regenerating this at any time; the
``Payment`` row itself (never this PDF) is the authoritative record.
Same HTML-via-WeasyPrint shape as ``billing.pdf.InvoicePDFService``,
scoped down to what a receipt actually needs.
"""

from __future__ import annotations

import asyncio
from html import escape
from io import BytesIO
from typing import TYPE_CHECKING

from app.core.pdf_branding import assert_real_clinic_or_none as _assert_real_clinic_or_none
from app.core.pdf_branding import logo_html as _shared_logo_html
from app.core.pdf_locales import LOCALE_BY_LANG as _LOCALE_BY_LANG
from app.core.utils.currency import format_currency as _fmt_currency

if TYPE_CHECKING:
    from app.core.auth.models import Clinic
    from app.modules.patients.models import Patient

    from .models import Payment

_LABELS: dict[str, dict[str, str]] = {
    "es": {
        "title": "Recibo de pago",
        "patient": "Paciente",
        "date": "Fecha",
        "method": "Método",
        "reference": "Referencia",
        "amount": "Importe",
        "thanks": "Gracias por su pago.",
    },
    "en": {
        "title": "Payment receipt",
        "patient": "Patient",
        "date": "Date",
        "method": "Method",
        "reference": "Reference",
        "amount": "Amount",
        "thanks": "Thank you for your payment.",
    },
    "fr": {
        "title": "Reçu de paiement",
        "patient": "Patient",
        "date": "Date",
        "method": "Méthode",
        "reference": "Référence",
        "amount": "Montant",
        "thanks": "Merci pour votre paiement.",
    },
    "ar": {
        "title": "إيصال الدفع",
        "patient": "المريض",
        "date": "التاريخ",
        "method": "طريقة الدفع",
        "reference": "المرجع",
        "amount": "المبلغ",
        "thanks": "شكراً لدفعتكم.",
    },
}

_METHOD_LABELS: dict[str, dict[str, str]] = {
    # GitHub #63 (DF-62): this dict used to carry only "es" — every
    # non-Spanish receipt rendered its title/labels in the resolved
    # locale but silently fell back to the Spanish method label
    # regardless. en/fr/ar added, matching the wording already
    # established for the same PAYMENT_METHODS values in
    # frontend/i18n/locales/{en,fr,ar}.json's payments.methods.* keys.
    "es": {
        "cash": "Efectivo",
        "card": "Tarjeta",
        "bank_transfer": "Transferencia bancaria",
        "direct_debit": "Domiciliación",
        "insurance": "Seguro",
        "upi": "UPI",
        "netbanking": "Banca en línea",
        "other": "Otro",
    },
    "en": {
        "cash": "Cash",
        "card": "Card",
        "bank_transfer": "Bank transfer",
        "direct_debit": "Direct debit",
        "insurance": "Insurance",
        "upi": "UPI",
        "netbanking": "Net banking",
        "other": "Other",
    },
    "fr": {
        "cash": "Espèces",
        "card": "Carte",
        "bank_transfer": "Virement bancaire",
        "direct_debit": "Prélèvement",
        "insurance": "Assurance",
        "upi": "UPI",
        "netbanking": "Banque en ligne",
        "other": "Autre",
    },
    "ar": {
        "cash": "نقدًا",
        "card": "بطاقة",
        "bank_transfer": "حوالة بنكية",
        "direct_debit": "خصم مباشر",
        "insurance": "تأمين",
        "upi": "UPI",
        "netbanking": "تحويل إلكتروني",
        "other": "أخرى",
    },
}


class PaymentReceiptService:
    """Generates a one-page PDF receipt for a single ``Payment``."""

    @staticmethod
    async def generate_pdf(
        payment: Payment,
        clinic: Clinic | None,
        patient: Patient | None,
        *,
        locale: str = "en",
    ) -> bytes:
        _assert_real_clinic_or_none(clinic)
        html_content = PaymentReceiptService._generate_html(payment, clinic, patient, locale)
        # WeasyPrint is CPU-bound; offload to a thread, same as billing's
        # own InvoicePDFService.
        return await asyncio.to_thread(PaymentReceiptService._html_to_pdf, html_content)

    @staticmethod
    def _generate_html(
        payment: Payment, clinic: Clinic | None, patient: Patient | None, locale: str
    ) -> str:
        lang = locale if locale in _LABELS else "en"
        labels = _LABELS[lang]
        babel_locale = _LOCALE_BY_LANG.get(lang, "en_US")

        clinic_name = escape(clinic.name) if clinic else ""
        logo = _shared_logo_html(getattr(clinic, "logo", None))
        patient_name = escape(f"{patient.first_name} {patient.last_name}") if patient else ""
        method_label = escape(
            _METHOD_LABELS.get(lang, _METHOD_LABELS["en"]).get(payment.method, payment.method)
        )
        amount = escape(_fmt_currency(payment.amount, payment.currency, locale=babel_locale))
        reference = escape(payment.reference or str(payment.id)[:8].upper())
        date_str = payment.payment_date.strftime("%d/%m/%Y")
        # GitHub #63 (DF-62): same rtl_attr pattern as
        # billing.pdf.InvoicePDFService — an Arabic receipt was rendering
        # left-to-right with no dir attribute at all.
        rtl_attr = ' dir="rtl"' if lang == "ar" else ""

        return f"""
        <!DOCTYPE html>
        <html lang="{lang}"{rtl_attr}>
        <head>
        <meta charset="utf-8">
        <style>
            body {{ font-family: Arial, sans-serif; color: #222; margin: 30mm 20mm; }}
            .header {{ display: flex; justify-content: space-between; align-items: center;
                       border-bottom: 2px solid #333; padding-bottom: 10mm; margin-bottom: 10mm; }}
            h1 {{ font-size: 18px; margin: 0; }}
            .clinic-name {{ font-size: 14px; font-weight: bold; }}
            table {{ width: 100%; border-collapse: collapse; margin-top: 8mm; }}
            td {{ padding: 3mm 0; font-size: 12px; }}
            td.label {{ color: #666; width: 40%; }}
            .amount-row td {{ font-size: 16px; font-weight: bold; border-top: 1px solid #ccc;
                               padding-top: 5mm; }}
            .thanks {{ margin-top: 15mm; font-size: 12px; color: #666; }}
        </style>
        </head>
        <body>
            <div class="header">
                <div class="clinic-name">{clinic_name}</div>
                {logo}
            </div>
            <h1>{labels["title"]}</h1>
            <table>
                <tr><td class="label">{labels["reference"]}</td><td>{reference}</td></tr>
                <tr><td class="label">{labels["patient"]}</td><td>{patient_name}</td></tr>
                <tr><td class="label">{labels["date"]}</td><td>{date_str}</td></tr>
                <tr><td class="label">{labels["method"]}</td><td>{method_label}</td></tr>
                <tr class="amount-row"><td class="label">{labels["amount"]}</td><td>{amount}</td></tr>
            </table>
            <p class="thanks">{labels["thanks"]}</p>
        </body>
        </html>
        """

    @staticmethod
    def _html_to_pdf(html_content: str) -> bytes:
        try:
            from weasyprint import HTML

            buf = BytesIO()
            HTML(string=html_content).write_pdf(buf)
            return buf.getvalue()
        except ImportError:  # pragma: no cover - dev fallback, same as billing's pdf.py
            return html_content.encode("utf-8")


def receipt_attachment(pdf_bytes: bytes, filename: str = "receipt.pdf") -> dict:
    """``EmailMessage.attachments`` entry — same shape/encoding as
    ``core.email.ics.ics_attachment``, the established convention the
    email channel adapter already reads (see that module's own
    docstring for why base64 happens here, once)."""
    import base64

    return {"filename": filename, "content": base64.b64encode(pdf_bytes).decode("ascii")}
