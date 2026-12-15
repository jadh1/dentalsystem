"""Communications Repair Program, Stage 2: synthetic sample data for
every file-backed email template.

``EmailService.required_variables()`` only sees flat, top-level Jinja
names (``meta.find_undeclared_variables`` has no notion of
``item.line_total`` or ``t.price``) -- it cannot drive preview/test-send
sample data on its own for any template with a nested loop. This module
is hand-built directly against the real templates under
``backend/templates/email/en/*.html`` instead, one entry per one of the
22 real ``EMAIL_TEMPLATE_KEYS`` (see ``email_template_catalog.py``), so
every nested/collection shape (``invoice_sent``'s ``items``,
``budget_sent``'s ``treatments``, ``copilot_morning_digest``'s three
independent collections) renders correctly out of the box.

Every value here is synthetic -- no real patient, clinic, or financial
data. ``en``/``fr``/``ar`` each get their own realistic names and
free-text content (not the same English copy-pasted three times), since
Stage 2 previews/test-sends must prove rendering parity across all three
supported languages, including Arabic RTL.
"""

from __future__ import annotations

import datetime as dt
from uuid import UUID

from app.core.email.ics import appointment_calendar_context

#: A fixed, synthetic appointment identity -- reused by every sample
#: context that needs one, so the generated .ics UID is stable across
#: calls rather than a fresh random one each time.
_SAMPLE_APPOINTMENT_ID = UUID("00000000-0000-0000-0000-000000000001")
_SAMPLE_APPOINTMENT_START = dt.datetime(2026, 12, 22, 10, 30, tzinfo=dt.UTC)
_SAMPLE_APPOINTMENT_END = dt.datetime(2026, 12, 22, 11, 0, tzinfo=dt.UTC)


def _sample_calendar_context(clinic_name: str) -> dict:
    """Real ``add_to_calendar`` links *and* a real ``_ics_attachment`` --
    reuses ``appointment_calendar_context`` (the same single authoritative
    builder every real appointment handler already calls) rather than
    hand-rolling a lookalike dict, so a test-send of an appointment email
    carries a genuine, byte-correct .ics file, not just the calendar
    links."""
    return appointment_calendar_context(
        appointment_id=_SAMPLE_APPOINTMENT_ID,
        start=_SAMPLE_APPOINTMENT_START,
        end=_SAMPLE_APPOINTMENT_END,
        summary="Dental appointment",
        location=clinic_name,
    )


#: Shared "cast" of synthetic actors, per locale -- reused across
#: whichever templates need a patient/clinic/admin/professional name,
#: so every template for a given locale looks like it belongs to the
#: same fictional clinic rather than a random grab-bag per key.
_ACTORS: dict[str, dict[str, str]] = {
    "en": {
        "patient_name": "Olivia Bennett",
        "clinic_name": "Riverside Dental Clinic",
        "admin_name": "Marcus Reid",
        "professional_name": "Dr. Sarah Whitfield",
        "assignee_name": "Daniel Osei",
        "recipient_name": "Dr. Sarah Whitfield",
        "user_name": "Olivia Bennett",
        "email": "olivia.bennett@example.com",
    },
    "fr": {
        "patient_name": "Camille Dubois",
        "clinic_name": "Clinique Dentaire des Rives",
        "admin_name": "Julien Moreau",
        "professional_name": "Dr. Amandine Lefèvre",
        "assignee_name": "Thomas Girard",
        "recipient_name": "Dr. Amandine Lefèvre",
        "user_name": "Camille Dubois",
        "email": "camille.dubois@example.com",
    },
    "ar": {
        "patient_name": "فاطمة الزهراء",
        "clinic_name": "عيادة النهر لطب الأسنان",
        "admin_name": "خالد المصري",
        "professional_name": "د. ليلى حمدان",
        "assignee_name": "يوسف قاسم",
        "recipient_name": "د. ليلى حمدان",
        "user_name": "فاطمة الزهراء",
        "email": "fatima.zahra@example.com",
    },
}

