"""Locale parity for the email templates (issue #343).

Every locale under ``backend/templates/email/`` must ship the same file
set. The renderer's locale → ``default/`` → bare-key fallback chain
(``app/core/email/service.py``) silently hides a missing translation, so
without this ratchet a new template added in one language degrades to
another language for everyone else — which is exactly how ``en`` lost
the verifactu ``.txt`` bodies and ``es``/``fr``/``pt`` never got
``invoice_sent`` before this test existed.

``pt-BR`` is a host overlay (#509): it may ship only the templates whose
wording differs from European Portuguese. Missing keys fall through to
``pt/`` in ``EmailService._render_template``.
"""

from __future__ import annotations

from pathlib import Path

from app.core.auth.schemas import RESET_EMAIL_LOCALES
from app.core.email.service import TEMPLATES_DIR

EXPECTED_LOCALES = {"es", "en", "fr", "pt", "ta", "te", "hi", "de", "hu", "pl", "it", "ar"}
# Overlay dirs: subset of templates, not subject to full-file parity.
OVERLAY_LOCALES = {"pt-BR"}

# password_reset is deliberately scoped to RESET_EMAIL_LOCALES only (not
# every locale) — the reference locale "es" never ships it, so every
# locale in RESET_EMAIL_LOCALES legitimately has it as an "extra".
_PASSWORD_RESET_TEMPLATES = {"password_reset.html", "password_reset.txt"}
# appointment_reschedule ships in English, French and Arabic only (by
# product decision, not every locale) — the reference locale "es" never
# ships it either, same shape as password_reset above. Coincidentally
# the same three locales as RESET_EMAIL_LOCALES, so union rather than
# overwrite that mapping.
_APPOINTMENT_RESCHEDULE_TEMPLATES = {"appointment_reschedule.html"}
# B34 (Phase 1 reconciliation, Phase 2 implementation): the four new
# patient-facing notification types, same en/ar/fr-only shape as
# appointment_reschedule above.
_B34_PATIENT_FACING_TEMPLATES = {
    "prescription_issued.html",
    "payment_recorded.html",
    "credit_note_issued.html",
    "treatment_completed.html",
}
# Email Integration Program, SUB-C (Dec 2 2026): the delivery-failure
# admin alert is deliberately scoped to en/ar/fr only, unlike B34's two
# staff-facing types below it — this is a small, self-contained defect
# repair, and the full-locale template rollout for new alert types is
# explicitly SUB-F's work, not this task's. A real, documented scope
# choice (same mechanism as password_reset/appointment_reschedule), not
# an oversight.
_FAILURE_ALERT_TEMPLATES = {"email_delivery_failure_alert.html"}
# SUB-B: the account email-verification message is a new, self-contained
# feature (schema landed first; the send/verify endpoints and this
# template are the rest of it) — same en/ar/fr-only shape as every other
# entry in this dict, not a full-locale rollout.
_EMAIL_VERIFICATION_TEMPLATES = {"email_verification.html"}
LOCALE_ONLY_TEMPLATES: dict[str, set[str]] = {
    locale: (
        _PASSWORD_RESET_TEMPLATES
        | _APPOINTMENT_RESCHEDULE_TEMPLATES
        | _B34_PATIENT_FACING_TEMPLATES
        | _FAILURE_ALERT_TEMPLATES
        | _EMAIL_VERIFICATION_TEMPLATES
    )
    for locale in RESET_EMAIL_LOCALES
}
# B34's two staff-facing types (internal notifications, never sent to a
# patient) ship in every locale, same as the only other internal
# notification template, copilot_morning_digest — no narrower exception.

# Country-specific templates a locale deliberately does not ship: Telugu
# targets Indian clinics, which never run Spain's Verifactu (AEAT).
_VERIFACTU_TEMPLATES = {
    "verifactu_cert_expiry.html",
    "verifactu_cert_expiry.txt",
    "verifactu_record_rejected.html",
    "verifactu_record_rejected.txt",
}
COUNTRY_EXEMPT: dict[str, set[str]] = {
    "te": _VERIFACTU_TEMPLATES,
    "hi": _VERIFACTU_TEMPLATES,
}


def _locale_dirs() -> dict[str, Path]:
    return {p.name: p for p in TEMPLATES_DIR.iterdir() if p.is_dir()}


def test_all_communication_locales_present() -> None:
    assert EXPECTED_LOCALES <= set(_locale_dirs())
    # Overlay dirs are optional extras on top of the full set.
    assert set(_locale_dirs()) - OVERLAY_LOCALES == EXPECTED_LOCALES


def test_every_locale_ships_the_same_template_set() -> None:
    dirs = _locale_dirs()
    reference_locale = "es"
    reference = {f.name for f in dirs[reference_locale].iterdir() if f.is_file()}
    assert reference, "reference locale has no templates"

    for locale, path in sorted(dirs.items()):
        if locale in OVERLAY_LOCALES:
            continue
        files = {f.name for f in path.iterdir() if f.is_file()}
        missing = reference - files - COUNTRY_EXEMPT.get(locale, set())
        extra = files - reference - LOCALE_ONLY_TEMPLATES.get(locale, set())
        assert not missing and not extra, (
            f"{locale}/ is out of parity with {reference_locale}/: "
            f"missing={sorted(missing)} extra={sorted(extra)}"
        )


