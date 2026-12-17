"""SUB-D: a real SMTP round-trip against the Mailpit container.

Every other email test in this suite talks to ``ConsoleProvider`` or a
mock — never a real SMTP send. This is the first test that actually
puts a message on the wire via ``SMTPProvider`` and confirms arrival
through Mailpit's own REST API, closing that gap.

Skips (not errors) when Mailpit is unreachable — see the `mailpit_api`
fixture in `conftest.py`.
"""

from __future__ import annotations

import asyncio
import os
import uuid

import pytest
from httpx import AsyncClient

from app.core.email.providers.base import EmailMessage, EmailStatus
from app.core.email.providers.smtp import SMTPProvider


@pytest.fixture(autouse=True)
def _restore_email_service_singleton():
    """Environment finding B (Communications Repair Program): every test
    below that calls ``_dispatch_through_real_smtp`` mutates the real,
    module-level ``email_service`` singleton's cached ``_provider`` to a
    real ``SMTPProvider`` pointed at Mailpit — deliberately, since that's
    the whole point of an SMTP round-trip test. But nothing ever put it
    back: ``EmailService._initialize()`` only resolves once per process
    (``self._initialized`` latches permanently), so once any test in this
    file ran, every *other* test in the same pytest process that goes
    through the real singleton (e.g.
    ``tests/test_notifications.py::test_test_email_endpoint``, which
    asserts ``provider == "console"``) silently got Mailpit's SMTP
    provider instead, depending on run order. Confirmed as the actual
    root cause by reverting this fixture and confirming the described
    failure reproduces when this file runs before ``test_notifications.py``
    in the same session, then disappears once this restores state.

    Scoped to this file only — this is a test-lifecycle fix, not a
    change to the singleton's real (and otherwise correct) once-per-process
    caching behavior in production.
    """
    from app.core.email.service import email_service as _svc

    original_provider = _svc._provider
    original_initialized = _svc._initialized
    yield
    _svc._provider = original_provider
    _svc._initialized = original_initialized


async def _find_by_subject_tag(mailpit_api: AsyncClient, tag: str) -> dict | None:
    """Poll Mailpit's search API for a message tagged ``tag`` in its
    subject, up to ~2s — delivery over local SMTP is near-instant, but
    not synchronous with the ``send()`` call returning."""
    for _ in range(20):
        resp = await mailpit_api.get("/api/v1/search", params={"query": f'subject:"{tag}"'})
        resp.raise_for_status()
        data = resp.json()
        if data.get("messages"):
            return data["messages"][0]
        await asyncio.sleep(0.1)
    return None


async def _find_by_body_text(mailpit_api: AsyncClient, tag: str) -> dict | None:
    """Same polling shape as ``_find_by_subject_tag``, but a bare query
    (Mailpit's search matches subject AND body text/html) -- for a tag
    that's only in the rendered body, not the subject (e.g. budget_sent's
    subject never varies, only its content does)."""
    for _ in range(20):
        resp = await mailpit_api.get("/api/v1/search", params={"query": tag})
        resp.raise_for_status()
        data = resp.json()
        if data.get("messages"):
            return data["messages"][0]
        await asyncio.sleep(0.1)
    return None


async def _delete(mailpit_api: AsyncClient, message_id: str) -> None:
    """Always a well-formed body naming the specific id — a missing or
    malformed DELETE body wipes every message in the mailbox instead of
    erroring (axllent/mailpit#765), which would silently corrupt any
    other test sharing this Mailpit instance."""
    resp = await mailpit_api.request("DELETE", "/api/v1/messages", json={"IDs": [message_id]})
    resp.raise_for_status()


