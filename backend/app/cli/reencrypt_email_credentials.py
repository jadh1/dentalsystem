"""One-off re-encryption pass for the versioned credential keyring
(SUB-J task 3).

Run this BEFORE adding a key version to ``EMAIL_ENCRYPTION_RETIRED_
VERSIONS`` — retirement makes ``decrypt_password`` raise on any row
still encrypted under that version, so every such row must be
re-encrypted under the current version first. Reads every
``ClinicSmtpSettings``/``OrganizationEmailSettings`` row carrying a
non-current-version prefix, decrypts with its own (not-yet-retired) key,
and re-writes it with ``settings.EMAIL_ENCRYPTION_KEY_CURRENT_VERSION``.

Usage (inside the backend container):

    python -m app.cli.reencrypt_email_credentials
"""

from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.email.encryption import decrypt_password, encrypt_password
from app.modules.notifications.models import ClinicSmtpSettings, OrganizationEmailSettings

logger = logging.getLogger(__name__)


async def reencrypt_all_credentials(db: AsyncSession) -> int:
    """Re-encrypt every stored SMTP password under the current key
    version. Returns the number of rows actually rewritten.

    A row already on the current version is left untouched (its
    ciphertext is unchanged, so rewriting it would be a no-op write) —
    only rows on an older version are migrated. A row with no password
    set (``None``/empty) is skipped; there is nothing to re-encrypt.
    """
    from app.config import settings

    current_prefix = f"v{settings.EMAIL_ENCRYPTION_KEY_CURRENT_VERSION}:"
    migrated = 0

    clinic_rows = (
        (
            await db.execute(
                select(ClinicSmtpSettings).where(ClinicSmtpSettings.password_encrypted.is_not(None))
            )
        )
        .scalars()
        .all()
    )
    for row in clinic_rows:
        if not row.password_encrypted or row.password_encrypted.startswith(current_prefix):
            continue
        plaintext = decrypt_password(row.password_encrypted)
        if plaintext is None:
            logger.warning(
                "reencrypt_email_credentials: could not decrypt ClinicSmtpSettings row "
                f"{row.id} — skipped, left on its existing key version"
            )
            continue
        row.password_encrypted = encrypt_password(plaintext)
        migrated += 1

    org_rows = (
        (
            await db.execute(
                select(OrganizationEmailSettings).where(
                    OrganizationEmailSettings.smtp_password_encrypted.is_not(None)
                )
            )
        )
        .scalars()
        .all()
    )
    for row in org_rows:
        if not row.smtp_password_encrypted or row.smtp_password_encrypted.startswith(
            current_prefix
        ):
            continue
        plaintext = decrypt_password(row.smtp_password_encrypted)
        if plaintext is None:
            logger.warning(
                "reencrypt_email_credentials: could not decrypt OrganizationEmailSettings row "
                f"{row.organization_id} — skipped, left on its existing key version"
            )
            continue
        row.smtp_password_encrypted = encrypt_password(plaintext)
        migrated += 1

    await db.commit()
    return migrated


async def _main() -> int:
    from app.database import async_session_maker

    async with async_session_maker() as db:
        migrated = await reencrypt_all_credentials(db)
    logger.info(f"reencrypt_email_credentials: migrated {migrated} row(s)")
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(asyncio.run(_main()))