#: Per-locale free text for fields that represent real staff/patient
#: prose in production (never a template-level label), so a preview of
#: these actually looks like genuine clinic content in that language.
_TEXT: dict[str, dict[str, str]] = {
    "en": {
        "cancellation_reason": "Patient requested reschedule",
        "custom_message": "Thank you for choosing us -- let us know if you have any questions.",
        "notes": "Price includes materials for the upper arch only.",
        "task_title": "Confirm lab delivery for crown #4",
        "task_details": "Lab called to say the shade may be off; please verify before the appointment.",
        "error_message": "Connection timed out after 3 retries.",
        "friendly_message": "The invoice number does not match any previously submitted record.",
        "suggested_cta": "Resubmit the invoice with the correct sequential number.",
        "reason": "routine_checkup",
    },
    "fr": {
        "cancellation_reason": "Le patient a demandé un report",
        "custom_message": "Merci de votre confiance -- n'hésitez pas à nous contacter pour toute question.",
        "notes": "Le prix inclut les matériaux pour l'arcade supérieure uniquement.",
        "task_title": "Confirmer la livraison du laboratoire pour la couronne #4",
        "task_details": "Le laboratoire a signalé une possible différence de teinte ; merci de vérifier avant le rendez-vous.",
        "error_message": "Délai de connexion dépassé après 3 tentatives.",
        "friendly_message": "Le numéro de facture ne correspond à aucun enregistrement déjà soumis.",
        "suggested_cta": "Soumettre à nouveau la facture avec le bon numéro séquentiel.",
        "reason": "routine_checkup",
    },
    "ar": {
        "cancellation_reason": "طلب المريض تأجيل الموعد",
        "custom_message": "شكرًا لاختياركم عيادتنا -- يسعدنا الإجابة عن أي استفسار.",
        "notes": "يشمل السعر المواد الخاصة بالفك العلوي فقط.",
        "task_title": "تأكيد استلام التاج رقم 4 من المختبر",
        "task_details": "أفاد المختبر باحتمال اختلاف في اللون، يرجى التحقق قبل الموعد.",
        "error_message": "انتهت مهلة الاتصال بعد 3 محاولات.",
        "friendly_message": "رقم الفاتورة لا يطابق أي سجل تم إرساله سابقًا.",
        "suggested_cta": "أعد إرسال الفاتورة برقم تسلسلي صحيح.",
        "reason": "routine_checkup",
    },
}

#: Per-locale labels for fields routed through the ``humanize_label``
#: filter -- any value renders safely (falls back to title-casing an
#: unknown key), but these are realistic, filter-recognized-or-not
#: values rather than placeholders.
_LABELS: dict[str, dict[str, str]] = {
    "en": {
        "method": "card",
        "status": "in_progress",
        "priority": "high",
        "work_type": "Zirconia crown",
    },
    "fr": {
        "method": "carte",
        "status": "in_progress",
        "priority": "high",
        "work_type": "Couronne en zircone",
    },
    "ar": {
        "method": "بطاقة",
        "status": "in_progress",
        "priority": "high",
        "work_type": "تاج زركونيا",
    },
}


def _builders(locale: str) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    actors = _ACTORS.get(locale, _ACTORS["en"])
    text = _TEXT.get(locale, _TEXT["en"])
    labels = _LABELS.get(locale, _LABELS["en"])
    return actors, text, labels


def get_sample_context(template_key: str, locale: str = "en") -> dict:
    """Synthetic, realistic render context for ``template_key`` in
    ``locale``. Raises ``KeyError`` for an unknown key -- callers should
    only ever pass one of the 22 real ``EMAIL_TEMPLATE_KEYS``.
    """
    a, t, lb = _builders(locale)
    builder = _SAMPLE_BUILDERS[template_key]
    return builder(a, t, lb)


# One small builder per template key, each returning exactly the
# variables that key's real Jinja template reads (confirmed by reading
# every file under backend/templates/email/en/ directly) -- optional
# fields are included too, so the smoke-render test also exercises the
# "if" branches, not only the minimal required set.
_SAMPLE_BUILDERS: dict[str, object] = {}


def _register(key: str):
    def decorator(fn):
        _SAMPLE_BUILDERS[key] = fn
        return fn

    return decorator


@_register("welcome")
def _welcome(a, t, lb):
    return {"patient_name": a["patient_name"], "clinic_name": a["clinic_name"]}