@pytest.mark.asyncio
async def test_smtp_provider_real_delivery_round_trip(mailpit_api: AsyncClient) -> None:
    tag = str(uuid.uuid4())
    provider = SMTPProvider(
        host=os.environ.get("MAILPIT_HOST", "localhost"),
        port=int(os.environ.get("MAILPIT_SMTP_PORT", "1025")),
        use_tls=False,
        default_from_email="integration-test@dentisflow.invalid",
        default_from_name="Integration Test",
    )
    message = EmailMessage(
        to_email="recipient@dentisflow.invalid",
        subject=f"Mailpit round-trip {tag}",
        body_html="<p>hello</p>",
        body_text="hello",
    )

    result = await provider.send(message)
    assert result.status == EmailStatus.SUCCESS

    found = await _find_by_subject_tag(mailpit_api, tag)
    assert found is not None, f"message tagged {tag} never appeared in Mailpit"
    assert found["To"][0]["Address"] == "recipient@dentisflow.invalid"
    assert tag in found["Subject"]

    await _delete(mailpit_api, found["ID"])


@pytest.mark.asyncio
async def test_smtp_provider_html_and_text_parts_both_arrive(mailpit_api: AsyncClient) -> None:
    """A template render that produced both an HTML and a plain-text
    body (SUB-F) must actually deliver both parts, not just the HTML
    one — verified against the real MIME message Mailpit received, not
    just the Python-side `EmailMessage` object."""
    tag = str(uuid.uuid4())
    provider = SMTPProvider(
        host=os.environ.get("MAILPIT_HOST", "localhost"),
        port=int(os.environ.get("MAILPIT_SMTP_PORT", "1025")),
        use_tls=False,
        default_from_email="integration-test@dentisflow.invalid",
        default_from_name="Integration Test",
    )
    message = EmailMessage(
        to_email="recipient@dentisflow.invalid",
        subject=f"Mailpit multipart {tag}",
        body_html="<p>HTML body</p>",
        body_text="Plain text body",
    )

    result = await provider.send(message)
    assert result.status == EmailStatus.SUCCESS

    found = await _find_by_subject_tag(mailpit_api, tag)
    assert found is not None, f"message tagged {tag} never appeared in Mailpit"

    detail_resp = await mailpit_api.get(f"/api/v1/message/{found['ID']}")
    detail_resp.raise_for_status()
    detail = detail_resp.json()
    assert "HTML body" in detail["HTML"]
    assert "Plain text body" in detail["Text"]

    await _delete(mailpit_api, found["ID"])


# --------------------------------------------------------------------------- #
# Stage 1 acceptance review: full gateway round-trip through real Mailpit
# delivery, proving the resolver's single policy actually governs what's
# sent -- not just what EmailService.render_default_subject/read_source
# report in isolation (the closure report's own limitation, called out in
# the Stage 1 acceptance review).
# --------------------------------------------------------------------------- #


async def _set_clinic_locale(db_session, clinic_id, locale: str) -> None:
    """The test_clinic fixture sets no communication_language, so
    resolve_clinic_communication_locale would default to "es" --
    outside EMAIL_LOCALES, which would mask the exact en/fr/ar-scoped
    behavior these tests exist to prove."""
    import json

    from sqlalchemy import text

    await db_session.execute(
        text("UPDATE clinics SET settings = CAST(:settings AS jsonb) WHERE id = :id"),
        {"settings": json.dumps({"communication_language": locale}), "id": clinic_id},
    )
    await db_session.commit()


async def _dispatch_through_real_smtp(db_session, mailpit_api: AsyncClient) -> None:
    """Point the shared email_service singleton at the real Mailpit SMTP
    port for the duration of one dispatch, instead of the ConsoleProvider
    TESTING=true normally forces -- jinja env/filters still come from the
    real _initialize(), only the transport is swapped."""
    from app.core.email.service import email_service as _svc

    _svc._initialize()
    _svc._provider = SMTPProvider(
        host=os.environ.get("MAILPIT_HOST", "localhost"),
        port=int(os.environ.get("MAILPIT_SMTP_PORT", "1025")),
        use_tls=False,
        default_from_email="stage1-acceptance@dentisflow.invalid",
        default_from_name="Stage 1 Acceptance",
    )


