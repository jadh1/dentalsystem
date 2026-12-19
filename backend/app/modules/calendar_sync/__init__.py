"""calendar_sync — one-way Dentisflow → Google Calendar / Outlook sync.

Community, installable/removable. Dentisflow's own agenda (`backend/app/
modules/agenda/`) stays the sole source of truth for appointments; this
module only *projects* appointment lifecycle events onto each connected
staff member's personal external calendar. See
``docs/adr/0045-calendar-sync-one-way.md`` for why two-way sync is
explicitly out of scope for v1.

Scaffold status (be explicit about this in any docs/PR touching the
module): backend architecture, data model, adapters, OAuth routes, and
outbox dispatch are fully implemented and unit/integration tested against
mocked HTTP. The module is **not** live-connectable without real
``GOOGLE_CALENDAR_*``/``MICROSOFT_CALENDAR_*`` OAuth client credentials,
which only an operator with access to the Google Cloud Console / Microsoft
Entra admin center can provision — see the module's CLAUDE.md
"External setup" section.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.core.plugins import BaseModule
from app.core.scheduling import ScheduledJob

from .events import CalendarSyncHandlers
from .models import CalendarConnection, CalendarEventMapping
from .router import router

# Table names exercised by the round-trip uninstall test.
CALENDAR_SYNC_TABLES = {"calendar_connections", "calendar_event_mappings"}


class CalendarSyncModule(BaseModule):
    manifest = {
        "name": "calendar_sync",
        "version": "0.1.0",
        "summary": "One-way sync of Dentisflow appointments to a staff member's Google Calendar or Outlook.",
        "author": "Dentisflow Core Team",
        "license": "BSL-1.1",
        "category": "community",
        "depends": ["agenda"],
        "installable": True,
        "auto_install": True,
        "removable": True,
        # Personal integration: every staff role can connect/manage their
        # OWN calendar (the router always scopes to `ctx.user_id`, never
        # an arbitrary target), not just admin.
        "role_permissions": {
            "admin": ["*"],
            "dentist": ["settings.read", "settings.write"],
            "hygienist": ["settings.read", "settings.write"],
            "assistant": ["settings.read", "settings.write"],
            "receptionist": ["settings.read", "settings.write"],
        },
        "frontend": {"layer_path": "frontend", "navigation": []},
    }

    def get_models(self) -> list:
        return [CalendarConnection, CalendarEventMapping]

    def get_router(self) -> APIRouter:
        return router

    def get_permissions(self) -> list[str]:
        # Namespaced -> calendar_sync.settings.read / .write
        return ["settings.read", "settings.write"]

    def get_event_handlers(self) -> dict:
        return {
            "appointment.scheduled": CalendarSyncHandlers.on_appointment_scheduled,
            "appointment.updated": CalendarSyncHandlers.on_appointment_updated,
            "appointment.cancelled": CalendarSyncHandlers.on_appointment_cancelled,
            # GitHub #71 (DF-70): a combined reschedule + status change
            # (e.g. confirmation) only ever publishes the generic
            # status_changed event, never appointment.updated — see
            # events.py's own docstring on this handler.
            "appointment.status_changed": CalendarSyncHandlers.on_appointment_status_changed,
        }

    def get_scheduled_jobs(self) -> list[ScheduledJob]:
        from .tasks import dispatch_calendar_sync_outbox

        return [
            ScheduledJob(
                id="calendar_sync_dispatch_outbox",
                func=dispatch_calendar_sync_outbox,
                trigger="interval",
                trigger_args={"seconds": 30},
                name="Dispatch pending calendar_sync outbox rows (every 30s)",
            ),
        ]

    async def get_integration_health(self, db, clinic_id):
        from .integration_health import calendar_integration_health

        return [await calendar_integration_health(db, clinic_id)]
