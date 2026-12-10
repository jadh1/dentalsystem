"""Extensible, retirable versioned credential keyring (SUB-J task 3).

Replaces a hardcoded two-version scheme with ``settings.
EMAIL_ENCRYPTION_KEYRING`` (a plain env-var-configured dict) so adding a
new key version is an env var edit, never a code change, and retiring an
old one is an explicit, auditable cutover rather than a passive side
effect of adding a new key.
"""

from __future__ import annotations

import pytest
from pydantic import SecretStr

from app.config import settings
from app.core.email.encryption import (
    RetiredKeyError,
    decrypt_password,
    encrypt_password,
)


def test_legacy_unprefixed_ciphertext_still_decrypts(monkeypatch):
    # Today's sole scheme, before this task: no prefix at all, key
    # material derived straight from SECRET_KEY. A row encrypted before
    # this ships must keep decrypting unchanged.
    monkeypatch.setattr(settings, "EMAIL_ENCRYPTION_KEYRING", {})
    monkeypatch.setattr(settings, "EMAIL_ENCRYPTION_KEY_CURRENT_VERSION", 1)
    monkeypatch.setattr(settings, "EMAIL_ENCRYPTION_RETIRED_VERSIONS", [])

    from app.core.email.encryption import _fernet_for_version

    legacy_fernet = _fernet_for_version(1)
    legacy_ciphertext = legacy_fernet.encrypt(b"hunter2").decode()

    assert decrypt_password(legacy_ciphertext) == "hunter2"


def test_new_ciphertext_uses_current_version_from_keyring(monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_ENCRYPTION_KEYRING", {})
    monkeypatch.setattr(settings, "EMAIL_ENCRYPTION_KEY_CURRENT_VERSION", 1)
    monkeypatch.setattr(settings, "EMAIL_ENCRYPTION_RETIRED_VERSIONS", [])

    encrypted = encrypt_password("hunter2")

    assert encrypted.startswith(f"v{settings.EMAIL_ENCRYPTION_KEY_CURRENT_VERSION}:")
    assert decrypt_password(encrypted) == "hunter2"


def test_adding_a_third_keyring_version_requires_no_code_change(monkeypatch):
    monkeypatch.setattr(
        settings,
        "EMAIL_ENCRYPTION_KEYRING",
        {3: SecretStr("a-brand-new-version-3-key-material")},
    )
    monkeypatch.setattr(settings, "EMAIL_ENCRYPTION_KEY_CURRENT_VERSION", 3)
    monkeypatch.setattr(settings, "EMAIL_ENCRYPTION_RETIRED_VERSIONS", [])

    encrypted = encrypt_password("hunter2")

    assert encrypted.startswith("v3:")
    assert decrypt_password(encrypted) == "hunter2"


def test_retired_version_raises_on_decrypt_instead_of_succeeding(monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_ENCRYPTION_KEYRING", {})
    monkeypatch.setattr(settings, "EMAIL_ENCRYPTION_KEY_CURRENT_VERSION", 1)
    monkeypatch.setattr(settings, "EMAIL_ENCRYPTION_RETIRED_VERSIONS", [])

    v1_ciphertext = encrypt_password("hunter2")
    assert v1_ciphertext.startswith("v1:")

    monkeypatch.setattr(settings, "EMAIL_ENCRYPTION_RETIRED_VERSIONS", [1])

    with pytest.raises(RetiredKeyError):
        decrypt_password(v1_ciphertext)


@pytest.mark.asyncio
async def test_reencryption_script_migrates_before_retirement_is_safe(db_session, monkeypatch):
    from uuid import uuid4

    from app.core.auth.models import Clinic, Organization
    from app.modules.notifications.models import ClinicSmtpSettings

    monkeypatch.setattr(settings, "EMAIL_ENCRYPTION_KEYRING", {})
    monkeypatch.setattr(settings, "EMAIL_ENCRYPTION_KEY_CURRENT_VERSION", 1)
    monkeypatch.setattr(settings, "EMAIL_ENCRYPTION_RETIRED_VERSIONS", [])

    org = Organization(id=uuid4(), name="Reencryption Test Org")
    db_session.add(org)
    await db_session.flush()
    clinic = Clinic(
        id=uuid4(),
        name="Reencryption Test Clinic",
        tax_id="REENC-1",
        organization_id=org.id,
        address={"street": "Test St", "city": "Madrid"},
        settings={},
    )
    db_session.add(clinic)
    await db_session.flush()

    v1_ciphertext = encrypt_password("supersecret")
    row = ClinicSmtpSettings(
        clinic_id=clinic.id,
        provider="smtp",
        host="smtp.example.com",
        password_encrypted=v1_ciphertext,
    )
    db_session.add(row)
    await db_session.commit()

    monkeypatch.setattr(
        settings,
        "EMAIL_ENCRYPTION_KEYRING",
        {2: SecretStr("a-brand-new-version-2-key-material")},
    )
    monkeypatch.setattr(settings, "EMAIL_ENCRYPTION_KEY_CURRENT_VERSION", 2)

    from app.cli.reencrypt_email_credentials import reencrypt_all_credentials

    migrated = await reencrypt_all_credentials(db_session)
    assert migrated >= 1

    await db_session.refresh(row)
    assert row.password_encrypted.startswith("v2:")
    assert decrypt_password(row.password_encrypted) == "supersecret"