async def _set_clinic_currency(db_session, clinic_id, currency: str) -> None:
    from sqlalchemy import text

    await db_session.execute(
        text("UPDATE clinics SET currency = :currency WHERE id = :id"),
        {"currency": currency, "id": clinic_id},
    )
    await db_session.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("template_key", "extra_context"),
    [
        pytest.param(
            "budget_sent",
            {
                "treatments": [{"name": "Dental cleaning", "price": "150000", "tooth": None}],
                "budget_number_field": "budget_number",
            },
            id="budget_sent",
        ),
        pytest.param(
            "invoice_sent",
            {
                "items": [{"description": "Filling", "quantity": 1, "line_total": "150000"}],
                "due_date": "2026-12-31",
                "budget_number_field": "invoice_number",
            },
            id="invoice_sent",
        ),
        pytest.param(
            "credit_note_issued",
            {
                "original_invoice_number": "INV-1",
                "budget_number_field": "credit_note_number",
            },
            id="credit_note_issued",
        ),
    ],
)
async def test_financial_email_uses_the_clinics_own_currency_not_a_hardcoded_default(
    db_session, test_patient, mailpit_api: AsyncClient, template_key: str, extra_context: dict
) -> None:
    """Stage 1 acceptance review + final evidence reconciliation:
    send_templated used to hardcode currency="EUR" for every email
    regardless of what the clinic has actually configured
    (Clinic.currency) -- confirmed live, none of these three financial
    types ever pass their own currency, so a clinic billing in LBP (or
    any non-EUR currency) got every one of them mislabeled. All three
    originally-affected types are covered here, not just one, proven
    against a real delivered email each time."""
    from app.modules.notifications.gateway import NotificationGateway

    await _set_clinic_locale(db_session, test_patient.clinic_id, "en")
    await _set_clinic_currency(db_session, test_patient.clinic_id, "LBP")

    tag = str(uuid.uuid4())
    tag_field = extra_context.pop("budget_number_field")
    context = {
        "patient_name": "Jane Doe",
        "clinic_name": "Test Clinic",
        "total": "150000",
        tag_field: tag,
        **extra_context,
    }

    await _dispatch_through_real_smtp(db_session, mailpit_api)
    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        template_key,
        context=context,
        patient_id=test_patient.id,
        to_address=test_patient.email,
    )
    assert msg is not None
    await NotificationGateway.dispatch_outbox(db_session)

    found = await _find_by_body_text(mailpit_api, tag)
    assert found is not None, f"expected the {template_key} email tagged {tag} to arrive"
    detail = (await mailpit_api.get(f"/api/v1/message/{found['ID']}")).json()
    assert tag in detail["HTML"]
    # CUR-03 (financial architecture program, closed 2026-12-16/17): Babel's
    # en-locale output puts a space between a letter currency code and a
    # leading digit ("LBP 150,000") -- this literal predates that fix and
    # still expected the old no-space form, failing on every real send
    # since CUR-03 landed, independent of Environment Finding B's
    # singleton-leak fix above.
    assert "LBP 150,000" in detail["HTML"], detail["HTML"]
    assert "€" not in detail["HTML"]
    assert "$" not in detail["HTML"]
    await _delete(mailpit_api, found["ID"])


@pytest.mark.asyncio
async def test_active_override_wins_over_file_default_at_real_send_time(
    db_session, test_patient, mailpit_api: AsyncClient
) -> None:
    """An active clinic override's own body/subject must be what actually
    leaves the system -- not the real file default, and not something
    the listing endpoint resolves differently from what gets sent."""
    from app.modules.notifications.gateway import NotificationGateway
    from app.modules.notifications.models import NotificationTemplate
    from app.modules.notifications.service import NotificationService

    tag = str(uuid.uuid4())
    override = NotificationTemplate(
        clinic_id=test_patient.clinic_id,
        channel="email",
        template_key="welcome",
        locale="en",
        subject=f"Custom welcome {tag}",
        body_html=f"<p>{{{{ patient_name }}}}, custom override body {tag}</p>",
        is_system=False,
        is_active=True,
    )
    db_session.add(override)
    await db_session.commit()
    await _set_clinic_locale(db_session, test_patient.clinic_id, "en")

    # list_templates must resolve to this exact row, not a virtual entry.
    catalog, _total = await NotificationService.list_templates(
        db_session, test_patient.clinic_id, locale="en", page_size=100
    )
    listed = next(e for e in catalog if e["template_key"] == "welcome")
    assert listed["source"] == "override"
    assert tag in listed["body_html"]

    await _dispatch_through_real_smtp(db_session, mailpit_api)
    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "welcome",
        context={"patient_name": "Jane Doe"},
        patient_id=test_patient.id,
        to_address=test_patient.email,
    )
    assert msg is not None
    await NotificationGateway.dispatch_outbox(db_session)

    found = await _find_by_subject_tag(mailpit_api, tag)
    assert found is not None, f"override-tagged message {tag} never arrived in Mailpit"
    detail = (await mailpit_api.get(f"/api/v1/message/{found['ID']}")).json()
    assert tag in detail["HTML"]
    assert "delighted to welcome you" not in detail["HTML"]
    await _delete(mailpit_api, found["ID"])


