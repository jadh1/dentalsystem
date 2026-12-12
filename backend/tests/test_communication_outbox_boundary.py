"""SA-8: nothing may send a patient communication by calling a channel
adapter directly — every send must go through the durable outbox
(``NotificationGateway.enqueue`` → persisted ``communication_messages``
row → ``dispatch_outbox``'s scheduled sweep), never a same-request
direct dispatch. That path is what applies the consent gate
(``should_send_notification``), the per-clinic/per-patient channel
settings, and the audit trail — a direct ``adapter.send(...)`` call
skips all three silently, not loudly.

Structural, not a runtime check: ``ChannelAdapter.send(self, db, msg)``
is only ever meant to be invoked from ``gateway.py``'s own
``dispatch_outbox`` (the one sanctioned chokepoint) — or from inside an
adapter's own implementation calling its underlying provider backend
(e.g. ``sms_gateway/adapter.py`` calling ``backend.send(db, ...)`` on
its own SMS provider shim, a different, non-``ChannelAdapter`` call one
level down). Any OTHER file calling something that looks like
``<name>.send(db, ...)`` is a bypass of the outbox and a real defect,
not a style nit.
"""

from __future__ import annotations

import re
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1] / "app"
GATEWAY_FILE = APP_ROOT / "modules" / "notifications" / "gateway.py"

_SEND_CALL = re.compile(r"\.send\(\s*db\b")
_SEND_DEF = re.compile(r"async def send\(self,\s*db\b")


def test_only_the_outbox_gateway_and_adapters_themselves_call_send() -> None:
    offenders = []
    for path in sorted(APP_ROOT.rglob("*.py")):
        if "__pycache__" in path.parts or path == GATEWAY_FILE:
            continue
        text = path.read_text()
        if not _SEND_CALL.search(text):
            continue
        # A file that itself *implements* ChannelAdapter.send(...) is
        # allowed to call further into its own provider backend from
        # inside that implementation — that's one adapter's internals,
        # not a bypass of the outbox from outside it.
        if _SEND_DEF.search(text):
            continue
        offenders.append(str(path.relative_to(APP_ROOT.parent)))
    assert offenders == [], (
        "These files call a channel-adapter-shaped .send(db, ...) outside the outbox "
        "gateway (app/modules/notifications/gateway.py) and outside an adapter's own "
        "implementation — this bypasses the consent gate, channel settings and audit "
        f"trail that only NotificationGateway.enqueue applies: {offenders}\n"
        "Route the send through NotificationGateway.enqueue(...) instead."
    )


def test_the_sanctioned_chokepoint_still_exists() -> None:
    """If gateway.py ever stops calling adapter.send(...) itself, the
    guard above would pass vacuously (nothing left to check) — this
    fails loudly instead, mirroring test_migration_depends_on.py's own
    "legacy allowlist is not stale" pattern."""
    assert _SEND_CALL.search(GATEWAY_FILE.read_text()) is not None
