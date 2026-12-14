"""Phase 7/5 SUB-F "email logo/plain-text" — clinic_logo/brand_color in base.html.

Centralized in ``EmailService.send_templated`` (not threaded through
every handlers.py call site), same "single authoritative source" shape
as the existing ``product_name`` injection.
"""

import pytest

from app.core.email.service import EmailService


def _service() -> EmailService:
    service = EmailService()
    service._initialize()
    return service


def test_header_renders_logo_img_when_clinic_logo_set():
    html = _service()._render_template(
        "welcome",
        "es",
        {"clinic_name": "Clinica Dental", "clinic_logo": "https://cdn.example.com/logo.png"},
    )
    assert html is not None
    assert '<img src="https://cdn.example.com/logo.png"' in html
    assert '<span class="logo">' not in html


def test_header_falls_back_to_text_when_no_logo():
    html = _service()._render_template(
        "welcome",
        "es",
        {"clinic_name": "Clinica Dental"},
    )
    assert html is not None
    assert "<img" not in html
    # The span now also carries an inline color style (2026-12-13
    # redesign) — check the pieces, not one exact literal tag.
    assert 'class="logo"' in html
    assert ">Clinica Dental</span>" in html


def test_header_applies_brand_color_as_inline_style():
    """2026-12-13 email-design-system rebuild: the header is now a
    refined accent strip (``border-top``), not a full decorative color
    banner — a deliberate change (see base.html's header comment), not
    a regression of the original SUB-F logo/brand_color feature. The
    brand color still reaches the header, just styled differently."""
    html = _service()._render_template(
        "welcome",
        "es",
        {"clinic_name": "Clinica Dental", "brand_color": "#112233"},
    )
    assert html is not None
    assert "border-top: 3px solid #112233" in html


def test_logo_src_is_escaped():
    html = _service()._render_template(
        "welcome",
        "es",
        {"clinic_name": "Clinica Dental", "clinic_logo": '"><script>alert(1)</script>'},
    )
    assert html is not None
    assert "<script>" not in html


@pytest.mark.asyncio
async def test_send_templated_injects_clinic_logo_from_db(db_session, test_clinic):
    test_clinic.logo = "https://cdn.example.com/clinic-logo.png"
    test_clinic.brand_color = "#445566"
    await db_session.commit()

    from unittest.mock import AsyncMock

    service = _service()
    captured = {}

    async def _fake_send(message, idempotency_key=None):
        captured["html"] = message.body_html
        from app.core.email.providers.base import EmailResult, EmailStatus

        return EmailResult(status=EmailStatus.SUCCESS, provider="fake")

    service._provider.send = AsyncMock(side_effect=_fake_send)

    await service.send_templated(
        to_email="patient@example.com",
        template_key="welcome",
        context={"clinic_name": "Clinica Dental"},
        subject="Bienvenido",
        locale="es",
        db=db_session,
        clinic_id=test_clinic.id,
    )

    assert '<img src="https://cdn.example.com/clinic-logo.png"' in captured["html"]
    # See test_header_applies_brand_color_as_inline_style's docstring —
    # same deliberate header redesign, not a regression.
    assert "border-top: 3px solid #445566" in captured["html"]


@pytest.mark.asyncio
async def test_send_templated_derives_plain_text_when_no_txt_file_exists():
    """``welcome`` has no ``.txt`` counterpart (SUB-F) — the send must
    still carry a plain-text part, derived from the HTML body."""
    from unittest.mock import AsyncMock

    service = _service()
    captured = {}

    async def _fake_send(message, idempotency_key=None):
        captured["text"] = message.body_text
        from app.core.email.providers.base import EmailResult, EmailStatus

        return EmailResult(status=EmailStatus.SUCCESS, provider="fake")

    service._provider.send = AsyncMock(side_effect=_fake_send)

    await service.send_templated(
        to_email="patient@example.com",
        template_key="welcome",
        context={"clinic_name": "Clinica Dental"},
        subject="Bienvenido",
        locale="es",
    )

    assert captured["text"]
    assert "<" not in captured["text"]
