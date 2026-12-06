"""COPILOT_PROVIDER_DEFAULT must reach the container in every stack, and its
compose/template defaults must match the Settings default — the same defect
shape as COPILOT_MAX_TOKENS (#332) and the Coolify LLM-key gap
(test_copilot_compose_wiring.py): a setting that is documented but never
forwarded, or forwarded with a stale literal, silently does nothing for an
operator who only edits .env.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.config import Settings
from tests._compose import backend_block

REPO = Path(__file__).resolve().parents[2]

# Every stack that declares the backend service's environment explicitly.
COMPOSE_FILES = ("docker-compose.yml", "docker-compose.prod.yml", "docker-compose.coolify.yml")


@pytest.mark.parametrize("compose", COMPOSE_FILES)
def test_compose_forwards_the_default_provider(compose: str) -> None:
    """The compose default must equal the Settings default, not repeat it
    as a second literal, so the pair is actually checked."""
    block = backend_block(compose)
    match = re.search(
        r"^\s+COPILOT_PROVIDER_DEFAULT:\s*\$\{COPILOT_PROVIDER_DEFAULT:-([^}]*)\}", block, re.M
    )
    assert match, f"{compose} does not forward COPILOT_PROVIDER_DEFAULT to the backend"
    assert match.group(1).strip() == Settings.model_fields["COPILOT_PROVIDER_DEFAULT"].default, (
        "compose default must match the Settings default"
    )


@pytest.mark.parametrize("template", (".env.example", ".env.prod.example"))
def test_templates_document_the_setting_with_the_current_default(template: str) -> None:
    """An operator cannot set what the example never mentions, and a
    template that still prints the old broken value (openai, with no
    OPENAI_API_KEY anywhere) would walk a new operator straight back into
    the Stage 1 defect this fix closes."""
    body = (REPO / template).read_text(encoding="utf-8")
    default = Settings.model_fields["COPILOT_PROVIDER_DEFAULT"].default
    assert re.search(rf"^COPILOT_PROVIDER_DEFAULT={re.escape(default)}\s*$", body, re.M), (
        f"{template} must document COPILOT_PROVIDER_DEFAULT={default}"
    )
