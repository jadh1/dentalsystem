"""whatsapp_kapso — WhatsApp delivery for notifications via Kapso.

Community, removable. Registers a ``KapsoAdapter`` into the notifications
channel registry from ``on_activate`` — i.e. on every boot the module is
installed, and never while it is not (issue #91). That is the only
cross-module dependency, declared in ``manifest.depends``;
``notifications`` does not depend on this module.

Issue #63. See ADR 0016 (channel adapters) + ADR 0017 (inbound/conversation).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import APIRouter

from app.core.plugins import BaseModule
from app.core.scheduling import ScheduledJob
from app.modules.notifications.channels import channel_registry

from .adapter import KapsoAdapter
from .models import (
    WhatsappContactIdentity,
    WhatsappKapsoInboundEvent,
    WhatsappKapsoPlatformNumber,
    WhatsappKapsoSettings,
    WhatsappKapsoTemplate,
    WhatsappSharedSenderInboundEvent,
    WhatsappSharedSenderParticipation,
    WhatsappSharedSenderTemplate,
)
from .router import router

if TYPE_CHECKING:
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession

    from app.core.integrations.types import IntegrationHealthStatus
    from app.core.plugins.base import ModuleContext

# Table names exercised by the round-trip uninstall test. Kept in sync
# with that test's own local copy (tests/modules/whatsapp_kapso/
# test_uninstall_roundtrip.py) by hand — not imported from here, since
# nothing currently does; both found stale (missing tables added by
# later migrations) during the platform administration foundation's
# Stage 5 verification, 2026-12-10.
KAPSO_TABLES = {
    "whatsapp_kapso_settings",
    "whatsapp_kapso_templates",
    "whatsapp_kapso_inbound_events",
    "whatsapp_contact_identities",
    "whatsapp_kapso_platform_events",
    "whatsapp_kapso_organization_quotas",
    "whatsapp_kapso_platform_numbers",
    "whatsapp_shared_sender_participations",
    "whatsapp_shared_sender_inbound_events",
    "whatsapp_shared_sender_templates",
}


class WhatsappKapsoModule(BaseModule):
    manifest = {
        "name": "whatsapp_kapso",
        "version": "0.1.0",
        "summary": "WhatsApp para notifications vía Kapso (Meta Cloud API).",
        "author": "Dentisflow Core Team",
        "license": "BSL-1.1",
        "category": "community",
        "depends": ["notifications", "patients"],
        "installable": True,
        "auto_install": False,
        "removable": True,
        "role_permissions": {"admin": ["*"]},
        "frontend": {"layer_path": "frontend", "navigation": []},
    }

    def get_models(self) -> list:
        return [
            WhatsappKapsoSettings,
            WhatsappKapsoTemplate,
            WhatsappKapsoInboundEvent,
            WhatsappContactIdentity,
            WhatsappKapsoPlatformNumber,
            WhatsappSharedSenderParticipation,
            WhatsappSharedSenderInboundEvent,
            WhatsappSharedSenderTemplate,
        ]

    def get_router(self) -> APIRouter:
        return router

    def get_permissions(self) -> list[str]:
        # Namespaced → whatsapp_kapso.settings.read / .write
        return ["settings.read", "settings.write"]

    def on_activate(self) -> None:
        # Idempotent in the registry. Not registered ⇒ the gateway falls
        # back to the next configured channel (email).
        channel_registry.register(KapsoAdapter())
        # Platform administration foundation, Stage 4: closes the seam
        # Phase 2's readiness.py left inert for the dedicated worktree.
        # Not registered ⇒ organization_quota reports not_applicable
        # everywhere (readiness.py's own loud warning), never a silent
        # false pass.
        from .readiness import organization_quota_provider_registry
        from .service import RealOrganizationQuotaProvider

        organization_quota_provider_registry.register(RealOrganizationQuotaProvider())

    def get_scheduled_jobs(self) -> list[ScheduledJob]:
        from .tasks import (
            auto_provision_whatsapp_kapso_templates,
            process_staged_whatsapp_events,
            process_staged_whatsapp_platform_events,
            process_staged_whatsapp_shared_sender_events,
            purge_whatsapp_kapso_inbound_events,
            reconcile_whatsapp_kapso_onboarding,
            sync_and_activate_whatsapp_kapso_templates,
        )

        return [
            ScheduledJob(
                id="whatsapp_kapso_process_staged_events",
                func=process_staged_whatsapp_events,
                trigger="interval",
                trigger_args={"seconds": 10},
                name="Process staged whatsapp_kapso inbound events (every 10s)",
            ),
            ScheduledJob(
                id="whatsapp_kapso_process_staged_platform_events",
                func=process_staged_whatsapp_platform_events,
                trigger="interval",
                trigger_args={"seconds": 10},
                name="Process staged whatsapp_kapso platform events (every 10s)",
            ),
            ScheduledJob(
                id="whatsapp_kapso_purge_inbound_events",
                func=purge_whatsapp_kapso_inbound_events,
                trigger="cron",
                trigger_args={"hour": 3, "minute": 0},
                name="Redact raw payloads on old, processed whatsapp_kapso inbound events (daily 03:00)",
            ),
            ScheduledJob(
                id="whatsapp_kapso_reconcile_onboarding",
                func=reconcile_whatsapp_kapso_onboarding,
                trigger="interval",
                trigger_args={"minutes": 15},
                name="Reconcile onboarding sessions whose setup link expired/failed without a webhook (every 15min)",
            ),
            ScheduledJob(
                id="whatsapp_kapso_auto_provision_templates",
                func=auto_provision_whatsapp_kapso_templates,
                trigger="interval",
                trigger_args={"minutes": 15},
                name="Auto-provision registry templates for newly-connected clinics (every 15min; no-op unless WHATSAPP_KAPSO_AUTO_PROVISION_TEMPLATES=true)",
            ),
            ScheduledJob(
                id="whatsapp_kapso_sync_and_activate_templates",
                func=sync_and_activate_whatsapp_kapso_templates,
                trigger="interval",
                trigger_args={"minutes": 30},
                name="Re-sync registry-managed templates from Meta and mirror approval status into NotificationTemplate (every 30min)",
            ),
            ScheduledJob(
                id="whatsapp_kapso_process_staged_shared_sender_events",
                func=process_staged_whatsapp_shared_sender_events,
                trigger="interval",
                trigger_args={"seconds": 10},
                name="Attribute or quarantine staged shared-sender inbound events (every 10s, GitHub #389)",
            ),
        ]

    async def uninstall(self, ctx: ModuleContext) -> None:
        channel_registry.unregister("whatsapp_kapso")
        from .readiness import organization_quota_provider_registry

        organization_quota_provider_registry.reset_to_default()

    async def get_integration_health(
        self, db: AsyncSession, clinic_id: UUID
    ) -> list[IntegrationHealthStatus]:
        from .integration_health import whatsapp_integration_health

        return [await whatsapp_integration_health(db, clinic_id)]
