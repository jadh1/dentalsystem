"""The email template catalog — Communications Repair Program, Stage 1.

Single source of truth for "which email templates exist" and "what do
they need to render", reusing the vocabulary that already exists rather
than hand-maintaining a parallel list:

- ``EMAIL_TEMPLATE_KEYS`` is ``core.email.sender_purpose.TEMPLATE_PURPOSE``'s
  own key set (22 keys) — the same list that already decides which
  purpose mailbox each template sends from.
- ``EMAIL_LOCALES`` is ``core.auth.schemas.RESET_EMAIL_LOCALES`` — already
  the project's one authoritative "these three languages have the full,
  current template set" policy (confirmed live against
  ``test_email_template_parity.py``, which ratchets exactly this:
  password_reset, appointment_reschedule, email_verification,
  email_delivery_failure_alert, and B34's four patient-facing types are
  *deliberately* en/fr/ar-only by product decision, not an incomplete
  translation backlog — the other 10 locale directories under
  ``templates/email/`` are correctly missing precisely those files, and
  that absence is itself covered by a passing test). Reusing that name
  here rather than re-declaring the same three-language tuple a second
  time under a different name.
- Subject lines and required variables are derived live from each
  template's own file content (``EmailService.render_default_subject`` /
  ``.required_variables``), never duplicated here either.
"""

from __future__ import annotations

from app.core.auth.schemas import RESET_EMAIL_LOCALES
from app.core.email.sender_purpose import TEMPLATE_PURPOSE

EMAIL_LOCALES: tuple[str, ...] = RESET_EMAIL_LOCALES

EMAIL_TEMPLATE_KEYS: tuple[str, ...] = tuple(TEMPLATE_PURPOSE.keys())
