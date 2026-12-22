"""GitHub #64: PDF generation can return HTML instead of a valid PDF.

Every one of the six WeasyPrint-based PDF generators
(``documents``, ``purchase_orders``, ``budget``, ``billing``,
``payments.receipt``, ``prescriptions``) used to catch ``ImportError``
and silently return the raw HTML bytes while the serving router still
set ``media_type="application/pdf"`` — a caller received a 200 labeled
as a PDF whose body was actually HTML. They now all delegate to the one
shared ``app.core.pdf_render.render_pdf``, which raises
``PDFGenerationError`` on any failure instead. This file proves both
halves: a real, successful render produces real PDF bytes, and a
forced failure raises instead of fabricating a non-PDF 200.
"""

from __future__ import annotations

import builtins

import pytest

from app.core.pdf_render import PDFGenerationError, render_pdf


def _block_weasyprint_import(monkeypatch: pytest.MonkeyPatch) -> None:
    """Simulate WeasyPrint not being importable, without touching the
    real installed package — every other import passes through."""
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "weasyprint":
            raise ImportError("simulated: weasyprint not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)


class TestSharedRenderPdf:
    def test_render_pdf_returns_real_pdf_bytes(self):
        pdf = render_pdf("<html><body><h1>hi</h1></body></html>")
        assert pdf[:5] == b"%PDF-"

    def test_render_pdf_raises_instead_of_returning_html_when_weasyprint_missing(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        _block_weasyprint_import(monkeypatch)
        with pytest.raises(PDFGenerationError):
            render_pdf("<html><body>hi</body></html>")

    def test_render_pdf_error_never_contains_the_original_html_as_a_fake_pdf(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        """The old bug's exact failure shape: the caller got 200 bytes
        that were the HTML itself. Assert the function cannot return at
        all on this path — it must raise."""
        _block_weasyprint_import(monkeypatch)
        marker = "UNIQUE_MARKER_ONLY_IN_SOURCE_HTML"
        try:
            result = render_pdf(f"<html><body>{marker}</body></html>")
        except PDFGenerationError:
            result = None
        assert result is None


# One entry per service's thin wrapper around the shared helper. Each
# tuple is (import path, callable, args) where calling
# ``callable(*args)`` must behave exactly like ``render_pdf`` on both
# the success and failure paths — real PDF bytes back, or raise,
# never silently-returned HTML.
def _documents_call(html: str) -> bytes:
    from app.modules.documents.pdf import DocumentPDFService

    return DocumentPDFService._html_to_pdf(html)


def _purchase_orders_call(html: str) -> bytes:
    from app.modules.purchase_orders.pdf import PurchaseOrderPDFService

    return PurchaseOrderPDFService._html_to_pdf(html)


def _budget_call(html: str) -> bytes:
    from app.modules.budget.pdf import BudgetPDFService

    return BudgetPDFService._html_to_pdf(html)


def _billing_call(html: str) -> bytes:
    from app.modules.billing.pdf import InvoicePDFService

    return InvoicePDFService._html_to_pdf(html)


def _payments_receipt_call(html: str) -> bytes:
    from app.modules.payments.receipt import PaymentReceiptService

    return PaymentReceiptService._html_to_pdf(html)


_SIMPLE_WRAPPERS = [
    pytest.param(_documents_call, id="documents"),
    pytest.param(_purchase_orders_call, id="purchase_orders"),
    pytest.param(_budget_call, id="budget"),
    pytest.param(_billing_call, id="billing"),
    pytest.param(_payments_receipt_call, id="payments.receipt"),
]


class TestEachServiceWrapsTheSharedRenderer:
    @pytest.mark.parametrize("call", _SIMPLE_WRAPPERS)
    def test_successful_render_produces_real_pdf_bytes(self, call):
        pdf = call("<html><body><h1>Test</h1></body></html>")
        assert pdf[:5] == b"%PDF-"

    @pytest.mark.parametrize("call", _SIMPLE_WRAPPERS)
    def test_failed_render_raises_instead_of_returning_html(
        self, call, monkeypatch: pytest.MonkeyPatch
    ):
        _block_weasyprint_import(monkeypatch)
        with pytest.raises(PDFGenerationError):
            call("<html><body>should never come back as-is</body></html>")


class TestPrescriptionsPdf:
    """Prescriptions builds its own HTML from a data dict produced by
    ``build_pdf_data`` (``render_pdf_bytes(data)``), unlike the five
    plain ``_html_to_pdf(html)`` wrappers above, but must follow the
    same contract: real PDF on success, raise (never a text/html 200
    carrying the raw document) on failure."""

    @staticmethod
    def _minimal_data() -> dict:
        from types import SimpleNamespace

        from app.modules.prescriptions.pdf import build_pdf_data

        prescription = SimpleNamespace(
            status="issued",
            issued_at=None,
            prescriber_name="Dr. Smith",
            license_number="123",
            notes="",
        )
        item = SimpleNamespace(
            medication_name="Amoxicillin",
            dosage="500",
            unit="mg",
            route="oral",
            frequency="8h",
            duration="7d",
            instructions="",
        )
        clinic = {"name": "Test Clinic", "address": {}, "timezone": "UTC", "logo": None}
        return build_pdf_data(prescription, [item], "Jane Doe", clinic, locale="en")

    def test_successful_render_produces_real_pdf_bytes(self):
        from app.modules.prescriptions.pdf import render_pdf_bytes

        pdf = render_pdf_bytes(self._minimal_data())
        assert pdf[:5] == b"%PDF-"

    def test_failed_render_raises_instead_of_returning_html(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        from app.modules.prescriptions.pdf import render_pdf_bytes

        _block_weasyprint_import(monkeypatch)
        with pytest.raises(PDFGenerationError):
            render_pdf_bytes(self._minimal_data())
