"""Phone number normalization utilities for E.164 formatting and validation."""

from __future__ import annotations

import phonenumbers


def _parse(raw: str | None, default_country: str) -> phonenumbers.PhoneNumber | None:
    """Parse and validate a phone number.

    Returns a valid PhoneNumber object if parsing and validation succeed,
    otherwise None.

    Args:
        raw: The raw phone number string to parse.
        default_country: Default country code (e.g., "US", "LB") for local numbers.

    Returns:
        A validated PhoneNumber object, or None if parsing or validation fails.
    """
    if not raw:
        return None

    raw = raw.strip()
    if not raw:
        return None

    try:
        parsed = phonenumbers.parse(raw, default_country.upper())
        if phonenumbers.is_valid_number(parsed):
            return parsed
    except Exception:  # noqa: BLE001 — parsing must be lenient
        pass

    return None


def normalize_phone_number(raw: str | None, default_country: str) -> str | None:
    """Best-effort E.164 normalization.

    Attempts to parse and format the phone number to E.164 format. If parsing
    or validation fails, returns the stripped input unchanged. This lenient
    behavior ensures that call logs and patient records with unusual-but-
    intentional phone numbers aren't lost.

    Args:
        raw: The raw phone number string to normalize.
        default_country: Default country code (e.g., "US", "LB") for local numbers.

    Returns:
        An E.164-formatted phone number if valid, otherwise the stripped input,
        or None if the input is None or empty.
    """
    if not raw:
        return None

    raw = raw.strip()
    parsed = _parse(raw, default_country)

    if parsed is not None:
        return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)

    return raw


def normalize_phone_number_strict(raw: str | None, default_country: str) -> str | None:
    """Strict E.164 normalization with validity checking.

    Attempts to parse and validate the phone number. Returns the E.164-formatted
    string only if both parsing and validation succeed; returns None otherwise.
    This variant is used in import pipelines where the distinction between
    "successfully normalized" and "invalid — needs a row error" is critical.

    Args:
        raw: The raw phone number string to normalize.
        default_country: Default country code (e.g., "US", "LB") for local numbers.

    Returns:
        An E.164-formatted phone number if both valid and parseable, otherwise None.
    """
    if not raw:
        return None

    parsed = _parse(raw, default_country)

    if parsed is not None:
        return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)

    return None
