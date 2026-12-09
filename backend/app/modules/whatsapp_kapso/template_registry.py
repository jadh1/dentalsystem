"""Authoritative WhatsApp template registry.

"Fully managed WhatsApp" mandate, Phase 4. One versioned source of truth
for every WhatsApp proactive-template Dentisflow defines — deliberately
NOT a duplicate of the two tables that already exist for a different
purpose:

- ``notifications.NotificationTemplate`` maps a notification type +
  locale + channel to the Meta template name a CLINIC chose for it
  (clinic-editable, supports a clinic naming its own custom template).
- ``whatsapp_kapso.WhatsappKapsoTemplate`` is the per-clinic CACHE of
  whatever templates actually exist on that clinic's WABA, synced from
  Meta (``KapsoService.sync_templates``), extended this phase with
  provisioning-tracking columns (``wak_0007``).

This module is the third, new thing: the actual CONTENT Dentisflow
intends to submit — one ``NotificationTemplateSpec`` per applicable
notification type, each carrying three language variants (English,
French, Arabic). ``KapsoService.provision_templates_for_clinic``
(service.py) is what turns a spec into a real submission against one
clinic's own WABA, discovering and reusing an already-approved match
before ever creating a new one.

Covers every ``PATIENT_NOTIFICATION_TYPES`` entry (notifications/models.py)
— the five staff-only types (``copilot_morning_digest``,
``staff_task_created``, ``lab_order_status_changed``,
``verifactu_record_rejected``, ``verifactu_cert_expiry``) are correctly
excluded: per notifications/CLAUDE.md, every staff-facing send is
email-only (``channels=["email"]``, ``force_send=True``), so a WhatsApp
template is never applicable to them.

Meta classifies every template here as ``UTILITY`` — each one follows up
on an action the clinic or patient already took (an appointment, a
budget, an invoice, a payment, a completed treatment), never a
promotional push. None need ``AUTHENTICATION`` (no OTP/verification flow
exists in this notification taxonomy); the data model still expresses all
three valid Meta categories (``VALID_CATEGORIES`` below) rather than
hardcoding the assumption that only UTILITY will ever apply.

PII minimization, by deliberate design per parameter set, not by
afterthought: a template's ``parameters`` tuple is the ONLY subset of a
notification type's real context dict that ever reaches Meta —
``KapsoAdapter.send()`` (adapter.py) filters the outbound context down to
exactly this set before building the WhatsApp payload, dropping anything
else (free-text staff notes, itemized treatment/line-item lists Meta's
named-parameter format can't represent as scalars anyway, and — most
deliberately — ``prescription_issued`` never includes a medication name,
only that a prescription exists, since naming a specific drug in a fixed
template can itself reveal a diagnosis).
"""

from __future__ import annotations

from dataclasses import dataclass

#: The three Meta category values that exist, confirmed against Meta's own
#: template-categorization docs (2026-12-09). Every definition below is
#: UTILITY — see this module's own docstring for why — but the type
#: itself intentionally allows all three rather than assuming UTILITY is
#: the only valid value.
VALID_CATEGORIES: tuple[str, ...] = ("AUTHENTICATION", "MARKETING", "UTILITY")

#: Meta's own documented language codes (developers.facebook.com,
#: confirmed 2026-12-09) for the three languages this phase supports.
#: Deliberately not derived from our own ``NotificationPreference
#: .preferred_locale`` 2-letter codes — Meta's own list is its own fixed
#: enumeration (e.g. English needs a region, "en_US", not bare "en").
LOCALE_TO_META_LANGUAGE: dict[str, str] = {
    "en": "en_US",
    "fr": "fr",
    "ar": "ar",
}
SUPPORTED_LOCALES: tuple[str, ...] = tuple(LOCALE_TO_META_LANGUAGE)
#: The reverse lookup Phase 5's approval-reconciliation sweep needs: a
#: ``WhatsappKapsoTemplate`` row stores Meta's own language code (e.g.
#: "en_US"); re-activating it through ``KapsoService.map_template``
#: needs our internal locale code ("en") back.
META_LANGUAGE_TO_LOCALE: dict[str, str] = {v: k for k, v in LOCALE_TO_META_LANGUAGE.items()}

