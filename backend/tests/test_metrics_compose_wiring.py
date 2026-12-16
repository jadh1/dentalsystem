"""METRICS_ENABLED must reach the container in every compose stack.

Same gap class this repo has hit before with EMAIL_*/KAPSO_*/COPILOT_*: a
setting left out of a compose file's backend `environment:` block means an
operator's `.env` has zero effect on the running container — the app
always falls back to `config.py`'s own class default regardless of what
is actually set on the host (docs/technical/monitoring.md).
"""

from __future__ import annotations

import re

import pytest

from tests._compose import backend_block

ALL_COMPOSE = ("docker-compose.yml", "docker-compose.prod.yml", "docker-compose.coolify.yml")


@pytest.mark.parametrize("compose_name", ALL_COMPOSE)
def test_metrics_enabled_is_forwarded(compose_name: str) -> None:
    block = backend_block(compose_name)
    match = re.search(r"^\s+METRICS_ENABLED:\s*(\S+)", block, re.M)
    assert match, f"{compose_name} does not forward METRICS_ENABLED"
    # Defaults true (not the `${VAR:-}` empty-optional shape the API-key
    # settings use) — /metrics is mounted by default, same posture as /health.
    assert match.group(1) == "${METRICS_ENABLED:-true}", (
        f"{compose_name}: METRICS_ENABLED={match.group(1)!r}, expected the "
        "default-true optional form"
    )
