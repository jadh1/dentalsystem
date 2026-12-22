"""Copilot service layer — conversations, messages, settings, budget."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings as app_settings
from app.core.agents.models import Agent, AgentAuditLog
from app.core.auth.models import PlatformSetting
from app.core.email.encryption import decrypt_password, encrypt_password
from app.core.llm.base import ContentBlock, LLMConfigError
from app.core.llm.factory import get_configured_api_key, get_provider_spec

from .models import CopilotConversation, CopilotMessage, CopilotNudge, CopilotSettings
from .provider_usage import OpenRouterKeyInfoError, fetch_key_info
from .serde import content_to_json

# agent_audit_logs.status values that count as a failed tool call.
_FAILED_STATUSES = ("FAILED", "BLOCKED")

#: GitHub #37 (DF-36), CLAUDE.md SC-1: the explicitly authorized $10/month
#: default managed-AI allowance. Applied per-clinic at settings-creation
#: time (see ``get_or_create``) only when the clinic has no own API key —
#: a clinic bringing its own key is never Dentisflow-capped, full stop.
#: **Scoping note, honestly disclosed rather than silently assumed**: the
#: authorization describes this as "per organization"; this
#: implementation applies it per-clinic (the existing granularity of
#: every field on ``CopilotSettings``, including the pre-existing
#: ``monthly_token_limit`` this mirrors) — a multi-clinic organization
#: today gets $10 per managed clinic, not one shared $10 pool across the
#: whole organization. Aggregating correctly to a true per-organization
#: pool (mirroring ``whatsapp_kapso.WhatsappOrganizationQuota``'s own
#: multi-stage build) is additional, separately-scoped follow-up work,
#: not attempted here.
_MANAGED_DEFAULT_MONTHLY_COST_LIMIT_MICRO_USD = 10_000_000  # $10.00

#: Optional, OFF BY DEFAULT platform-wide ceiling across every
#: managed-AI clinic's combined spend this period — a second, coarser
#: safety net protecting this deployment's own shared OpenRouter
#: balance, independent of any one clinic's own cap. Deliberately never
#: defaulted to an invented number ("do not introduce unapproved
#: platform-funded allowances" — the $10 figure above is the one
#: number CLAUDE.md's SC-1 authorization actually names; this is not
#: it) — absent ``PlatformSetting`` row means no additional ceiling.
_PLATFORM_WIDE_CAP_SETTING_KEY = "copilot_ai_platform_wide_monthly_cap_micro_usd"


class CopilotSettingsService:
    """Per-clinic provider/model/budget, lazy-created on first read."""

    @staticmethod
    async def get_or_create(db: AsyncSession, clinic_id: UUID) -> CopilotSettings:
        row = await db.get(CopilotSettings, clinic_id)
        if row is not None:
            return CopilotSettingsService._roll_period(row)
        default_spec = get_provider_spec(app_settings.COPILOT_PROVIDER_DEFAULT)
        row = CopilotSettings(
            clinic_id=clinic_id,
            provider=default_spec.name,
            model=default_spec.default_model,
            redaction_enabled=app_settings.COPILOT_REDACTION_DEFAULT,
            period_start=datetime.now(UTC).date().replace(day=1),
            # GitHub #37 (DF-36), CLAUDE.md SC-1: a brand-new row always
            # starts with no own key (there is no api_key param to this
            # method) — i.e. managed mode — so the authorized $10/month
            # default applies from the very first turn. Irrelevant the
            # moment an admin configures the clinic's own key:
            # `ClinicBudgetGuard.check()` skips this cap entirely whenever
            # `has_api_key` is true, regardless of this stored value.
            monthly_cost_limit_micro_usd=_MANAGED_DEFAULT_MONTHLY_COST_LIMIT_MICRO_USD,
        )
        db.add(row)
        try:
            await db.flush()
        except IntegrityError:
            # Lost a create race: a second request for this clinic's
            # first-ever /settings or /providers call (the settings page
            # fires both in parallel) tried to insert the same
            # clinic_id-keyed row at the same time. The other request's
            # row already won — fetch it instead of failing this one.
            await db.rollback()
            row = await db.get(CopilotSettings, clinic_id)
            if row is None:
                raise
            return CopilotSettingsService._roll_period(row)
        return row

    @staticmethod
    def _roll_period(row: CopilotSettings) -> CopilotSettings:
        """Reset monthly counters when the calendar month has changed."""
        first_of_month = datetime.now(UTC).date().replace(day=1)
        if row.period_start != first_of_month:
            row.period_start = first_of_month
            row.period_input_tokens = 0
            row.period_output_tokens = 0
            row.period_cost_micro_usd = 0
        return row

    @staticmethod
    async def update(
        db: AsyncSession,
        clinic_id: UUID,
        data: dict[str, Any],
        acting_user_id: UUID | None = None,
    ) -> CopilotSettings:
        row = await CopilotSettingsService.get_or_create(db, clinic_id)
        # Validate only when the caller is changing the provider; otherwise a
        # digest-only PATCH would fail on clinics whose stored provider is
        # "openai" but whose deployment has no key (the digest is no-LLM).
        provider_name = data.get("provider")
        if provider_name is not None:
            try:
                spec = get_provider_spec(provider_name)
            except LLMConfigError as exc:
                raise ValueError(str(exc)) from exc
            # A key supplied in this same request covers a provider the
            # deployment itself hasn't configured globally.
            if spec.needs_api_key and not get_configured_api_key(spec) and not data.get("api_key"):
                raise ValueError(
                    f"{spec.label} provider selected but {spec.api_key_setting} is not configured"
                )
            # Switching provider without naming a model would leave the other
            # vendor's model id behind — use the registered provider's default.
            if provider_name != row.provider and not data.get("model"):
                data = {**data, "model": spec.default_model}
        # The limits are nullable, and null means "no limit": unlike the fields
        # below, an explicit None is a value here.
        for field in ("monthly_token_limit", "monthly_cost_limit_micro_usd"):
            if field in data:
                setattr(row, field, data[field])
        for field in (
            "provider",
            "model",
            "redaction_enabled",
            "digest_enabled",
            "digest_hour",
        ):
            if field in data and data[field] is not None:
                setattr(row, field, data[field])
        # Write-only: blank/omitted leaves the stored key unchanged (same
        # convention as whatsapp_kapso/sms_gateway — there is no "clear").
        if data.get("api_key"):
            row.api_key_encrypted = encrypt_password(data["api_key"])
        # Recipients (v2): a full-list replacement. ``None`` leaves it
        # unchanged; ``[]`` clears it. UUIDs are stored as strings (JSONB).
        if data.get("digest_recipient_user_ids") is not None:
            ids = [str(u) for u in data["digest_recipient_user_ids"]]
            await CopilotSettingsService._assert_clinic_members(db, clinic_id, ids)
            row.digest_recipient_user_ids = ids
        # Enabling the digest without any recipient defaults to the user
        # flipping the switch.
        if data.get("digest_enabled") and not row.digest_recipient_user_ids and acting_user_id:
            row.digest_recipient_user_ids = [str(acting_user_id)]
        await db.flush()
        return row

    @staticmethod
    def decrypted_api_key(row: CopilotSettings) -> str | None:
        """The clinic's own key for `row.provider`, or None (deployment
        env var applies) — `get_provider()` falls back on None itself."""
        if not row.api_key_encrypted:
            return None
        return decrypt_password(row.api_key_encrypted)

    @staticmethod
    async def refresh_provider_usage(db: AsyncSession, clinic_id: UUID) -> CopilotSettings:
        """Live-check OpenRouter's own ``/key`` endpoint for whichever API
        key this clinic's calls actually use, and cache the result.

        Never fabricates a number: on any failure (no key configured,
        auth rejected, rate limited, network/shape error) only
        ``provider_usage_sync_error`` changes — the numeric fields and
        ``provider_usage_synced_at`` are left exactly as they were, so the
        UI can show "last known as of <time>" next to the live error
        rather than a wiped/guessed value.

        A silent no-op for every provider other than ``openrouter`` — the
        router/schema layer is what reports ``applicable: false`` for
        those, this method just never touches the row.
        """
        row = await CopilotSettingsService.get_or_create(db, clinic_id)
        if row.provider != "openrouter":
            return row

        # The clinic's OWN key only — never the deployment-wide fallback.
        # That shared key's "/key" balance is the platform's aggregate
        # figure across every clinic funded off it, so it must never be
        # reported as this one clinic's usage (see `_provider_usage_response`
        # in router.py for the matching GET-path rule; this is the same
        # rule for the live-refresh path, which is the one that would
        # otherwise actually make the leaking network call).
        api_key = CopilotSettingsService.decrypted_api_key(row)
        if not api_key:
            row.provider_usage_sync_error = (
                "This clinic is using Dentisflow-managed AI — live balance is only "
                "available for a clinic's own OpenRouter key. Configure one below to see it."
            )
            await db.flush()
            return row

        try:
            info = await fetch_key_info(api_key)
        except OpenRouterKeyInfoError as exc:
            row.provider_usage_sync_error = str(exc)
            await db.flush()
            return row

        row.provider_usage_usd = info.usage_usd
        row.provider_usage_limit_usd = info.limit_usd
        row.provider_usage_limit_remaining_usd = info.limit_remaining_usd
        row.provider_usage_is_unlimited = info.is_unlimited
        row.provider_usage_synced_at = datetime.now(UTC)
        row.provider_usage_sync_error = None
        await db.flush()
        return row

    @staticmethod
    async def _assert_clinic_members(
        db: AsyncSession, clinic_id: UUID, user_ids: list[str]
    ) -> None:
        """Reject recipient ids that aren't active members of the clinic.

        A digest recipient must have a clinic role — the task scopes their
        email to their effective grant set (flag-aware). Importing the core
        membership model is allowed (it's core, not another module).
        """
        if not user_ids:
            return
        from app.core.auth.models import ClinicMembership

        rows = await db.scalars(
            select(ClinicMembership.user_id).where(
                ClinicMembership.clinic_id == clinic_id,
                ClinicMembership.user_id.in_([UUID(u) for u in user_ids]),
            )
        )
        members = {str(uid) for uid in rows}
        missing = [u for u in user_ids if u not in members]
        if missing:
            raise ValueError(f"Not clinic members: {', '.join(missing)}")


class NudgeService:
    """Proactive contextual nudges (ADR 0014 §Deferred). Clinic-scoped."""

    @staticmethod
    async def create(
        db: AsyncSession,
        *,
        clinic_id: UUID,
        kind: str,
        dedupe_key: str,
        payload: dict[str, Any],
        expires_at: datetime,
        required_permission: str | None = None,
    ) -> CopilotNudge | None:
        """Insert a nudge, or return None if one with the same dedupe_key
        already exists for the clinic (idempotent against event replays)."""
        existing = await db.scalar(
            select(CopilotNudge.id).where(
                CopilotNudge.clinic_id == clinic_id,
                CopilotNudge.dedupe_key == dedupe_key,
            )
        )
        if existing is not None:
            return None
        nudge = CopilotNudge(
            clinic_id=clinic_id,
            kind=kind,
            dedupe_key=dedupe_key,
            payload=payload,
            required_permission=required_permission,
            expires_at=expires_at,
        )
        db.add(nudge)
        await db.flush()
        return nudge

    @staticmethod
    async def list_active(db: AsyncSession, clinic_id: UUID, *, role: str) -> list[CopilotNudge]:
        """Pending, non-expired nudges the viewer's role is allowed to act on."""
        from app.core.auth.permissions import permission_matches
        from app.core.auth.rbac import granted_permissions_for

        granted = await granted_permissions_for(db, clinic_id, role)
        rows = (
            (
                await db.execute(
                    select(CopilotNudge)
                    .where(
                        CopilotNudge.clinic_id == clinic_id,
                        CopilotNudge.status == "pending",
                        CopilotNudge.expires_at > datetime.now(UTC),
                    )
                    .order_by(CopilotNudge.created_at.desc())
                    .limit(20)
                )
            )
            .scalars()
            .all()
        )
        return [
            n
            for n in rows
            if n.required_permission is None
            or any(permission_matches(n.required_permission, g) for g in granted)
        ]

    @staticmethod
    async def dismiss(db: AsyncSession, clinic_id: UUID, nudge_id: UUID) -> bool:
        nudge = await db.get(CopilotNudge, nudge_id)
        if nudge is None or nudge.clinic_id != clinic_id:
            return False
        nudge.status = "dismissed"
        await db.flush()
        return True


class PendingService:
    """Read-only "Pendientes" feed (IA redesign Fase 2).

    Aggregates open work the caller can act on — overdue recalls and
    budgets awaiting a response — by calling the **same tools** the chat
    and digest use, through the registry with the caller's role
    permissions (RBAC parity by construction; ADR 0015). No new tables,
    no cross-module imports — copilot's ``depends = []`` holds. Each item
    deep-links to the owning module; the agent performs no writes here.
    """

    @staticmethod
    async def _context(db: AsyncSession, clinic_id: UUID, role: str, user_id: UUID):
        from app.core.agents.context import AgentContext, AgentMode
        from app.core.agents.models import AgentSession
        from app.core.agents.service import AgentService
        from app.core.agents.tools.registry import tool_registry
        from app.core.auth.rbac import granted_permissions_for

        from .bridge import COPILOT_GUARDRAILS

        agent = await db.scalar(
            select(Agent).where(Agent.clinic_id == clinic_id, Agent.type == "copilot").limit(1)
        )
        if agent is None:
            agent = await AgentService.create_agent(
                db, clinic_id, name="Copilot", type="copilot", mode="autonomous"
            )
        # Reuse a single per-clinic "pending" session so a drawer open
        # doesn't insert a session row every time.
        session = await db.scalar(
            select(AgentSession)
            .where(
                AgentSession.agent_id == agent.id,
                AgentSession.session_metadata.op("->>")("surface") == "copilot_pending",
            )
            .limit(1)
        )
        if session is None:
            session = await AgentService.start_session(
                db,
                agent_id=agent.id,
                clinic_id=clinic_id,
                supervisor_id=user_id,
                metadata={"surface": "copilot_pending"},
            )
        return AgentContext(
            agent_id=agent.id,
            session_id=session.id,
            clinic_id=clinic_id,
            mode=AgentMode.AUTONOMOUS,
            permissions=await granted_permissions_for(db, clinic_id, role),
            tools=tool_registry,
            db=db,
            supervisor_id=user_id,
            guardrail_config=COPILOT_GUARDRAILS,
        )

    @staticmethod
    async def get(
        db: AsyncSession, clinic_id: UUID, *, role: str, user_id: UUID
    ) -> list[dict[str, Any]]:
        from app.core.agents.tools.registry import tool_registry

        ctx = await PendingService._context(db, clinic_id, role, user_id)

        async def call(name: str, args: dict) -> dict | None:
            if name not in tool_registry.list():
                return None  # module uninstalled
            res = await tool_registry.call(ctx, name, args)
            return res.data if res.ok else None  # permission denied → omit

        items: list[dict[str, Any]] = []

        recalls = await call("recalls.list_due_recalls", {"overdue": True})
        for r in (recalls or {}).get("recalls", []):
            items.append(
                {
                    "kind": "recall",
                    "id": str(r.get("id")),
                    "patient_id": (str(r["patient_id"]) if r.get("patient_id") else None),
                    "title": r.get("patient_name"),
                    "reason": r.get("reason"),
                    "priority": r.get("priority"),
                    "link": "/recalls",
                }
            )

        budgets = await call("budget.list_budgets", {"status": ["sent"]})
        for b in (budgets or {}).get("budgets", []):
            items.append(
                {
                    "kind": "budget",
                    "id": str(b.get("id")),
                    "patient_id": (str(b["patient_id"]) if b.get("patient_id") else None),
                    "title": b.get("patient_name"),
                    "number": b.get("number"),
                    "amount": b.get("total"),
                    "link": f"/budgets/{b.get('id')}",
                }
            )

        return items


class CopilotMetricsService:
    """Read-only observability over copilot usage (issue: dashboards).

    Aggregates the existing ``agent_audit_logs`` (filtered to copilot
    agents) plus ``copilot_settings`` budget counters — no new table. All
    queries are clinic-scoped.
    """

    @staticmethod
    async def get(db: AsyncSession, clinic_id: UUID, *, window_days: int = 30) -> dict[str, Any]:
        window_days = min(max(window_days, 1), 365)
        cutoff = datetime.now(UTC) - timedelta(days=window_days)
        failed = AgentAuditLog.status.in_(_FAILED_STATUSES)

        def _scoped(stmt):
            return stmt.join(Agent, Agent.id == AgentAuditLog.agent_id).where(
                Agent.type == "copilot",
                AgentAuditLog.clinic_id == clinic_id,
                AgentAuditLog.created_at >= cutoff,
            )

        totals = (
            await db.execute(
                _scoped(
                    select(
                        func.count().label("total"),
                        func.count().filter(failed).label("failed"),
                        func.avg(AgentAuditLog.execution_time_ms).label("avg_ms"),
                    ).select_from(AgentAuditLog)
                )
            )
        ).one()

        tool_rows = (
            await db.execute(
                _scoped(
                    select(
                        AgentAuditLog.tool_name,
                        func.count().label("calls"),
                        func.count().filter(failed).label("errors"),
                    ).select_from(AgentAuditLog)
                )
                .group_by(AgentAuditLog.tool_name)
                .order_by(func.count().desc())
                .limit(10)
            )
        ).all()

        conversations = await db.scalar(
            select(func.count())
            .select_from(CopilotConversation)
            .where(
                CopilotConversation.clinic_id == clinic_id,
                CopilotConversation.created_at >= cutoff,
            )
        )

        settings_row = await CopilotSettingsService.get_or_create(db, clinic_id)
        used = settings_row.period_input_tokens + settings_row.period_output_tokens
        limit = settings_row.monthly_token_limit
        total = int(totals.total or 0)

        return {
            "window_days": window_days,
            "total_tool_calls": total,
            "failed_tool_calls": int(totals.failed or 0),
            "error_rate": (int(totals.failed or 0) / total) if total else 0.0,
            "avg_execution_ms": int(totals.avg_ms or 0),
            "conversations": int(conversations or 0),
            "top_tools": [
                {"tool_name": r.tool_name, "calls": int(r.calls), "errors": int(r.errors)}
                for r in tool_rows
            ],
            "period_input_tokens": settings_row.period_input_tokens,
            "period_output_tokens": settings_row.period_output_tokens,
            "monthly_token_limit": limit,
            "token_usage_pct": (used / limit) if limit else None,
        }


class ConversationService:
    @staticmethod
    async def create(
        db: AsyncSession,
        *,
        clinic_id: UUID,
        user_id: UUID,
        provider: str,
        model: str,
        context: dict | None = None,
        session_id: UUID | None = None,
    ) -> CopilotConversation:
        conv = CopilotConversation(
            clinic_id=clinic_id,
            user_id=user_id,
            provider=provider,
            model=model,
            context=context or {},
            session_id=session_id,
        )
        db.add(conv)
        await db.flush()
        return conv

    @staticmethod
    async def get(
        db: AsyncSession, clinic_id: UUID, conversation_id: UUID, *, user_id: UUID | None = None
    ) -> CopilotConversation | None:
        conv = await db.get(CopilotConversation, conversation_id)
        if conv is None or conv.clinic_id != clinic_id:
            return None
        if user_id is not None and conv.user_id != user_id:
            return None
        return conv

    @staticmethod
    async def list(
        db: AsyncSession,
        clinic_id: UUID,
        *,
        user_id: UUID | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[CopilotConversation], int]:
        page_size = min(max(page_size, 1), 100)
        conditions = [CopilotConversation.clinic_id == clinic_id]
        if user_id is not None:
            conditions.append(CopilotConversation.user_id == user_id)
        total = await db.scalar(
            select(func.count()).select_from(CopilotConversation).where(*conditions)
        )
        rows = (
            (
                await db.execute(
                    select(CopilotConversation)
                    .where(*conditions)
                    .order_by(CopilotConversation.updated_at.desc(), CopilotConversation.id)
                    .limit(page_size)
                    .offset((page - 1) * page_size)
                )
            )
            .scalars()
            .all()
        )
        return list(rows), int(total or 0)

    @staticmethod
    async def list_messages(db: AsyncSession, conversation_id: UUID) -> list[CopilotMessage]:
        rows = (
            (
                await db.execute(
                    select(CopilotMessage)
                    .where(CopilotMessage.conversation_id == conversation_id)
                    .order_by(CopilotMessage.seq.asc())
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    @staticmethod
    async def _next_seq(db: AsyncSession, conversation_id: UUID) -> int:
        current = await db.scalar(
            select(func.max(CopilotMessage.seq)).where(
                CopilotMessage.conversation_id == conversation_id
            )
        )
        return int(current or 0) + 1

    @staticmethod
    async def append_message(
        db: AsyncSession,
        conv: CopilotConversation,
        *,
        role: str,
        blocks: list[ContentBlock],
        input_tokens: int = 0,
        output_tokens: int = 0,
        cost_micro_usd: int | None = None,
    ) -> CopilotMessage:
        msg = CopilotMessage(
            conversation_id=conv.id,
            clinic_id=conv.clinic_id,
            seq=await ConversationService._next_seq(db, conv.id),
            role=role,
            content=content_to_json(blocks),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_micro_usd=cost_micro_usd,
        )
        db.add(msg)
        await db.flush()
        return msg


class ClinicBudgetGuard:
    """BudgetGuard backed by ``copilot_settings`` monthly token + cost
    counters.

    Mutates the settings + conversation rows in place; the caller commits.
    **Real dollar accounting (GitHub #37, DF-36)**: cost comes from the
    provider's OWN reported ``Usage.cost_usd`` per completed round-trip
    (OpenRouter's Chat Completions response includes a real ``cost``
    field automatically — see ``core.llm.base.Usage``'s own docstring),
    never a locally-maintained per-model price table — correct
    regardless of which model a clinic happens to be using, or how many
    different models it switches between within a period. A provider
    that doesn't report cost leaves it ``None`` for that call; the
    dollar ceiling simply isn't advanced for a call this deployment has
    no real cost figure for, rather than guessing.

    **The dollar ceiling never applies to a clinic using its own API
    key** (``self._s.has_api_key``) — that clinic pays its own provider
    bill directly; Dentisflow has no business imposing a spending limit
    on money that was never Dentisflow's. The only enforcement that can
    ever gate an own-key clinic is a cap *that clinic's own admin* set
    via ``monthly_token_limit``/``monthly_cost_limit_micro_usd`` itself —
    exactly the same self-service field, just now dollar-denominated.

    Concurrency (A2-dep.copilot-budget, Phase 1 reconciliation D.3/D.4):
    ``check()`` takes a ``SELECT ... FOR UPDATE`` on the clinic's
    ``copilot_settings`` row before reading the period counters. A plain
    read-then-increment here was concurrency-unsafe — two simultaneous
    turns for the same clinic could both read "under limit" before either
    committed its own increment, both proceed, and the loser's absolute
    UPDATE would silently clobber the winner's count (real-money
    duplicate-spend exposure: a clinic that set a monthly cap could
    exceed it with no error, under nothing more exotic than a double
    click or two browser tabs). The lock serializes concurrent turns for
    the *same* clinic for the lifetime of the surrounding transaction —
    same remediation shape as the already-safe scheduled jobs elsewhere
    in this codebase (`verifactu`'s "correctness-safe-not-optimal, plain
    with_for_update()"), chosen deliberately over `skip_locked` because a
    second turn must wait and see the first's real usage, not skip.
    ``record()`` needs no lock of its own — `check()` already holds one
    for the rest of this transaction, so the increment can never
    interleave with another transaction's.
    """

    def __init__(
        self, db: AsyncSession, settings_row: CopilotSettings, conv: CopilotConversation
    ) -> None:
        self._db = db
        self._s = settings_row
        self._conv = conv
        self.threshold_crossed = False
        #: The most recently recorded call's own cost, in micro-USD —
        #: set by `record()`, read by `bridge.py` to attribute cost onto
        #: the one `CopilotMessage` row that call corresponds to. `None`
        #: before any call, or when the provider didn't report cost.
        self.last_cost_micro_usd: int | None = None

    def _effective_cost_limit_micro_usd(self) -> int | None:
        """``None`` whenever no dollar ceiling applies — either because
        none is configured, or because this clinic pays its own
        provider bill (``has_api_key``), which Dentisflow never caps."""
        if self._s.has_api_key:
            return None
        return self._s.monthly_cost_limit_micro_usd

    async def check(self) -> bool:
        token_limit = self._s.monthly_token_limit
        cost_limit = self._effective_cost_limit_micro_usd()
        # GitHub #37 (DF-36): the original version returned True here
        # whenever `monthly_token_limit` was None, *unconditionally* —
        # even when a real dollar ceiling was configured, that ceiling
        # was silently never checked at all. Both dimensions are now
        # evaluated independently; only "neither applies" skips the lock.
        if token_limit is None and cost_limit is None:
            return not await self._platform_wide_cap_exceeded()

        await self._db.execute(
            select(CopilotSettings.clinic_id)
            .where(CopilotSettings.clinic_id == self._s.clinic_id)
            .with_for_update()
        )
        await self._db.refresh(
            self._s,
            attribute_names=[
                "period_input_tokens",
                "period_output_tokens",
                "period_cost_micro_usd",
            ],
        )
        if token_limit is not None:
            used_tokens = self._s.period_input_tokens + self._s.period_output_tokens
            if used_tokens >= token_limit:
                return False
        if cost_limit is not None and self._s.period_cost_micro_usd >= cost_limit:
            return False
        return not await self._platform_wide_cap_exceeded()

    async def _platform_wide_cap_exceeded(self) -> bool:
        """Best-effort, unlocked aggregate check across every managed-AI
        clinic's combined spend this period — a coarser, OFF-BY-DEFAULT
        safety net, never a per-clinic guarantee. Deliberately not row-
        locked (locking every managed clinic's row on every turn would
        be a real contention/perf cost for a ceiling most deployments
        never configure); a narrow race at the exact boundary is an
        accepted, documented trade-off — the same "correctness-safe-not-
        optimal" posture `verifactu`'s own scheduled jobs already use in
        this codebase for a coarse ceiling, not a per-transaction one.
        Skips the query entirely (zero added cost) when unconfigured.
        """
        if self._s.has_api_key:
            return False  # never applies to an own-key clinic
        setting = await self._db.get(PlatformSetting, _PLATFORM_WIDE_CAP_SETTING_KEY)
        if setting is None:
            return False
        try:
            cap = int(setting.value["amount_micro_usd"])
        except (KeyError, TypeError, ValueError):
            return False
        first_of_month = datetime.now(UTC).date().replace(day=1)
        total = await self._db.scalar(
            select(func.coalesce(func.sum(CopilotSettings.period_cost_micro_usd), 0)).where(
                CopilotSettings.api_key_encrypted.is_(None),
                CopilotSettings.period_start == first_of_month,
            )
        )
        return (total or 0) >= cap

    def record(self, input_tokens: int, output_tokens: int, cost_usd: float | None = None) -> None:
        self._s.period_input_tokens += input_tokens
        self._s.period_output_tokens += output_tokens
        self._conv.total_input_tokens += input_tokens
        self._conv.total_output_tokens += output_tokens

        cost_micro_usd = round(cost_usd * 1_000_000) if cost_usd is not None else None
        self.last_cost_micro_usd = cost_micro_usd
        if cost_micro_usd is not None:
            self._s.period_cost_micro_usd += cost_micro_usd
            self._conv.cost_micro_usd += cost_micro_usd

        token_limit = self._s.monthly_token_limit
        if token_limit:
            used = self._s.period_input_tokens + self._s.period_output_tokens
            if used >= int(token_limit * 0.8):
                self.threshold_crossed = True
        cost_limit = self._effective_cost_limit_micro_usd()
        if cost_limit and self._s.period_cost_micro_usd >= int(cost_limit * 0.8):
            self.threshold_crossed = True
