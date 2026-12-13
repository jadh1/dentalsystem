"""Centralized sender-purpose routing (email program, 2026-12-13).

Every template_key that actually ships under backend/templates/email/en/
must have an explicit purpose entry — a template silently falling back to
"noreply" is a sign this mapping went stale, not a template that
legitimately doesn't need one.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.email.sender_purpose import (
    DEFAULT_PURPOSE,
    PURPOSE_LOCAL_PARTS,
    TEMPLATE_PURPOSE,
    sender_address_for_template,
)

TEMPLATES_EN_DIR = Path(__file__).resolve().parents[1] / "templates" / "email" / "en"


def _shipped_template_keys() -> set[str]:
    return {p.stem for p in TEMPLATES_EN_DIR.glob("*.html")}


def test_every_shipped_template_has_an_explicit_purpose() -> None:
    missing = _shipped_template_keys() - TEMPLATE_PURPOSE.keys()
    assert not missing, f"templates with no purpose mapping (falls back to noreply): {missing}"


def test_every_mapped_purpose_is_a_real_local_part() -> None:
    assert set(TEMPLATE_PURPOSE.values()) <= PURPOSE_LOCAL_PARTS


@pytest.mark.parametrize(
    ("template_key", "expected_local_part"),
    [
        ("welcome", "welcome"),
        ("password_reset", "security"),
        ("email_verification", "security"),
        ("appointment_confirmation", "appointments"),
        ("recall_reminder", "appointments"),
        ("invoice_sent", "billing"),
        ("budget_accepted", "billing"),
        ("prescription_issued", "info"),
        ("treatment_completed", "info"),
        ("staff_task_created", "support"),
        ("lab_order_status_changed", "support"),
        ("copilot_morning_digest", "noreply"),
        ("verifactu_cert_expiry", "security"),
    ],
)
def test_sender_address_for_template(template_key: str, expected_local_part: str) -> None:
    assert sender_address_for_template(template_key, "dentisflow.com") == (
        f"{expected_local_part}@dentisflow.com"
    )


def test_unknown_template_falls_back_to_default_purpose() -> None:
    assert sender_address_for_template("some_future_template", "dentisflow.com") == (
        f"{DEFAULT_PURPOSE}@dentisflow.com"
    )


def test_domain_is_not_hardcoded_anywhere_in_this_module() -> None:
    """The whole point of this module is that moving sending domains
    again (as already happened once, mail.dentisflow.com -> dentisflow.com)
    never requires touching it — assert the mapping is domain-agnostic by
    construction rather than by one example."""
    for template_key in TEMPLATE_PURPOSE:
        a = sender_address_for_template(template_key, "example-one.test")
        b = sender_address_for_template(template_key, "example-two.test")
        assert a.split("@")[0] == b.split("@")[0]
        assert a.endswith("@example-one.test")
        assert b.endswith("@example-two.test")
