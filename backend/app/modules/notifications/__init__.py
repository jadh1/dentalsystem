"""Notifications module - email notifications and preferences management."""

from uuid import UUID

from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession

# Runtime (not TYPE_CHECKING) import: this module has no
# `from __future__ import annotations`, so the override's annotation is
# evaluated at def time. Cycle-free: core.erasure.types/core.integrations.types
# import no modules.
from app.core.erasure.types import ErasureContributor
from app.core.events.types import EventType
from app.core.integrations.types import IntegrationHealthStatus
from app.core.plugins import BaseModule
from app.core.scheduling import ScheduledJob

from . import channels  # noqa: F401 — registers the built-in EmailAdapter at import
from .models import (
    ClinicChannelSettings,
    ClinicNotificationSettings,
    ClinicSmtpSettings,
    CommunicationMessage,
    NotificationPreference,
    NotificationTemplate,
    PushSubscribeToken,
    PushSubscription,
)
from .router import router


class NotificationsModule(BaseModule):
    """Notifications module providing email notifications management.

    Features:
    - Customizable email templates per clinic
    - Patient notification preferences
    - Clinic-level settings for auto/manual sending
    - Email logs and auditing
    - Event-driven notifications
    """

    manifest = {
        "name": "notifications",
        "version": "0.1.0",
        "summary": "Email templates, preferences, SMTP, event-driven sending.",
        "author": "Dentisflow Core Team",
        "license": "BSL-1.1",
        "category": "official",
        "depends": [
            "patients",
            "agenda",
            "budget",
            "billing",
            "catalog",
            # B34: on_prescription_issued / on_staff_task_created /
            # on_lab_order_status_changed import these modules' models
            # directly to build the full notification context from the
            # thin event payload (prescription items, task title, lab
            # order detail) — not reachable through the event bus alone.
            "prescriptions",
            "staff_tasks",
            "lab_orders",
            # GAP-01 (financial architecture program F5): on_payment_recorded
            # loads the real Payment row to generate and attach a receipt
            # PDF (payments.receipt.PaymentReceiptService) — same shape as
            # the three deps just above, not reachable through the thin
            # event payload alone.
            "payments",
        ],
        "installable": True,
        "auto_install": True,
        "removable": False,
        "role_permissions": {
            "admin": ["*"],
            # settings.read: every send surface (appointment modal, quote /
            # invoice send) reads GET /settings to know which channel
            # buttons to render (#287) — write stays admin-only.
            "dentist": [
                "preferences.read",
                "preferences.write",
                "send",
                "settings.read",
                "push.read",
                "push.write",
            ],
            "hygienist": [],
            "assistant": [
                "preferences.read",
                "preferences.write",
                "send",
                "settings.read",
                "push.read",
                "push.write",
            ],
            "receptionist": [
                "preferences.read",
                "preferences.write",
                "send",
                "settings.read",
                "push.read",
                "push.write",
            ],
        },
        "frontend": {
            "layer_path": "frontend",
        },
    }

    def on_activate(self) -> None:
        # Register the built-in email channel adapter — re-attached per
        # boot while installed (ADR 0020, issue #325; used to run at
        # import time in channels/registry.py). Idempotent; the loader
        # activates this module before any vendor channel that depends
        # on it.
        from .channels import channel_registry
        from .channels.email_adapter import EmailAdapter

        channel_registry.register(EmailAdapter())
        try:
            # WebPush needs the locked pywebpush dep (uv.lock; CI
            # installs .[dev]). Host tooling (manifest/loader gates)
            # activates modules without it — skip push registration
            # there. Production behaviour is unchanged: the dep is
            # always present, and push_adapter itself has no fallback
            # branch, so a genuinely missing dep fails loudly at this
            # import, never as a silent degraded send.
            from .channels.push_adapter import PushAdapter
        except ImportError:
            return
        channel_registry.register(PushAdapter())

        # SUB-K task 5: domain.* webhook events route through SUB-A's
        # one shared webhook endpoint via its injectable handler —
        # registered here, at module activation, same idempotent
        # re-attach-per-boot shape as the channel adapters above.
        from .domain_refresh import handle_domain_webhook_event
        from .public_router import register_domain_event_handler

        register_domain_event_handler(handle_domain_webhook_event)

    def get_models(self) -> list:
        return [
            NotificationTemplate,
            NotificationPreference,
            ClinicNotificationSettings,
            ClinicChannelSettings,
            ClinicSmtpSettings,
            CommunicationMessage,
            PushSubscribeToken,
            PushSubscription,
        ]

    def get_router(self) -> APIRouter:
        from fastapi import APIRouter

        from .public_router import public_router, resend_webhook_router
        from .router_organizations import router as organizations_router

        # Compose authenticated + public sub-routers under one mount.
        # Public endpoints sit under ``/public/push/...`` and carry no
        # clinic-context dependency — the token is the auth (budget
        # public_router precedent). ``resend_webhook_router`` is a
        # sibling public router (SUB-A task 3) at a plain ``/public``
        # prefix — signature-verified, not token-bound.
        # ``organizations_router`` (SUB-J task 5) lands at
        # ``/organizations/email-settings`` under this module's own
        # ``/api/v1/notifications`` prefix — a bare
        # ``/api/v1/organizations/...`` path is not reachable from
        # inside a module (the loader always prefixes the whole module
        # router with ``/api/v1/<module name>``).
        combined = APIRouter()
        combined.include_router(router)
        combined.include_router(public_router)
        combined.include_router(resend_webhook_router)
        combined.include_router(organizations_router)
        return combined

    def get_tools(self) -> list:
        from . import tools

        return tools.get_tools()

    def get_scheduled_jobs(self) -> list[ScheduledJob]:
        from .tasks import (
            dispatch_outbox,
            process_appointment_reminders,
            purge_expired_webhook_events_tick,
            reconcile_pending_webhook_events_tick,
            reconcile_stuck_domain_operations_tick,
            recover_stuck_sending,
            refresh_domains_tick,
        )

        return [
            ScheduledJob(
                id="appointment_reminders",
                func=process_appointment_reminders,
                trigger="interval",
                trigger_args={"minutes": 5},
                name="Process appointment reminders (every 5 minutes)",
            ),
            ScheduledJob(
                id="notifications_dispatch_outbox",
                func=dispatch_outbox,
                trigger="interval",
                trigger_args={"seconds": 45},
                name="Dispatch the notifications outbox (every 45s)",
            ),
            ScheduledJob(
                id="notifications_recover_stuck_sending",
                func=recover_stuck_sending,
                trigger="interval",
                trigger_args={"minutes": 5},
                name="Recover messages stuck in 'sending' (bug A2, every 5 minutes)",
            ),
            ScheduledJob(
                id="notifications_reconcile_pending_webhook_events",
                func=reconcile_pending_webhook_events_tick,
                trigger="interval",
                trigger_args={"minutes": 5},
                name="Reconcile pending email webhook events (SUB-A task 5, every 5 minutes)",
            ),
            ScheduledJob(
                id="notifications_purge_expired_webhook_events",
                func=purge_expired_webhook_events_tick,
                trigger="cron",
                trigger_args={"hour": 3, "minute": 0},
                name="Purge expired email webhook events (SUB-A task 9, daily 03:00)",
            ),
            ScheduledJob(
                id="notifications_reconcile_stuck_domain_operations",
                func=reconcile_stuck_domain_operations_tick,
                trigger="interval",
                trigger_args={"minutes": 30},
                name="Reconcile stuck domain create/delete operations (SUB-K task 3, every 30 minutes)",
            ),
            ScheduledJob(
                id="notifications_refresh_domains",
                func=refresh_domains_tick,
                trigger="interval",
                trigger_args={"minutes": 15},
                name="Refresh domain verification status, two-pass (SUB-K task 5, every 15 minutes)",
            ),
        ]

    def get_permissions(self) -> list[str]:
        return [
            "templates.read",  # View email templates
            "templates.write",  # Edit email templates
            "preferences.read",  # View notification preferences
            "preferences.write",  # Edit notification preferences
            "logs.read",  # View email logs
            "logs.resolve",  # Resolve a needs_manual_review message (bug A2 closure; admin-only via role_permissions)
            "unassigned.read",  # View the unassigned-inbox list (GitHub #119, DF-116; admin-only via role_permissions)
            "unassigned.resolve",  # Assign/dismiss an unassigned inbound message (GitHub #119, DF-116; admin-only via role_permissions)
            "send",  # Send emails manually
            "push.read",  # View push subscriptions
            "push.write",  # Register/remove push subscriptions
            "settings.read",  # View clinic notification settings
            "settings.write",  # Edit clinic notification settings
        ]

    def get_event_handlers(self) -> dict:
        from .handlers import NotificationHandlers

        return {
            EventType.CLINIC_CREATED: NotificationHandlers.on_clinic_created,
            EventType.COPILOT_DIGEST_REQUESTED: NotificationHandlers.on_copilot_digest_requested,
            EventType.APPOINTMENT_SCHEDULED: NotificationHandlers.on_appointment_scheduled,
            EventType.APPOINTMENT_UPDATED: NotificationHandlers.on_appointment_updated,
            EventType.APPOINTMENT_CANCELLED: NotificationHandlers.on_appointment_cancelled,
            # GitHub #59: staff arrival alert (assigned doctor + reception).
            EventType.APPOINTMENT_CHECKED_IN: NotificationHandlers.on_appointment_checked_in,
            EventType.PATIENT_CREATED: NotificationHandlers.on_patient_created,
            EventType.BUDGET_SENT: NotificationHandlers.on_budget_sent,
            EventType.BUDGET_ACCEPTED: NotificationHandlers.on_budget_accepted,
            EventType.BUDGET_REMINDER_SENT: NotificationHandlers.on_budget_reminder_sent,
            EventType.INVOICE_SENT: NotificationHandlers.on_invoice_sent,
            # B34 (Phase 1 reconciliation D.2): the six candidate events,
            # all confirmed by direct source read of
            # backend/app/core/events/types.py.
            EventType.PRESCRIPTION_ISSUED: NotificationHandlers.on_prescription_issued,
            EventType.PAYMENT_RECORDED: NotificationHandlers.on_payment_recorded,
            EventType.CREDIT_NOTE_ISSUED: NotificationHandlers.on_credit_note_issued,
            # Not the bare TREATMENT_COMPLETED (zero publishers anywhere in
            # the codebase) — TREATMENT_PLAN_TREATMENT_COMPLETED is the
            # event that actually fires.
            EventType.TREATMENT_PLAN_TREATMENT_COMPLETED: (
                NotificationHandlers.on_treatment_plan_treatment_completed
            ),
            EventType.STAFF_TASK_CREATED: NotificationHandlers.on_staff_task_created,
            EventType.LAB_ORDER_STATUS_CHANGED: NotificationHandlers.on_lab_order_status_changed,
            EventType.NOTIFICATION_FAILED: NotificationHandlers.on_notification_failed,
        }

    def get_erasure_contributors(self) -> list[ErasureContributor]:
        from .erasure import NotificationsErasureContributor

        return [NotificationsErasureContributor()]

    async def get_integration_health(
        self, db: AsyncSession, clinic_id: UUID
    ) -> list[IntegrationHealthStatus]:
        from .integration_health import email_integration_health

        return [await email_integration_health(db, clinic_id)]