#: One example value per parameter name, per locale — Meta requires an
#: example for every named parameter at submission time. Shared across
#: every template that uses a given parameter name, so e.g.
#: "patient_name"'s example is written once per locale, not 14 times.
PARAMETER_EXAMPLES: dict[str, dict[str, str]] = {
    "en": {
        "patient_name": "Jane Smith",
        "clinic_name": "Smile Dental Clinic",
        "professional_name": "Dr. Carter",
        "appointment_date": "2026-12-15",
        "appointment_time": "10:30",
        "budget_number": "B-2026-045",
        "total": "$350.00",
        "valid_until": "2026-12-31",
        "invoice_number": "INV-2026-112",
        "due_month": "January",
        "issued_date": "2026-12-01",
        "amount": "$120.00",
        "currency": "USD",
        "credit_note_number": "CN-2026-009",
        "treatment_name": "Dental Cleaning",
    },
    "fr": {
        "patient_name": "Marie Dupont",
        "clinic_name": "Clinique Dentaire Sourire",
        "professional_name": "Dr. Lefèvre",
        "appointment_date": "15/12/2026",
        "appointment_time": "10h30",
        "budget_number": "B-2026-045",
        "total": "350,00 €",
        "valid_until": "31/12/2026",
        "invoice_number": "INV-2026-112",
        "due_month": "janvier",
        "issued_date": "01/12/2026",
        "amount": "120,00",
        "currency": "EUR",
        "credit_note_number": "CN-2026-009",
        "treatment_name": "Détartrage",
    },
    "ar": {
        "patient_name": "فاطمة حسن",
        "clinic_name": "عيادة الابتسامة لطب الأسنان",
        "professional_name": "د. أحمد",
        "appointment_date": "2026-12-15",
        "appointment_time": "10:30",
        "budget_number": "B-2026-045",
        "total": "350.00",
        "valid_until": "2026-12-31",
        "invoice_number": "INV-2026-112",
        "due_month": "يناير",
        "issued_date": "2026-12-01",
        "amount": "120.00",
        "currency": "USD",
        "credit_note_number": "CN-2026-009",
        "treatment_name": "تنظيف الأسنان",
    },
}


@dataclass(frozen=True)
class NotificationTemplateSpec:
    """One notification type's WhatsApp template, in every supported
    language. ``notification_type`` doubles as Meta's own template
    ``name`` unconditionally — every value in ``notifications.models
    .NotificationType`` is already lowercase_with_underscores, which is
    exactly Meta's own naming constraint, so there is no second name to
    keep in sync. ``parameters`` is deliberately a SUBSET of that
    notification type's real enqueue-context keys (see the fork research
    this phase's investigation ran directly against ``handlers.py``/
    ``tasks.py``) — scalars only (Meta's named-parameter format cannot
    represent a list, so itemized fields like ``treatments``/``items``/
    ``medications`` are never eligible regardless of PII) and the minimum
    needed for the message to be useful, per this module's own docstring.
    """

    notification_type: str
    category: str
    parameters: tuple[str, ...]
    bodies: dict[str, str]  # locale -> body text with {{param}} placeholders

    #: Bumped whenever ``bodies``/``parameters`` change in a way that
    #: would require a new Meta submission (content is no longer the
    #: same template) — tracked per clinic in ``WhatsappKapsoTemplate
    #: .registry_version`` so a stale provisioning run is detectable.
    version: int = 1

    def __post_init__(self) -> None:
        if self.category not in VALID_CATEGORIES:
            raise ValueError(f"{self.notification_type}: invalid category {self.category!r}")
        missing_locales = set(SUPPORTED_LOCALES) - set(self.bodies)
        if missing_locales:
            raise ValueError(f"{self.notification_type}: missing body for {missing_locales}")
        for locale, body in self.bodies.items():
            for param in self.parameters:
                if f"{{{{{param}}}}}" not in body:
                    raise ValueError(
                        f"{self.notification_type} ({locale}): parameter {param!r} declared "
                        "but not referenced in the body text"
                    )

    def examples(self, locale: str) -> dict[str, str]:
        """Example values for every declared parameter, in ``locale``."""
        table = PARAMETER_EXAMPLES[locale]
        return {param: table[param] for param in self.parameters}


