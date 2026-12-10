"""Shared helpers for provider webhook/suppression handling (SUB-A).

Kept in one small module so the email-address normalization rule has
exactly one definition, used by both the model layer's write path and
every later lookup (the suppression check at send-time, the webhook
handler's upsert) — never re-derived.
"""


def normalize_email_address(value: str) -> str:
    """The one normalization rule for suppression-list email addresses.

    Lower-cased and stripped so "Bounced@Example.COM" and
    "bounced@example.com" are recognized as the same suppression entry.
    """
    return value.strip().lower()