@pytest.mark.asyncio
async def test_inactive_override_does_not_shadow_the_real_file_default_at_send_time(
    db_session, test_patient, mailpit_api: AsyncClient
) -> None:
    """An override the clinic has disabled (is_active=False, kept rather
    than deleted) must not be what actually sends -- the real file
    default governs, exactly as NotificationService.get_template's own
    active-only precedence says it should. The listing endpoint may
    still show the disabled override for the clinic's own visibility
    (confirmed separately); this test is about what a patient actually
    receives."""
    from app.modules.notifications.gateway import NotificationGateway
    from app.modules.notifications.models import NotificationTemplate

    tag = str(uuid.uuid4())
    disabled_override = NotificationTemplate(
        clinic_id=test_patient.clinic_id,
        channel="email",
        template_key="welcome",
        locale="en",
        subject=f"Should never be sent {tag}",
        body_html=f"<p>disabled override body {tag}</p>",
        is_system=False,
        is_active=False,
    )
    db_session.add(disabled_override)
    await db_session.commit()
    await _set_clinic_locale(db_session, test_patient.clinic_id, "en")

    await _dispatch_through_real_smtp(db_session, mailpit_api)
    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "welcome",
        context={"patient_name": "Jane Doe"},
        patient_id=test_patient.id,
        to_address=test_patient.email,
    )
    assert msg is not None
    await NotificationGateway.dispatch_outbox(db_session)

    found = await _find_by_subject_tag(mailpit_api, "Welcome to Dentisflow")
    assert found is not None, "expected the real file default subject to be sent"
    detail = (await mailpit_api.get(f"/api/v1/message/{found['ID']}")).json()
    assert "delighted to welcome you" in detail["HTML"]
    assert tag not in detail["HTML"]
    assert tag not in detail["Subject"]
    await _delete(mailpit_api, found["ID"])


# --------------------------------------------------------------------------- #
# Communications Repair Program Stage 2: template test-send, proven against
# real Mailpit delivery across a representative subset -- plain, financial
# (currency correctness carries over from Stage 1), appointment (real ICS
# attachment), and Arabic RTL -- rather than all 66 against live Mailpit.
# The full 66-combination smoke-render already lives in
# test_email_sample_data_rendering.py; this file is what proves ONE
# representative of each shape actually arrives, with real content, through
# the real NotificationGateway.enqueue_test_send -> dispatch_outbox path.
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_test_send_plain_template_arrives_with_real_content(
    db_session, test_clinic, mailpit_api: AsyncClient
) -> None:
    from app.modules.notifications.email_sample_data import get_sample_context
    from app.modules.notifications.gateway import NotificationGateway

    await _dispatch_through_real_smtp(db_session, mailpit_api)
    tag = str(uuid.uuid4())
    context = {**get_sample_context("welcome", "en"), "patient_name": tag}
    msg = await NotificationGateway.enqueue_test_send(
        db_session, test_clinic.id, "welcome", "en", "recipient@dentisflow.invalid", context
    )
    await db_session.commit()
    assert msg.is_test_send is True
    await NotificationGateway.dispatch_outbox(db_session)

    found = await _find_by_body_text(mailpit_api, tag)
    assert found is not None, f"test-send tagged {tag} never arrived in Mailpit"
    detail = (await mailpit_api.get(f"/api/v1/message/{found['ID']}")).json()
    assert tag in detail["HTML"]
    await _delete(mailpit_api, found["ID"])


