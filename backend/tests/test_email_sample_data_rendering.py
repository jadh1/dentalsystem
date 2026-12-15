"""Communications Repair Program Stage 2: the sample-data catalog must
actually render -- not just exist -- for every one of the 22 real email
template keys, in all 3 supported locales, including the nested/
collection shapes (invoice_sent's items, budget_sent's treatments,
copilot_morning_digest's three independent collections) that
``EmailService.required_variables()`` cannot see on its own.

Also proves the one shared rendering seam (``render_templated``) is
what preview/test-send and operational delivery (``send_templated``)
all actually call through -- not three independently drifting paths.
"""

from __future__ import annotations

import pytest

from app.core.email.service import EmailService
from app.modules.notifications.email_sample_data import get_sample_context
from app.modules.notifications.email_template_catalog import EMAIL_LOCALES, EMAIL_TEMPLATE_KEYS


@pytest.fixture
def svc() -> EmailService:
    return EmailService()


@pytest.mark.asyncio
@pytest.mark.parametrize("template_key", EMAIL_TEMPLATE_KEYS)
@pytest.mark.parametrize("locale", EMAIL_LOCALES)
async def test_every_key_and_locale_renders_from_sample_data(
    svc: EmailService, template_key: str, locale: str
) -> None:
    context = get_sample_context(template_key, locale)
    rendered = await svc.render_templated(
        template_key=template_key, context=context, subject="Test subject", locale=locale
    )
    assert rendered is not None, f"{template_key}/{locale} failed to render"
    assert "{{" not in rendered.body_html
    assert "{%" not in rendered.body_html
    assert "Undefined" not in rendered.body_html
    if rendered.body_text:
        assert "Undefined" not in rendered.body_text


@pytest.mark.asyncio
@pytest.mark.parametrize("template_key", EMAIL_TEMPLATE_KEYS)
@pytest.mark.parametrize("locale", EMAIL_LOCALES)
async def test_sample_data_covers_every_required_variable(
    svc: EmailService, template_key: str, locale: str
) -> None:
    """``required_variables()`` only sees flat top-level names, but every
    one of those must still be present -- this is the ground truth that
    preview's own ``missing_variables`` field is built to report when it
    *isn't* true for a caller-supplied context."""
    required = svc.required_variables(template_key, locale) or set()
    context = get_sample_context(template_key, locale)
    missing = required - set(context.keys())
    assert not missing, f"{template_key}/{locale} sample data missing {missing}"


@pytest.mark.asyncio
async def test_arabic_sample_renders_rtl() -> None:
    svc = EmailService()
    context = get_sample_context("welcome", "ar")
    rendered = await svc.render_templated(
        template_key="welcome", context=context, subject="Test", locale="ar"
    )
    assert rendered is not None
    assert 'dir="rtl"' in rendered.body_html


@pytest.mark.asyncio
async def test_nested_collections_render_real_values() -> None:
    """Spot-check the three confirmed nested/collection templates render
    their per-item fields, not just an empty loop body."""
    svc = EmailService()

    invoice_ctx = get_sample_context("invoice_sent", "en")
    invoice = await svc.render_templated(
        template_key="invoice_sent", context=invoice_ctx, subject="Test", locale="en"
    )
    assert invoice is not None
    assert invoice_ctx["items"][0]["description"] in invoice.body_html

    budget_ctx = get_sample_context("budget_sent", "en")
    budget = await svc.render_templated(
        template_key="budget_sent", context=budget_ctx, subject="Test", locale="en"
    )
    assert budget is not None
    assert budget_ctx["treatments"][0]["name"] in budget.body_html

    digest_ctx = get_sample_context("copilot_morning_digest", "en")
    digest = await svc.render_templated(
        template_key="copilot_morning_digest", context=digest_ctx, subject="Test", locale="en"
    )
    assert digest is not None
    assert digest_ctx["recalls"][0]["reason"] in digest.body_html
    assert digest_ctx["budgets"][0]["number"] in digest.body_html


@pytest.mark.asyncio
async def test_missing_nested_field_does_not_raise() -> None:
    """A deliberately null optional nested field (prescription_issued's
    second medication has duration=None/instructions=None) must still
    render -- reuses Stage 1's Undefined-handling fix coverage."""
    svc = EmailService()
    context = get_sample_context("prescription_issued", "en")
    assert context["medications"][1]["duration"] is None
    rendered = await svc.render_templated(
        template_key="prescription_issued", context=context, subject="Test", locale="en"
    )
    assert rendered is not None
    assert "Undefined" not in rendered.body_html


def test_appointment_samples_carry_a_real_valid_ics_attachment() -> None:
    """Section 5's requirement to include applicable attachments in a
    test-send means an appointment template's sample data must carry a
    genuine .ics -- not just the add_to_calendar web links -- via the
    same ``appointment_calendar_context`` every real handler already
    uses (never a second, hand-rolled lookalike)."""
    import base64

    for key in ("appointment_confirmation", "appointment_reminder", "appointment_reschedule"):
        ctx = get_sample_context(key, "en")
        assert "add_to_calendar" in ctx
        assert ctx["add_to_calendar"]["google_url"].startswith("https://calendar.google.com/")
        attachment = ctx.get("_ics_attachment")
        assert attachment is not None, f"{key} sample data has no real .ics attachment"
        ics_bytes = base64.b64decode(attachment["content"])
        ics_text = ics_bytes.decode("utf-8")
        assert "BEGIN:VCALENDAR" in ics_text
        assert "BEGIN:VEVENT" in ics_text
        assert "SUMMARY:" in ics_text


@pytest.mark.asyncio
async def test_render_templated_is_the_same_seam_send_templated_uses(monkeypatch) -> None:
    """``send_templated`` must render via ``render_templated`` -- not a
    second, independently-drifting implementation. Proven by patching
    ``render_templated`` itself and confirming ``send_templated`` is the
    one that calls it."""
    svc = EmailService()
    svc._initialize()
    calls: list[str] = []
    original = svc.render_templated

    async def _spy(*args, **kwargs):
        calls.append(kwargs.get("template_key") or args[0])
        return await original(*args, **kwargs)

    monkeypatch.setattr(svc, "render_templated", _spy)

    context = get_sample_context("welcome", "en")
    await svc.send_templated(
        to_email="test@dentisflow.invalid",
        template_key="welcome",
        context=context,
        subject="Test subject",
        locale="en",
    )
    assert calls == ["welcome"]