@_register("email_verification")
def _email_verification(a, t, lb):
    return {
        "user_name": a["user_name"],
        "email": a["email"],
        "verify_url": "https://app.dentisflow.example/verify-email?token=sample-token",
        "clinic_name": a["clinic_name"],
    }


@_register("password_reset")
def _password_reset(a, t, lb):
    return {
        "user_name": a["user_name"],
        "reset_url": "https://app.dentisflow.example/reset-password?token=sample-token",
        "clinic_name": a["clinic_name"],
    }


@_register("appointment_confirmation")
def _appointment_confirmation(a, t, lb):
    return {
        "patient_name": a["patient_name"],
        "clinic_name": a["clinic_name"],
        "appointment_date": "2026-12-22",
        "appointment_time": "10:30",
        "professional_name": a["professional_name"],
        **_sample_calendar_context(a["clinic_name"]),
    }


@_register("appointment_reminder")
def _appointment_reminder(a, t, lb):
    return {
        "patient_name": a["patient_name"],
        "clinic_name": a["clinic_name"],
        "appointment_date": "2026-12-22",
        "appointment_time": "10:30",
        "professional_name": a["professional_name"],
        "checkin_url": "https://app.dentisflow.example/checkin/sample",
        **_sample_calendar_context(a["clinic_name"]),
    }


@_register("appointment_cancelled")
def _appointment_cancelled(a, t, lb):
    return {
        "patient_name": a["patient_name"],
        "clinic_name": a["clinic_name"],
        "appointment_date": "2026-12-22",
        "appointment_time": "10:30",
        "professional_name": a["professional_name"],
        "cancellation_reason": t["cancellation_reason"],
    }


@_register("appointment_reschedule")
def _appointment_reschedule(a, t, lb):
    return {
        "patient_name": a["patient_name"],
        "clinic_name": a["clinic_name"],
        "appointment_date": "2026-12-29",
        "appointment_time": "11:00",
        "old_appointment_date": "2026-12-22",
        "old_appointment_time": "10:30",
        "professional_name": a["professional_name"],
        **_sample_calendar_context(a["clinic_name"]),
    }


@_register("recall_reminder")
def _recall_reminder(a, t, lb):
    return {
        "patient_name": a["patient_name"],
        "clinic_name": a["clinic_name"],
        "due_month": "January 2027",
        "reason": t["reason"],
        "clinic_phone": "+1 555 0100",
    }


@_register("invoice_sent")
def _invoice_sent(a, t, lb):
    return {
        "patient_name": a["patient_name"],
        "clinic_name": a["clinic_name"],
        "invoice_number": "INV-2026-0042",
        "invoice_date": "2026-12-15",
        "due_date": "2027-01-14",
        "items": [
            {"description": "Dental cleaning", "quantity": 1, "line_total": "80.00"},
            {"description": "Composite filling (tooth #14)", "quantity": 1, "line_total": "150.00"},
            {"description": "Fluoride treatment", "quantity": 2, "line_total": "40.00"},
        ],
        "subtotal": "270.00",
        "total_discount": "20.00",
        "total_tax": "12.50",
        "total": "262.50",
        "balance_due": "262.50",
        "custom_message": t["custom_message"],
    }


@_register("payment_recorded")
def _payment_recorded(a, t, lb):
    return {
        "patient_name": a["patient_name"],
        "clinic_name": a["clinic_name"],
        "amount": "150.00",
        "payment_date": "2026-12-15",
        "method": lb["method"],
    }


@_register("credit_note_issued")
def _credit_note_issued(a, t, lb):
    return {
        "patient_name": a["patient_name"],
        "clinic_name": a["clinic_name"],
        "credit_note_number": "CN-2026-0007",
        "original_invoice_number": "INV-2026-0042",
        "total": "40.00",
    }


@_register("budget_sent")
def _budget_sent(a, t, lb):
    return {
        "patient_name": a["patient_name"],
        "clinic_name": a["clinic_name"],
        "budget_number": "BUD-2026-0015",
        "treatments": [
            {"name": "Porcelain crown", "tooth": 14, "price": "450.00"},
            {"name": "Root canal therapy", "tooth": 14, "price": "320.00"},
        ],
        "subtotal": "770.00",
        "discount_amount": "50.00",
        "total": "720.00",
        "validity_days": 30,
        "notes": t["notes"],
        "custom_message": t["custom_message"],
    }


