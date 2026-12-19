"""Integration-health contract (B24: unified cross-channel health view).

Mirrors ``app/core/erasure/types.py``'s shape deliberately: a core-owned
Pydantic type a module returns, collected by a core-level aggregator that
never imports the contributing modules directly. A module with nothing
to report (not installed, or genuinely has no external integration)
simply returns an empty list — never a fabricated row.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

#: GitHub #112 (DF-111): ``reason_code`` is a stable, machine identifier
#: of the FORM this status takes — e.g. ``"email.ok"``,
#: ``"telephony.not_configured"`` — namespaced ``<channel>.<reason>`` so
#: two modules never collide. The frontend resolves it to a translated
#: string via ``settings.integrationHealth.reasons.<reason_code with
#: dots as underscores>``, interpolating ``reason_params``. ``detail``
#: stays a plain-English, non-translated string computed from the exact
#: same inputs — the frontend's fallback for a code it doesn't
#: recognize (an older frontend build, a typo, a future code added
#: backend-only), and useful verbatim in backend logs.
ReasonParams = dict[str, str | int]

#: "ok" — configured and recent activity (or no activity expected yet) is
#: unremarkable; "degraded" — configured but something needs attention
#: (failures, no recent activity where some was expected); "not_configured"
#: — the integration has no credentials/settings at all yet; "error" —
#: configured but actively broken (e.g. send attempts failing outright).
IntegrationHealthState = Literal["ok", "degraded", "not_configured", "error"]


class IntegrationHealthStatus(BaseModel):
    """One channel's health entry for the unified view.

    ``counts`` is the channel's own vocabulary (e.g. email/WhatsApp/SMS
    report ``{"sent": n, "failed": n, "needs_manual_review": n}`` from
    ``communication_messages``; telephony reports call counts; calendar
    has no per-message counts at all and leaves this ``None``) — the
    frontend renders whatever keys are present rather than assuming a
    fixed shape across channels.
    """

    channel: str
    display_name: str
    state: IntegrationHealthState
    configured: bool
    # None when "verified" has no meaning for this channel (e.g. SMS has
    # no analogous concept today) rather than defaulting to False, which
    # would misreport "known-bad" for "not applicable".
    verified: bool | None = None
    detail: str
    # GitHub #112 (DF-111). Every contributor sets this — not Optional —
    # so the frontend can always attempt translation first and only fall
    # back to `detail` for a code it doesn't recognize.
    reason_code: str = "unknown"
    reason_params: ReasonParams | None = None
    last_activity_at: datetime | None = None
    counts: dict[str, int] | None = None
