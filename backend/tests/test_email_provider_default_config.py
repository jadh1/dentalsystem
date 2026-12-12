"""EMAIL_PROVIDER's default must be consistent within each tier, and the
two tiers must deliberately disagree (EA-4, 2026-12-12).

Same defect shape as COPILOT_PROVIDER_DEFAULT
(test_copilot_provider_default_config.py): a documented default that
drifts from the compose file's actual fallback silently misleads an
operator who only reads the example file. Here that's compounded by a
second, correctness-critical requirement this test also guards: dev
must *never* default to "resend" (a real key talking to a real inbox
from a throwaway dev/test database), and production must *never* default
back to "console" (silent non-delivery, #614) — this is the exact
mismatch EA-4 found and fixed, so a regression here is not cosmetic.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.config import Settings
from tests._compose import backend_block

REPO = Path(__file__).resolve().parents[2]

PRODUCTION_COMPOSE = ("docker-compose.prod.yml", "docker-compose.coolify.yml")
DEV_COMPOSE = ("docker-compose.yml",)


def _compose_default(compose: str) -> str:
    block = backend_block(compose)
    match = re.search(r"^\s+EMAIL_PROVIDER:\s*\$\{EMAIL_PROVIDER:-([^}]*)\}", block, re.M)
    assert match, f"{compose} does not forward EMAIL_PROVIDER to the backend"
    return match.group(1).strip()


def _example_default(template: str) -> str:
    body = (REPO / template).read_text(encoding="utf-8")
    match = re.search(r"^EMAIL_PROVIDER=(\S+)", body, re.M)
    assert match, f"{template} does not document EMAIL_PROVIDER"
    return match.group(1).strip()


def test_settings_class_default_stays_console() -> None:
    """The bare code-level default (no env var, no compose file at all —
    e.g. a one-off script importing Settings directly) must stay the
    always-safe "writes nothing anywhere" value. Production boots on a
    bare console default (loud, non-fatal, #614); it must never
    accidentally become a real send."""
    assert Settings.model_fields["EMAIL_PROVIDER"].default == "console"


@pytest.mark.parametrize("compose", PRODUCTION_COMPOSE)
def test_production_compose_defaults_to_resend(compose: str) -> None:
    assert _compose_default(compose) == "resend", (
        f"{compose}: EMAIL_PROVIDER default must be 'resend' (EA-4) — "
        "a self-hoster who never sets EMAIL_PROVIDER in their own .env "
        "must still get real delivery, not silent console non-delivery."
    )


@pytest.mark.parametrize("compose", DEV_COMPOSE)
def test_dev_compose_defaults_to_console(compose: str) -> None:
    assert _compose_default(compose) == "console", (
        f"{compose}: the dev stack must never default to resend — a real "
        "API key must never be able to reach a real inbox from dev/test "
        "data just because an operator forgot to set EMAIL_PROVIDER."
    )


def test_prod_example_documents_resend() -> None:
    assert _example_default(".env.prod.example") == "resend", (
        ".env.prod.example must document EMAIL_PROVIDER=resend — the "
        "production default an operator copying this file actually gets."
    )


def test_dev_example_documents_console() -> None:
    assert _example_default(".env.example") == "console", (
        ".env.example must keep documenting EMAIL_PROVIDER=console — the "
        "safe dev default, distinct from the production one on purpose."
    )
