"""Local Compose must forward optional Google Calendar OAuth settings."""

from __future__ import annotations

import re

from tests._compose import backend_block

GOOGLE_CALENDAR_SETTINGS = (
    "GOOGLE_CALENDAR_CLIENT_ID",
    "GOOGLE_CALENDAR_CLIENT_SECRET",
    "GOOGLE_CALENDAR_REDIRECT_URI",
)


def test_development_compose_forwards_google_calendar_oauth_settings() -> None:
    block = backend_block("docker-compose.yml")
    for key in GOOGLE_CALENDAR_SETTINGS:
        match = re.search(rf"^\s+{key}:\s*(\S+)", block, re.M)
        assert match, f"docker-compose.yml does not forward {key}"
        assert match.group(1) == f"${{{key}:-}}", f"{key} must remain optional"