def test_pt_br_overlay_is_a_strict_subset_of_pt() -> None:
    """pt-BR may only override files that exist in pt/; no orphans."""
    dirs = _locale_dirs()
    if "pt-BR" not in dirs:
        return
    pt_files = {f.name for f in dirs["pt"].iterdir() if f.is_file()}
    br_files = {f.name for f in dirs["pt-BR"].iterdir() if f.is_file()}
    assert br_files, "pt-BR/ exists but is empty — remove the directory"
    assert br_files <= pt_files, f"pt-BR/ has files not in pt/: {sorted(br_files - pt_files)}"
    # Every overlay file must differ from pt (otherwise delete it
    # and fall back). Identical copies defeat the overlay design.
    for name in sorted(br_files):
        pt_text = (dirs["pt"] / name).read_text(encoding="utf-8")
        br_text = (dirs["pt-BR"] / name).read_text(encoding="utf-8")
        assert pt_text != br_text, (
            f"pt-BR/{name} is identical to pt/{name} — delete it and let the renderer fall back"
        )


def test_language_gate_accepts_every_template_locale() -> None:
    """The SystemSetup / communications-PATCH gate must match the shipped
    template set — a locale with templates but no gate entry (or vice
    versa) is a drift bug."""
    from app.core.auth.router import _CommunicationsSettingsPatch
    from app.core.auth.schemas import SystemSetup

    for locale in sorted(EXPECTED_LOCALES):
        assert _CommunicationsSettingsPatch(language=locale).language == locale
        setup = SystemSetup(
            admin_first_name="A",
            admin_last_name="B",
            admin_email="admin@example.com",
            admin_password="password12345",
            clinic_name="X",
            clinic_tax_id="B12345678",
            language=locale,
        )
        assert setup.language == locale


def test_language_gate_accepts_pt_br_overlay() -> None:
    """pt-BR is a host overlay (#509): accepted as a communication language."""
    from app.core.auth.router import _CommunicationsSettingsPatch
    from app.core.auth.schemas import SystemSetup

    assert _CommunicationsSettingsPatch(language="pt-BR").language == "pt-BR"
    setup = SystemSetup(
        admin_first_name="A",
        admin_last_name="B",
        admin_email="admin@example.com",
        admin_password="password12345",
        clinic_name="X",
        clinic_tax_id="B12345678",
        language="pt-BR",
    )
    assert setup.language == "pt-BR"


def test_pt_br_email_falls_back_to_pt_for_missing_templates() -> None:
    """Templates not overridden in pt-BR, resolve through pt (#509)."""
    from app.core.email.service import EmailService

    service = EmailService()
    service._initialize()
    # appointment_confirmation ships only under pt/ (no BR wording delta).
    rendered = service._render_template(
        "appointment_confirmation",
        "pt-BR",
        {"clinic_name": "Clínica Teste", "patient_name": "Ana"},
    )
    assert rendered is not None
    pt = service._render_template(
        "appointment_confirmation",
        "pt",
        {"clinic_name": "Clínica Teste", "patient_name": "Ana"},
    )
    # The pt template is reused. base.html stamps the requested locale
    # into <html lang>, so the documents differ only by that attribute.
    assert rendered.replace('lang="pt-BR"', 'lang="pt"', 1) == pt


def test_pt_br_email_uses_overlay_when_present() -> None:
    """Templates that exist under pt-BR/ win over the pt/ fallback."""
    from app.core.email.service import EmailService

    service = EmailService()
    service._initialize()
    br = service._render_template(
        "invoice_sent",
        "pt-BR",
        {"clinic_name": "Clínica Teste", "invoice_number": "1", "patient_name": "Ana"},
    )
    pt = service._render_template(
        "invoice_sent",
        "pt",
        {"clinic_name": "Clínica Teste", "invoice_number": "1", "patient_name": "Ana"},
    )
    assert br is not None and pt is not None
    assert br != pt
    assert "entrar em contato" in br
    assert "Enviamos-lhe" not in br


def test_templates_are_nonempty_and_html_extends_base() -> None:
    for locale, path in _locale_dirs().items():
        for f in path.iterdir():
            content = f.read_text(encoding="utf-8")
            assert content.strip(), f"{locale}/{f.name} is empty"
            if f.suffix == ".html":
                assert 'extends "base.html"' in content, (
                    f"{locale}/{f.name} does not extend base.html"
                )


def test_exempt_template_falls_back_to_english() -> None:
    """A country-specific template missing from a locale renders the English one."""
    from app.core.email.service import EmailService

    service = EmailService()
    service._initialize()
    html = service._render_template(
        "verifactu_cert_expiry",
        "hi",
        {"admin_name": "A", "clinic_name": "C", "is_expired": True, "valid_until": "x"},
    )
    assert html is not None and "Verifactu certificate" in html