@pytest.mark.asyncio
async def test_test_send_financial_template_uses_real_clinic_currency(
    db_session, test_clinic, mailpit_api: AsyncClient
) -> None:
    """Stage 1's currency fix must carry through the test-send path
    identically to a real operational send -- same resolver, same
    renderer, same clinic-currency injection."""
    from app.modules.notifications.email_sample_data import get_sample_context
    from app.modules.notifications.gateway import NotificationGateway

    await _set_clinic_currency(db_session, test_clinic.id, "LBP")
    await _dispatch_through_real_smtp(db_session, mailpit_api)

    tag = str(uuid.uuid4())
    context = {**get_sample_context("invoice_sent", "en"), "invoice_number": tag}
    _ = await NotificationGateway.enqueue_test_send(
        db_session, test_clinic.id, "invoice_sent", "en", "recipient@dentisflow.invalid", context
    )
    await db_session.commit()
    await NotificationGateway.dispatch_outbox(db_session)

    found = await _find_by_body_text(mailpit_api, tag)
    assert found is not None, f"test-send tagged {tag} never arrived in Mailpit"
    detail = (await mailpit_api.get(f"/api/v1/message/{found['ID']}")).json()
    assert "LBP" in detail["HTML"]
    assert "€" not in detail["HTML"]
    assert "$" not in detail["HTML"]
    await _delete(mailpit_api, found["ID"])


@pytest.mark.asyncio
async def test_test_send_appointment_template_carries_real_ics_attachment(
    db_session, test_clinic, mailpit_api: AsyncClient
) -> None:
    from app.modules.notifications.email_sample_data import get_sample_context
    from app.modules.notifications.gateway import NotificationGateway

    await _dispatch_through_real_smtp(db_session, mailpit_api)
    tag = str(uuid.uuid4())
    context = {**get_sample_context("appointment_confirmation", "en"), "patient_name": tag}
    _ = await NotificationGateway.enqueue_test_send(
        db_session,
        test_clinic.id,
        "appointment_confirmation",
        "en",
        "recipient@dentisflow.invalid",
        context,
    )
    await db_session.commit()
    await NotificationGateway.dispatch_outbox(db_session)

    found = await _find_by_body_text(mailpit_api, tag)
    assert found is not None, f"test-send tagged {tag} never arrived in Mailpit"
    detail = (await mailpit_api.get(f"/api/v1/message/{found['ID']}")).json()
    attachments = detail.get("Attachments", [])
    assert any(a.get("FileName", "").endswith(".ics") for a in attachments), (
        f"expected a .ics attachment, got {attachments}"
    )
    await _delete(mailpit_api, found["ID"])


@pytest.mark.asyncio
async def test_test_send_arabic_locale_arrives_rtl(
    db_session, test_clinic, mailpit_api: AsyncClient
) -> None:
    from app.modules.notifications.email_sample_data import get_sample_context
    from app.modules.notifications.gateway import NotificationGateway

    await _dispatch_through_real_smtp(db_session, mailpit_api)
    tag = str(uuid.uuid4())
    context = {**get_sample_context("welcome", "ar"), "patient_name": tag}
    _ = await NotificationGateway.enqueue_test_send(
        db_session, test_clinic.id, "welcome", "ar", "recipient@dentisflow.invalid", context
    )
    await db_session.commit()
    await NotificationGateway.dispatch_outbox(db_session)

    found = await _find_by_body_text(mailpit_api, tag)
    assert found is not None, f"Arabic test-send tagged {tag} never arrived in Mailpit"
    detail = (await mailpit_api.get(f"/api/v1/message/{found['ID']}")).json()
    assert 'dir="rtl"' in detail["HTML"]
    await _delete(mailpit_api, found["ID"])