#: Every applicable existing WhatsApp notification workflow — the 14
#: ``PATIENT_NOTIFICATION_TYPES`` entries from notifications/models.py.
#: Order matches that module's own ``NotificationType`` listing.
TEMPLATE_REGISTRY: tuple[NotificationTemplateSpec, ...] = (
    NotificationTemplateSpec(
        notification_type="appointment_confirmation",
        category="UTILITY",
        parameters=(
            "patient_name",
            "professional_name",
            "clinic_name",
            "appointment_date",
            "appointment_time",
        ),
        bodies={
            "en": (
                "Hi {{patient_name}}, your appointment with {{professional_name}} at "
                "{{clinic_name}} is confirmed for {{appointment_date}} at {{appointment_time}}."
            ),
            "fr": (
                "Bonjour {{patient_name}}, votre rendez-vous avec {{professional_name}} à "
                "{{clinic_name}} est confirmé pour le {{appointment_date}} à "
                "{{appointment_time}}."
            ),
            "ar": (
                "مرحبًا {{patient_name}}، تم تأكيد موعدك مع {{professional_name}} في "
                "{{clinic_name}} يوم {{appointment_date}} في الساعة {{appointment_time}}."
            ),
        },
    ),
    NotificationTemplateSpec(
        notification_type="appointment_reminder",
        category="UTILITY",
        parameters=(
            "patient_name",
            "professional_name",
            "clinic_name",
            "appointment_date",
            "appointment_time",
        ),
        bodies={
            "en": (
                "Hi {{patient_name}}, this is a reminder of your appointment with "
                "{{professional_name}} at {{clinic_name}} on {{appointment_date}} at "
                "{{appointment_time}}."
            ),
            "fr": (
                "Bonjour {{patient_name}}, ceci est un rappel de votre rendez-vous avec "
                "{{professional_name}} à {{clinic_name}} le {{appointment_date}} à "
                "{{appointment_time}}."
            ),
            "ar": (
                "مرحبًا {{patient_name}}، هذا تذكير بموعدك مع {{professional_name}} في "
                "{{clinic_name}} يوم {{appointment_date}} في الساعة {{appointment_time}}."
            ),
        },
    ),
    NotificationTemplateSpec(
        notification_type="appointment_cancelled",
        category="UTILITY",
        parameters=("patient_name", "clinic_name", "appointment_date", "appointment_time"),
        bodies={
            "en": (
                "Hi {{patient_name}}, your appointment at {{clinic_name}} on "
                "{{appointment_date}} at {{appointment_time}} has been cancelled. Please "
                "contact us to reschedule."
            ),
            "fr": (
                "Bonjour {{patient_name}}, votre rendez-vous à {{clinic_name}} le "
                "{{appointment_date}} à {{appointment_time}} a été annulé. Veuillez nous "
                "contacter pour le reprogrammer."
            ),
            "ar": (
                "مرحبًا {{patient_name}}، تم إلغاء موعدك في {{clinic_name}} يوم "
                "{{appointment_date}} في الساعة {{appointment_time}}. يرجى التواصل معنا "
                "لإعادة الجدولة."
            ),
        },
    ),
    NotificationTemplateSpec(
        notification_type="appointment_reschedule",
        category="UTILITY",
        parameters=(
            "patient_name",
            "professional_name",
            "clinic_name",
            "appointment_date",
            "appointment_time",
        ),
        bodies={
            "en": (
                "Hi {{patient_name}}, your appointment with {{professional_name}} at "
                "{{clinic_name}} has been rescheduled to {{appointment_date}} at "
                "{{appointment_time}}."
            ),
            "fr": (
                "Bonjour {{patient_name}}, votre rendez-vous avec {{professional_name}} à "
                "{{clinic_name}} a été reprogrammé au {{appointment_date}} à "
                "{{appointment_time}}."
            ),
            "ar": (
                "مرحبًا {{patient_name}}، تمت إعادة جدولة موعدك مع {{professional_name}} في "
                "{{clinic_name}} إلى يوم {{appointment_date}} في الساعة {{appointment_time}}."
            ),
        },
    ),
    NotificationTemplateSpec(
        notification_type="budget_sent",
        category="UTILITY",
        parameters=("patient_name", "budget_number", "total", "clinic_name"),
        bodies={
            "en": (
                "Hi {{patient_name}}, your treatment plan {{budget_number}} from "
                "{{clinic_name}} is ready, totaling {{total}}. Please check your patient "
                "portal for details."
            ),
            "fr": (
                "Bonjour {{patient_name}}, votre devis {{budget_number}} de {{clinic_name}} "
                "est prêt, pour un total de {{total}}. Veuillez consulter votre portail "
                "patient pour plus de détails."
            ),
            "ar": (
                "مرحبًا {{patient_name}}، خطة العلاج رقم {{budget_number}} من "
                "{{clinic_name}} جاهزة بإجمالي {{total}}. يرجى مراجعة بوابة المريض للتفاصيل."
            ),
        },
    ),
    NotificationTemplateSpec(
        notification_type="budget_accepted",
        category="UTILITY",
        parameters=("patient_name", "budget_number", "total", "clinic_name"),
        bodies={
            "en": (
                "Hi {{patient_name}}, thank you for accepting treatment plan "
                "{{budget_number}} ({{total}}) at {{clinic_name}}. We'll be in touch to "
                "schedule your treatment."
            ),
            "fr": (
                "Bonjour {{patient_name}}, merci d'avoir accepté le devis {{budget_number}} "
                "({{total}}) chez {{clinic_name}}. Nous vous contacterons pour planifier "
                "votre traitement."
            ),
            "ar": (
                "مرحبًا {{patient_name}}، شكرًا لقبولك خطة العلاج رقم {{budget_number}} "
                "({{total}}) في {{clinic_name}}. سنتواصل معك لتحديد موعد علاجك."
            ),
        },
    ),
    NotificationTemplateSpec(
        notification_type="budget_reminder",
        category="UTILITY",
        parameters=("patient_name", "budget_number", "total", "valid_until", "clinic_name"),
        bodies={
            "en": (
                "Hi {{patient_name}}, your treatment plan {{budget_number}} ({{total}}) "
                "from {{clinic_name}} is still awaiting your response and is valid until "
                "{{valid_until}}."
            ),
            "fr": (
                "Bonjour {{patient_name}}, votre devis {{budget_number}} ({{total}}) de "
                "{{clinic_name}} est toujours en attente de votre réponse et reste valable "
                "jusqu'au {{valid_until}}."
            ),
            "ar": (
                "مرحبًا {{patient_name}}، لا تزال خطة العلاج رقم {{budget_number}} "
                "({{total}}) من {{clinic_name}} بانتظار ردك، وهي صالحة حتى {{valid_until}}."
            ),
        },
    ),
    NotificationTemplateSpec(
        notification_type="invoice_sent",
        category="UTILITY",
        parameters=("patient_name", "invoice_number", "total", "clinic_name"),
        bodies={
            "en": (
                "Hi {{patient_name}}, your invoice {{invoice_number}} from {{clinic_name}} "
                "for {{total}} is ready. Please check your patient portal for details."
            ),
            "fr": (
                "Bonjour {{patient_name}}, votre facture {{invoice_number}} de "
                "{{clinic_name}} d'un montant de {{total}} est prête. Veuillez consulter "
                "votre portail patient pour plus de détails."
            ),
            "ar": (
                "مرحبًا {{patient_name}}، فاتورتك رقم {{invoice_number}} من "
                "{{clinic_name}} بقيمة {{total}} جاهزة. يرجى مراجعة بوابة المريض للتفاصيل."
            ),
        },
    ),
    NotificationTemplateSpec(
        notification_type="recall_reminder",
        category="UTILITY",
        parameters=("patient_name", "due_month", "clinic_name"),
        bodies={
            "en": (
                "Hi {{patient_name}}, it's time for your routine check-up at "
                "{{clinic_name}}, due in {{due_month}}. Please call us to schedule."
            ),
            "fr": (
                "Bonjour {{patient_name}}, il est temps pour votre contrôle de routine chez "
                "{{clinic_name}}, prévu en {{due_month}}. Veuillez nous appeler pour "
                "prendre rendez-vous."
            ),
            "ar": (
                "مرحبًا {{patient_name}}، حان وقت فحصك الدوري في {{clinic_name}}، "
                "المستحق في {{due_month}}. يرجى الاتصال بنا لتحديد موعد."
            ),
        },
    ),
    NotificationTemplateSpec(
        notification_type="welcome",
        category="UTILITY",
        parameters=("patient_name", "clinic_name"),
        bodies={
            "en": (
                "Welcome {{patient_name}}! Thank you for choosing {{clinic_name}}. We look "
                "forward to taking care of your dental health."
            ),
            "fr": (
                "Bienvenue {{patient_name}} ! Merci d'avoir choisi {{clinic_name}}. Nous "
                "sommes ravis de prendre soin de votre santé dentaire."
            ),
            "ar": (
                "مرحبًا بك {{patient_name}}! شكرًا لاختيارك {{clinic_name}}. يسعدنا "
                "الاهتمام بصحة أسنانك."
            ),
        },
    ),
    NotificationTemplateSpec(
        notification_type="prescription_issued",
        category="UTILITY",
        # Deliberately excludes the medication name/list — see this
        # module's own docstring on PII minimization.
        parameters=("patient_name", "issued_date", "clinic_name"),
        bodies={
            "en": (
                "Hi {{patient_name}}, a new prescription was issued for you at "
                "{{clinic_name}} on {{issued_date}}. Please check your patient portal for "
                "details."
            ),
            "fr": (
                "Bonjour {{patient_name}}, une nouvelle prescription a été émise pour vous "
                "chez {{clinic_name}} le {{issued_date}}. Veuillez consulter votre portail "
                "patient pour plus de détails."
            ),
            "ar": (
                "مرحبًا {{patient_name}}، تم إصدار روشتة جديدة لك في {{clinic_name}} "
                "بتاريخ {{issued_date}}. يرجى مراجعة بوابة المريض للتفاصيل."
            ),
        },
    ),
    NotificationTemplateSpec(
        notification_type="payment_recorded",
        category="UTILITY",
        parameters=("patient_name", "amount", "currency", "clinic_name"),
        bodies={
            "en": (
                "Hi {{patient_name}}, we've recorded your payment of {{amount}} "
                "{{currency}} at {{clinic_name}}. Thank you!"
            ),
            "fr": (
                "Bonjour {{patient_name}}, nous avons enregistré votre paiement de "
                "{{amount}} {{currency}} chez {{clinic_name}}. Merci !"
            ),
            "ar": (
                "مرحبًا {{patient_name}}، لقد سجّلنا دفعتك بقيمة {{amount}} {{currency}} "
                "في {{clinic_name}}. شكرًا لك!"
            ),
        },
    ),
    NotificationTemplateSpec(
        notification_type="credit_note_issued",
        category="UTILITY",
        parameters=("patient_name", "credit_note_number", "total", "clinic_name"),
        bodies={
            "en": (
                "Hi {{patient_name}}, a credit note {{credit_note_number}} for {{total}} "
                "has been issued to you by {{clinic_name}}."
            ),
            "fr": (
                "Bonjour {{patient_name}}, un avoir {{credit_note_number}} de {{total}} "
                "vous a été émis par {{clinic_name}}."
            ),
            "ar": (
                "مرحبًا {{patient_name}}، تم إصدار إشعار دائن رقم {{credit_note_number}} "
                "بقيمة {{total}} لك من {{clinic_name}}."
            ),
        },
    ),
    NotificationTemplateSpec(
        notification_type="treatment_completed",
        category="UTILITY",
        parameters=("patient_name", "treatment_name", "clinic_name"),
        bodies={
            "en": (
                "Hi {{patient_name}}, your treatment ({{treatment_name}}) at "
                "{{clinic_name}} has been completed. Thank you for trusting us with your "
                "care."
            ),
            "fr": (
                "Bonjour {{patient_name}}, votre traitement ({{treatment_name}}) chez "
                "{{clinic_name}} est terminé. Merci de votre confiance."
            ),
            "ar": (
                "مرحبًا {{patient_name}}، تم إنجاز علاجك ({{treatment_name}}) في "
                "{{clinic_name}}. شكرًا لثقتك بنا."
            ),
        },
    ),
)

_BY_TYPE: dict[str, NotificationTemplateSpec] = {
    spec.notification_type: spec for spec in TEMPLATE_REGISTRY
}
if len(_BY_TYPE) != len(TEMPLATE_REGISTRY):
    raise RuntimeError("TEMPLATE_REGISTRY has a duplicate notification_type")


def get_spec(notification_type: str) -> NotificationTemplateSpec | None:
    return _BY_TYPE.get(notification_type)


def parameters_for(notification_type: str) -> tuple[str, ...] | None:
    """The exact parameter set to send for this notification type, or
    ``None`` if it isn't in the registry at all (meaning: don't filter —
    an admin-mapped custom template outside this registry gets today's
    unfiltered behavior, never silently broken by a registry that
    doesn't know about it)."""
    spec = _BY_TYPE.get(notification_type)
    return spec.parameters if spec is not None else None
