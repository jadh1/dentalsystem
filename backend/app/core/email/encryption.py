"""Password encryption utilities for SMTP settings.

Uses Fernet symmetric encryption. SUB-J task 3: an extensible, retirable
versioned keyring — ``settings.EMAIL_ENCRYPTION_KEYRING`` (plain env-var
configuration, not a hardcoded version pair), so adding a new key
version is an env var edit, never a code change, and retiring an old one
is an explicit, auditable cutover (``RetiredKeyError``) rather than a
passive side effect of adding a new key.

Version 1 is special: its key material is always derived from
``SECRET_KEY`` directly (the exact scheme this module used before this
task, and before any prefix existed at all) — this is what lets an
unprefixed legacy ciphertext, already in the database, keep decrypting
forever without needing a version-1 entry in the keyring. Version 2 and
above must have an explicit entry in ``EMAIL_ENCRYPTION_KEYRING``.
"""

import base64
import hashlib
import logging

from cryptography.fernet import Fernet, InvalidToken

logger = logging.getLogger(__name__)

_LEGACY_VERSION = 1


class RetiredKeyError(Exception):
    """Raised by ``decrypt_password`` when the ciphertext's key version
    is in ``settings.EMAIL_ENCRYPTION_RETIRED_VERSIONS``.

    A retired version must never silently decrypt — that would make
    "retirement" a no-op. An operator adds a version to this list only
    after running ``app.cli.reencrypt_email_credentials`` to migrate
    every row off it; this exception is what makes skipping that step
    loud instead of a silent correctness gap.
    """


def _derive_fernet_key(key_material: str) -> bytes:
    key_bytes = hashlib.sha256(key_material.encode()).digest()
    return base64.urlsafe_b64encode(key_bytes)


def _fernet_for_version(version: int) -> Fernet:
    """The Fernet instance for one keyring version.

    Version 1 always derives from ``SECRET_KEY`` (today's sole,
    pre-existing scheme) regardless of what's in the keyring dict — this
    is what keeps every already-encrypted row decryptable without
    requiring an operator to backfill a version-1 keyring entry.

    Not cached across calls: ``settings.EMAIL_ENCRYPTION_KEYRING`` can
    change at runtime (tests monkeypatch it; an operator edits the env
    var and restarts), and constructing a ``Fernet`` from already-derived
    key bytes is cheap enough that caching would only risk serving a
    stale key under a reused version number, not meaningfully save time.
    """
    from app.config import settings

    if version == _LEGACY_VERSION:
        key_material = settings.SECRET_KEY
    else:
        entry = settings.EMAIL_ENCRYPTION_KEYRING.get(version)
        if entry is None:
            raise ValueError(f"No EMAIL_ENCRYPTION_KEYRING entry for key version {version}")
        key_material = entry.get_secret_value()

    return Fernet(_derive_fernet_key(key_material))


def _get_fernet() -> Fernet:
    """Back-compat alias for the pre-SUB-J, SECRET_KEY-derived Fernet
    instance. ``app.modules.verifactu.services.encryption`` imports this
    directly for its own (unrelated, binary-blob) PFX-certificate
    encryption, documented there as deliberately tied to ``SECRET_KEY``
    regardless of this module's own keyring — never remove this without
    checking that module first.
    """
    return _fernet_for_version(_LEGACY_VERSION)


def encrypt_password(password: str) -> str:
    """Encrypt a password for storage.

    Prefixes the ciphertext with ``v{N}:`` where ``N`` is
    ``settings.EMAIL_ENCRYPTION_KEY_CURRENT_VERSION`` — every new write
    carries its key version explicitly, so a future key rotation can
    identify and re-encrypt old rows without guessing which key
    encrypted them.

    Args:
        password: The plaintext password to encrypt.

    Returns:
        The encrypted password as a ``v{N}:<base64>`` string.
    """
    if not password:
        return ""

    from app.config import settings

    version = settings.EMAIL_ENCRYPTION_KEY_CURRENT_VERSION
    fernet = _fernet_for_version(version)
    encrypted = fernet.encrypt(password.encode())
    return f"v{version}:{encrypted.decode()}"


def decrypt_password(encrypted_password: str) -> str | None:
    """Decrypt a stored password.

    Reads the ``v{N}:`` prefix to select the key version. A ciphertext
    with no prefix is today's pre-existing, unversioned scheme and is
    treated as version 1 for backward compatibility.

    Args:
        encrypted_password: The encrypted password string.

    Returns:
        The decrypted plaintext password, or None if decryption fails.

    Raises:
        RetiredKeyError: The ciphertext's key version is retired.
    """
    if not encrypted_password:
        return None

    from app.config import settings

    if encrypted_password.startswith("v") and ":" in encrypted_password:
        version_str, _, ciphertext = encrypted_password.partition(":")
        try:
            version = int(version_str[1:])
        except ValueError:
            version = _LEGACY_VERSION
            ciphertext = encrypted_password
    else:
        version = _LEGACY_VERSION
        ciphertext = encrypted_password

    if version in settings.EMAIL_ENCRYPTION_RETIRED_VERSIONS:
        raise RetiredKeyError(
            f"Key version {version} is retired; run "
            "app.cli.reencrypt_email_credentials before this row can be decrypted."
        )

    try:
        fernet = _fernet_for_version(version)
        decrypted = fernet.decrypt(ciphertext.encode())
        return decrypted.decode()
    except InvalidToken:
        logger.error("Failed to decrypt password: invalid token")
        return None
    except Exception as e:
        logger.error(f"Failed to decrypt password: {e}")
        return None
