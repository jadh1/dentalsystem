"""Structural no-credential guarantee (SUB-J task 7).

An organization must never be able to supply its own Resend
credential — enforced structurally (no such field exists on the model
or either Pydantic schema), not merely by a permission check. The one
credential-shaped field this schema is allowed to carry is the
already-reviewed SMTP password (``smtp_password``/
``smtp_password_encrypted``, Fernet-encrypted at rest via the same
keyring every other SMTP credential in this codebase uses) — this test
fails loudly if a new field name suggestive of an API key/token/secret
is ever added without being deliberately updated alongside it.
"""

from __future__ import annotations

_ALLOWED_CREDENTIAL_SHAPED_FIELDS = frozenset(
    {"smtp_password", "smtp_password_encrypted", "has_smtp_password"}
)
_FORBIDDEN_SUBSTRINGS = ("api_key", "apikey", "token", "secret", "credential")


def _flagged(field_name: str) -> bool:
    if field_name in _ALLOWED_CREDENTIAL_SHAPED_FIELDS:
        return False
    lowered = field_name.lower()
    return any(substring in lowered for substring in _FORBIDDEN_SUBSTRINGS)


def test_organization_email_settings_model_has_no_credential_field():
    from app.modules.notifications.models import OrganizationEmailSettings

    columns = OrganizationEmailSettings.__table__.columns.keys()
    flagged = [name for name in columns if _flagged(name)]
    assert flagged == [], (
        f"OrganizationEmailSettings must never carry a Resend (or any other "
        f"provider) API key/token field: found {flagged}"
    )


def test_organization_email_settings_update_schema_has_no_credential_field():
    from app.modules.notifications.schemas import OrganizationEmailSettingsUpdate

    fields = OrganizationEmailSettingsUpdate.model_fields.keys()
    flagged = [name for name in fields if _flagged(name)]
    assert flagged == [], (
        f"OrganizationEmailSettingsUpdate must never accept a Resend (or any "
        f"other provider) API key/token field: found {flagged}"
    )


def test_organization_email_settings_response_schema_has_no_credential_field():
    from app.modules.notifications.schemas import OrganizationEmailSettingsResponse

    fields = OrganizationEmailSettingsResponse.model_fields.keys()
    flagged = [name for name in fields if _flagged(name)]
    assert flagged == [], (
        f"OrganizationEmailSettingsResponse must never expose a Resend (or any "
        f"other provider) API key/token field: found {flagged}"
    )


def test_the_forbidden_list_actually_catches_something():
    """Non-vacuous: confirm the detector itself flags an obviously
    credential-shaped name, so a future refactor that quietly breaks
    ``_flagged`` doesn't leave every real test above passing for the
    wrong reason."""
    assert _flagged("resend_api_key") is True
    assert _flagged("domain_management_token") is True
    assert _flagged("smtp_password_encrypted") is False
