"""Complete organization resolution matrix + domain-gated sender
identity (SUB-J task 4).

Every row of the plan's own resolution matrix, exercised directly
against ``EmailService.resolve_email_availability``/``send`` — not an
approximation. SUB-K (domain verification) has not shipped yet, so
every domain-gate test exercises the "no verified custom domain exists"
fallback branch: the org's `from_email` must equal the platform's own
`RESEND_SENDING_DOMAIN`.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, Organization
from app.core.email.providers.base import EmailMessage, EmailResult
from app.core.email.service import EmailAvailability, email_service
from app.modules.notifications.models import ClinicSmtpSettings, OrganizationEmailSettings


async def _org(db: AsyncSession, name: str = "SUB-J Resolution Test Org") -> Organization:
    org = Organization(id=uuid4(), name=name)
    db.add(org)
    await db.flush()
    return org


async def _clinic_in_org(db: AsyncSession, organization_id, name: str = "Org Clinic") -> Clinic:
    clinic = Clinic(
        id=uuid4(),
        name=name,
        tax_id=f"ORG-{uuid4().hex[:8]}",
        organization_id=organization_id,
        address={"street": "Test St", "city": "Madrid"},
        settings={},
    )
    db.add(clinic)
    await db.flush()
    return clinic


async def _clinic_smtp(db: AsyncSession, clinic_id, **overrides) -> ClinicSmtpSettings:
    row = ClinicSmtpSettings(clinic_id=clinic_id, **overrides)
    db.add(row)
    await db.flush()
    return row


async def _org_settings(
    db: AsyncSession, organization_id, **overrides
) -> OrganizationEmailSettings:
    row = OrganizationEmailSettings(organization_id=organization_id, **overrides)
    db.add(row)
    await db.flush()
    return row


# --------------------------------------------------------------------------- #
# Matrix row 1: clinic absent, org absent -> GLOBAL_FALLBACK (today's exact
# behavior, unaffected by this feature).
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_no_org_row_behaves_exactly_as_today(db_session):
    org = await _org(db_session)
    clinic = await _clinic_in_org(db_session, org.id)

    availability, provider = await email_service.resolve_email_availability(db_session, clinic.id)
    assert availability is EmailAvailability.GLOBAL_FALLBACK
    assert provider is None


# --------------------------------------------------------------------------- #
# Matrix row 2: clinic absent, org present with SMTP configured ->
# AVAILABLE, org's SMTP provider.
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_clinic_absent_org_smtp_configured_is_available_via_org_provider(db_session):
    org = await _org(db_session)
    clinic = await _clinic_in_org(db_session, org.id)
    await _org_settings(
        db_session,
        org.id,
        smtp_host="org-smtp.example.com",
        smtp_port=587,
        from_email="noreply@dentisflow.test",
    )

    availability, provider = await email_service.resolve_email_availability(db_session, clinic.id)
    assert availability is EmailAvailability.AVAILABLE
    assert provider is not None
    assert provider.name == "smtp"


# --------------------------------------------------------------------------- #
# Matrix row 3: clinic absent, org present identity-only (no SMTP) ->
# GLOBAL_FALLBACK for availability, but send() applies the org's
# from_name/from_email/reply_to — gated by the domain rule.
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_identity_only_org_resolves_global_fallback_for_availability(db_session):
    org = await _org(db_session)
    clinic = await _clinic_in_org(db_session, org.id)
    await _org_settings(
        db_session, org.id, from_name="Acme Dental", from_email="billing@platform.test"
    )

    availability, provider = await email_service.resolve_email_availability(db_session, clinic.id)
    assert availability is EmailAvailability.GLOBAL_FALLBACK
    assert provider is None


# --------------------------------------------------------------------------- #
# Matrix row 4: clinic active+valid, allow_clinic_smtp_override True
# (default) or absent org row -> AVAILABLE, clinic's own SMTP (today's
# exact behavior).
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_active_clinic_smtp_honored_when_override_allowed_default(db_session):
    org = await _org(db_session)
    clinic = await _clinic_in_org(db_session, org.id)
    await _clinic_smtp(db_session, clinic.id, provider="smtp", host="clinic-smtp.example.com")
    await _org_settings(db_session, org.id)  # allow_clinic_smtp_override defaults True

    availability, provider = await email_service.resolve_email_availability(db_session, clinic.id)
    assert availability is EmailAvailability.AVAILABLE
    assert provider is not None


@pytest.mark.asyncio
async def test_active_clinic_smtp_honored_with_no_org_row_at_all(db_session):
    org = await _org(db_session)
    clinic = await _clinic_in_org(db_session, org.id)
    await _clinic_smtp(db_session, clinic.id, provider="smtp", host="clinic-smtp.example.com")

    availability, provider = await email_service.resolve_email_availability(db_session, clinic.id)
    assert availability is EmailAvailability.AVAILABLE
    assert provider is not None


# --------------------------------------------------------------------------- #
# Matrix row 5: clinic active+valid, allow_clinic_smtp_override=False,
# org present -> clinic row ignored entirely, resolves as if absent
# (falls to the org/global rows above).
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_override_disabled_falls_through_to_org_smtp(db_session):
    org = await _org(db_session)
    clinic = await _clinic_in_org(db_session, org.id)
    await _clinic_smtp(db_session, clinic.id, provider="smtp", host="clinic-smtp.example.com")
    await _org_settings(
        db_session,
        org.id,
        allow_clinic_smtp_override=False,
        smtp_host="org-smtp.example.com",
        from_email="noreply@dentisflow.test",
    )

    availability, provider = await email_service.resolve_email_availability(db_session, clinic.id)
    assert availability is EmailAvailability.AVAILABLE
    assert provider is not None
    assert provider.name == "smtp"


@pytest.mark.asyncio
async def test_override_disabled_with_no_org_smtp_falls_through_to_global(db_session):
    org = await _org(db_session)
    clinic = await _clinic_in_org(db_session, org.id)
    await _clinic_smtp(db_session, clinic.id, provider="smtp", host="clinic-smtp.example.com")
    await _org_settings(db_session, org.id, allow_clinic_smtp_override=False)

    availability, provider = await email_service.resolve_email_availability(db_session, clinic.id)
    assert availability is EmailAvailability.GLOBAL_FALLBACK
    assert provider is None


# --------------------------------------------------------------------------- #
# Matrix row 6 is test_active_clinic_smtp_honored_with_no_org_row_at_all
# above — "allow_clinic_smtp_override=False, absent org" cannot occur
# (the field only exists on an org row), already proven equivalent to
# "no policy exists yet".
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# Matrix row 7: smtp selected, no host (incomplete) -> INVALID_CONFIG,
# org tier never consulted (today's exact behavior).
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_incomplete_clinic_smtp_is_invalid_config_org_never_consulted(db_session):
    org = await _org(db_session)
    clinic = await _clinic_in_org(db_session, org.id)
    await _clinic_smtp(db_session, clinic.id, provider="smtp", host=None)
    await _org_settings(
        db_session, org.id, smtp_host="org-smtp.example.com", from_email="noreply@dentisflow.test"
    )

    availability, provider = await email_service.resolve_email_availability(db_session, clinic.id)
    assert availability is EmailAvailability.INVALID_CONFIG
    assert provider is None


# --------------------------------------------------------------------------- #
# Matrix row 8: clinic disabled -> DISABLED, never falls through.
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_disabled_clinic_never_falls_through_to_org(db_session):
    org = await _org(db_session)
    clinic = await _clinic_in_org(db_session, org.id)
    await _clinic_smtp(db_session, clinic.id, provider="disabled")
    await _org_settings(
        db_session, org.id, smtp_host="org-smtp.example.com", from_email="noreply@dentisflow.test"
    )

    availability, provider = await email_service.resolve_email_availability(db_session, clinic.id)
    assert availability is EmailAvailability.DISABLED
    assert provider is None


# --------------------------------------------------------------------------- #
# Domain-gated sender identity.
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_org_identity_from_email_must_match_platform_domain_without_verified_custom_domain(
    db_session, monkeypatch
):
    from app.config import settings as app_settings

    monkeypatch.setattr(app_settings, "RESEND_SENDING_DOMAIN", "dentisflow.test")

    org = await _org(db_session)
    clinic = await _clinic_in_org(db_session, org.id)
    await _org_settings(
        db_session,
        org.id,
        from_name="Acme Dental",
        from_email="billing@some-domain-they-do-not-own.com",
    )

    message = EmailMessage(to_email="patient@example.com", subject="x", body_html="<p>x</p>")
    await email_service.send(message, db=db_session, clinic_id=clinic.id)

    # Rejected at send-time too: the message must never end up carrying
    # the unauthorized domain.
    assert message.from_email != "billing@some-domain-they-do-not-own.com"


@pytest.mark.asyncio
async def test_org_identity_from_email_allowed_on_platform_domain_local_part_customization(
    db_session, monkeypatch
):
    from app.config import settings as app_settings

    monkeypatch.setattr(app_settings, "RESEND_SENDING_DOMAIN", "dentisflow.test")

    org = await _org(db_session)
    clinic = await _clinic_in_org(db_session, org.id)
    await _org_settings(
        db_session, org.id, from_name="Acme Dental", from_email="billing@dentisflow.test"
    )

    message = EmailMessage(to_email="patient@example.com", subject="x", body_html="<p>x</p>")
    await email_service.send(message, db=db_session, clinic_id=clinic.id)

    assert message.from_email == "billing@dentisflow.test"
    assert message.from_name == "Acme Dental"


# --------------------------------------------------------------------------- #
# Sender-purpose routing precedence (2026-12-13): an organization's own
# sender identity must still win over the new purpose-based platform
# default — purpose routing only fills in when NEITHER the caller NOR an
# org identity already set message.from_email.
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_org_identity_wins_over_purpose_routing(db_session, monkeypatch):
    from app.config import settings as app_settings

    monkeypatch.setattr(app_settings, "RESEND_SENDING_DOMAIN", "dentisflow.test")

    org = await _org(db_session)
    clinic = await _clinic_in_org(db_session, org.id)
    await _org_settings(
        db_session, org.id, from_name="Acme Dental", from_email="custom@dentisflow.test"
    )

    message = EmailMessage(to_email="patient@example.com", subject="x", body_html="<p>x</p>")
    # template_key would normally route this to billing@ — the org's own
    # identity must still take priority.
    await email_service.send(
        message, db=db_session, clinic_id=clinic.id, template_key="invoice_sent"
    )

    assert message.from_email == "custom@dentisflow.test"


@pytest.mark.asyncio
async def test_purpose_routing_applies_when_no_org_identity_exists(db_session, monkeypatch):
    from app.config import settings as app_settings

    monkeypatch.setattr(app_settings, "RESEND_SENDING_DOMAIN", "dentisflow.test")

    org = await _org(db_session)
    clinic = await _clinic_in_org(db_session, org.id)
    # No OrganizationEmailSettings row at all.

    message = EmailMessage(to_email="patient@example.com", subject="x", body_html="<p>x</p>")
    await email_service.send(
        message, db=db_session, clinic_id=clinic.id, template_key="invoice_sent"
    )

    assert message.from_email == "billing@dentisflow.test"


@pytest.mark.asyncio
async def test_no_template_key_keeps_the_single_flat_default(db_session, monkeypatch):
    """Non-templated send() calls (template_key=None, e.g. a raw
    connection-test send) must be completely unaffected by this feature."""
    from app.config import settings as app_settings

    monkeypatch.setattr(app_settings, "RESEND_SENDING_DOMAIN", "dentisflow.test")

    org = await _org(db_session)
    clinic = await _clinic_in_org(db_session, org.id)

    message = EmailMessage(to_email="patient@example.com", subject="x", body_html="<p>x</p>")
    await email_service.send(message, db=db_session, clinic_id=clinic.id)

    assert message.from_email == app_settings.EMAIL_FROM_ADDRESS


@pytest.mark.asyncio
async def test_explicit_caller_from_email_wins_over_purpose_routing(db_session, monkeypatch):
    from app.config import settings as app_settings

    monkeypatch.setattr(app_settings, "RESEND_SENDING_DOMAIN", "dentisflow.test")

    org = await _org(db_session)
    clinic = await _clinic_in_org(db_session, org.id)

    message = EmailMessage(
        to_email="patient@example.com",
        subject="x",
        body_html="<p>x</p>",
        from_email="explicit@dentisflow.test",
    )
    await email_service.send(
        message, db=db_session, clinic_id=clinic.id, template_key="invoice_sent"
    )

    assert message.from_email == "explicit@dentisflow.test"


# --------------------------------------------------------------------------- #
# GitHub #104 (DF-103): the platform From/default must never override a
# validated custom SMTP connection's own identity — the clinic's own, or
# the organization's own. `send()` must leave `message.from_email`/
# `from_name` empty when the chosen provider is a custom SMTPProvider, so
# that provider's own `_build_message`/`send()` fall back to ITS configured
# identity instead (providers/smtp.py already prefers `message.from_email`
# when set, over its own `_default_from_email`).
# --------------------------------------------------------------------------- #
async def _capture_smtp_send(monkeypatch):
    """Monkeypatch SMTPProvider.send to capture (provider_instance, message)
    instead of attempting a real SMTP connection, and return a canned
    success — the same role a real network mock would play, without one."""
    from app.core.email.providers.base import EmailStatus
    from app.core.email.providers.smtp import SMTPProvider

    captured: dict = {}

    async def fake_send(self, email, idempotency_key=None):  # noqa: ARG001
        captured["provider"] = self
        captured["message"] = email
        return EmailResult(status=EmailStatus.SUCCESS, provider="smtp")

    monkeypatch.setattr(SMTPProvider, "send", fake_send)
    return captured


@pytest.mark.asyncio
async def test_clinics_own_smtp_identity_is_not_overridden_by_platform_default(
    db_session, monkeypatch
):
    captured = await _capture_smtp_send(monkeypatch)

    org = await _org(db_session)
    clinic = await _clinic_in_org(db_session, org.id)
    await _clinic_smtp(
        db_session,
        clinic.id,
        provider="smtp",
        host="clinic-smtp.example.com",
        from_email="clinic-own@clinic.example.com",
        from_name="Clinic Own Identity",
    )
    await _org_settings(db_session, org.id)  # allow_clinic_smtp_override defaults True

    message = EmailMessage(to_email="patient@example.com", subject="x", body_html="<p>x</p>")
    result = await email_service.send(
        message, db=db_session, clinic_id=clinic.id, template_key="invoice_sent"
    )

    assert result.status.value == "success"
    # The platform default must never have been written onto the message —
    # the provider's own configured identity is what must win.
    assert not captured["message"].from_email
    assert captured["provider"]._default_from_email == "clinic-own@clinic.example.com"
    assert captured["provider"]._default_from_name == "Clinic Own Identity"


@pytest.mark.asyncio
async def test_org_owned_smtp_identity_is_not_overridden_by_platform_default(
    db_session, monkeypatch
):
    captured = await _capture_smtp_send(monkeypatch)

    org = await _org(db_session)
    clinic = await _clinic_in_org(db_session, org.id)
    await _org_settings(
        db_session,
        org.id,
        smtp_host="org-smtp.example.com",
        from_email="org-own@org.example.com",
        from_name="Org Own Identity",
        reply_to="replies@org.example.com",
    )

    message = EmailMessage(to_email="patient@example.com", subject="x", body_html="<p>x</p>")
    result = await email_service.send(
        message, db=db_session, clinic_id=clinic.id, template_key="invoice_sent"
    )

    assert result.status.value == "success"
    assert not captured["message"].from_email
    assert captured["provider"]._default_from_email == "org-own@org.example.com"
    assert captured["provider"]._default_from_name == "Org Own Identity"
    # GitHub #104's secondary finding: organization Reply-To used to be
    # applied only in the GLOBAL_FALLBACK (identity-only) branch, silently
    # dropped whenever the org's own SMTP was the one actually sending.
    assert captured["message"].reply_to == "replies@org.example.com"
