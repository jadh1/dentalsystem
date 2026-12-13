"""Centralized sender-address selection by email purpose.

Before this module, every templated email sent from the platform's own
address used the single flat ``EMAIL_FROM_ADDRESS`` regardless of what the
message actually was — a password reset and a marketing-adjacent welcome
email went out from the same mailbox. This maps each template to one of
seven purpose mailboxes (welcome/noreply/billing/appointments/security/
support/info@<domain>) instead.

This module only decides the *local part* (``welcome``, ``billing``, ...).
The domain itself is resolved by the caller from the deployment's own
``EMAIL_FROM_ADDRESS`` (see ``service.py``'s ``send()``), so moving to a
new sending domain never requires touching this file.

This is deliberately the ONLY place a template_key is mapped to a sender
purpose — adding a new template means adding one line here, not teaching
every call site what mailbox it should use.
"""

from __future__ import annotations

#: template_key -> purpose. Any template_key not listed here falls back to
#: DEFAULT_PURPOSE ("noreply") rather than raising — a new template added
#: without an entry here should still send, just from the generic address,
#: not fail silently or crash.
TEMPLATE_PURPOSE: dict[str, str] = {
    # Patient onboarding
    "welcome": "welcome",
    # Account security / identity
    "email_verification": "security",
    "password_reset": "security",
    # Appointments
    "appointment_confirmation": "appointments",
    "appointment_reminder": "appointments",
    "appointment_cancelled": "appointments",
    "appointment_reschedule": "appointments",
    "recall_reminder": "appointments",
    # Billing / financial
    "invoice_sent": "billing",
    "payment_recorded": "billing",
    "credit_note_issued": "billing",
    "budget_sent": "billing",
    "budget_accepted": "billing",
    "budget_reminder": "billing",
    # Patient-facing clinical information (not appointment logistics,
    # not billing)
    "prescription_issued": "info",
    "treatment_completed": "info",
    # Internal staff operations
    "lab_order_status_changed": "support",
    "staff_task_created": "support",
    # Fully automated, non-interactive
    "copilot_morning_digest": "noreply",
    # Admin/compliance alerts (account-security-adjacent: something the
    # clinic's own admin needs to act on, not a patient-facing message)
    "email_delivery_failure_alert": "security",
    "verifactu_cert_expiry": "security",
    "verifactu_record_rejected": "security",
}

#: The only local parts this module will ever return — kept as a closed
#: set so a typo in TEMPLATE_PURPOSE above fails loudly (KeyError) instead
#: of silently minting an address nobody provisioned.
PURPOSE_LOCAL_PARTS: frozenset[str] = frozenset(
    {"welcome", "noreply", "billing", "appointments", "security", "support", "info"}
)

DEFAULT_PURPOSE = "noreply"


def sender_address_for_template(template_key: str, domain: str) -> str:
    """Return the purpose-appropriate sender address for ``template_key``.

    ``domain`` is the deployment's own sending domain — pass the domain
    half of ``settings.EMAIL_FROM_ADDRESS`` (see ``service.py``), not a
    literal, so this never has to change when the sending domain does.
    """
    purpose = TEMPLATE_PURPOSE.get(template_key, DEFAULT_PURPOSE)
    if purpose not in PURPOSE_LOCAL_PARTS:
        raise KeyError(
            f"TEMPLATE_PURPOSE[{template_key!r}] = {purpose!r} is not one of "
            f"PURPOSE_LOCAL_PARTS {sorted(PURPOSE_LOCAL_PARTS)} — fix the mapping."
        )
    return f"{purpose}@{domain}"
