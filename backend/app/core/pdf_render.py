"""Shared HTML -> PDF rendering for every module's WeasyPrint-based PDF
generator (documents, budget, billing, purchase_orders, payments,
prescriptions).

Centralizes the one call every module's own ``pdf.py``/``receipt.py``
used to duplicate — and, until GitHub #64, duplicate with the same bug:
each copy caught ``ImportError`` and silently returned the raw HTML
bytes instead of a PDF, while the serving router still set
``media_type="application/pdf"`` unconditionally — so a caller received
a 200 response labeled as a PDF whose body was actually HTML. This
module raises instead, so a render failure becomes a clear 500 (via the
app's global exception handler, ``main.py::global_exception_handler``)
rather than a document that only looks valid by its Content-Type header.
"""

from __future__ import annotations

from io import BytesIO


class PDFGenerationError(RuntimeError):
    """WeasyPrint could not render a PDF for the given HTML.

    Raised for every failure mode (WeasyPrint not installed, its native
    libraries such as pango/cairo missing, or any rendering error) —
    never swallowed into a fallback that returns something other than a
    real PDF.
    """


def render_pdf(html_content: str) -> bytes:
    """Render ``html_content`` to PDF bytes via WeasyPrint.

    Raises :class:`PDFGenerationError` on any failure. Callers must not
    catch this to fall back to returning the HTML itself — see this
    module's own docstring for why that was the original defect.
    """
    try:
        from weasyprint import HTML
    except ImportError as exc:
        raise PDFGenerationError("WeasyPrint is not installed") from exc

    try:
        buffer = BytesIO()
        HTML(string=html_content).write_pdf(buffer)
        return buffer.getvalue()
    except Exception as exc:
        raise PDFGenerationError(f"WeasyPrint failed to render PDF: {exc}") from exc