@_register("budget_accepted")
def _budget_accepted(a, t, lb):
    return {
        "patient_name": a["patient_name"],
        "clinic_name": a["clinic_name"],
        "budget_number": "BUD-2026-0015",
        "accepted_date": "2026-12-15",
        "total": "720.00",
    }


@_register("budget_reminder")
def _budget_reminder(a, t, lb):
    return {
        "patient_name": a["patient_name"],
        "clinic_name": a["clinic_name"],
        "budget_number": "BUD-2026-0015",
        "total": "720.00",
        "valid_until": "2027-01-14",
        "public_url": "https://app.dentisflow.example/budgets/public/sample",
    }


@_register("prescription_issued")
def _prescription_issued(a, t, lb):
    return {
        "patient_name": a["patient_name"],
        "clinic_name": a["clinic_name"],
        "prescriber_name": a["professional_name"],
        "medications": [
            {
                "medication_name": "Amoxicillin 500mg",
                "dosage": "1 capsule",
                "frequency": "every 8 hours",
                "duration": "7 days",
                "instructions": "Take with food.",
            },
            {
                "medication_name": "Ibuprofen 400mg",
                "dosage": "1 tablet",
                "frequency": "as needed for pain",
                "duration": None,
                "instructions": None,
            },
        ],
        "issued_date": "2026-12-15",
    }


@_register("treatment_completed")
def _treatment_completed(a, t, lb):
    return {
        "patient_name": a["patient_name"],
        "clinic_name": a["clinic_name"],
        "treatment_name": "Root canal therapy",
    }


@_register("lab_order_status_changed")
def _lab_order_status_changed(a, t, lb):
    return {
        "recipient_name": a["recipient_name"],
        "status": lb["status"],
        "work_type": lb["work_type"],
        "tooth_reference": "14",
    }


@_register("staff_task_created")
def _staff_task_created(a, t, lb):
    return {
        "assignee_name": a["assignee_name"],
        "task_title": t["task_title"],
        "task_details": t["task_details"],
        "priority": lb["priority"],
        "due_date": "2026-12-18",
    }


@_register("copilot_morning_digest")
def _copilot_morning_digest(a, t, lb):
    return {
        "clinic_name": a["clinic_name"],
        "today": "2026-12-15",
        "appointments": [
            {
                "start_time": "2026-12-15T09:00:00",
                "patient_name": a["patient_name"],
                "status": lb["status"],
            },
            {
                "start_time": "2026-12-15T11:30:00",
                "patient_name": None,
                "status": "confirmed",
            },
        ],
        "recalls": [
            {
                "reason": t["reason"],
                "patient_name": a["patient_name"],
                "phone": "+1 555 0100",
                "priority": lb["priority"],
            }
        ],
        "budgets": [
            {"number": "BUD-2026-0015", "patient_name": a["patient_name"], "total": "720.00"}
        ],
    }


@_register("email_delivery_failure_alert")
def _email_delivery_failure_alert(a, t, lb):
    return {
        "admin_name": a["admin_name"],
        "clinic_name": a["clinic_name"],
        "template_key": "invoice_sent",
        "error_message": t["error_message"],
    }


@_register("verifactu_cert_expiry")
def _verifactu_cert_expiry(a, t, lb):
    return {
        "admin_name": a["admin_name"],
        "clinic_name": a["clinic_name"],
        "is_expired": False,
        "days_left": 5,
        "subject_cn": "Riverside Dental Clinic SL",
        "valid_until": "2026-12-20",
    }


@_register("verifactu_record_rejected")
def _verifactu_record_rejected(a, t, lb):
    return {
        "admin_name": a["admin_name"],
        "clinic_name": a["clinic_name"],
        "invoice_number": "INV-2026-0042",
        "codigo_error": "ERR-2201",
        "friendly_message": t["friendly_message"],
        "field": "nif_destinatario",
        "suggested_cta": t["suggested_cta"],
    }
