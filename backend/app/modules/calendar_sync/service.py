"""calendar_sync business logic: connection lifecycle + outbox dispatch.

No HTTP concerns here (routers stay thin, per project convention). Every
query is clinic-scoped. Tokens are Fernet-encrypted at rest via
``app.core.email.encryption`` — decrypted only in-memory, immediately
before a provider call, never logged.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy import update as sql_update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.email.encryption import decrypt_password, encrypt_password
from app.modules.agenda.models import Appointment

from .adapters import (
    CalendarAuthError,
    CalendarEventAlreadyExistsError,
    CalendarProviderAdapterError,
    get_adapter,
)
from .adapters.base import CalendarEventData
from .models import CalendarConnection, CalendarEventMapping
from .state import sign_state, verify_state

logger = logging.getLogger(__name__)

_DISPATCH_BATCH = 50


def _stable_client_event_id(mapping_id: UUID) -> str:
    """A deterministic, provider-valid event id derived from the
    mapping's own (already-stable, assigned-at-INSERT-time) UUID — the
    durable operation identity bug A2's closure pass establishes before
    any external side effect for providers that support it (verified:
    Google Calendar's events.insert documents a caller-chosen `id`,
    base32hex, 5-1024 chars, unique per calendar).

    Re-deriving this from mapping.id on every attempt (never generating
    a fresh one per attempt) is what makes a retry — including one after
    a crash between the provider accepting it and this process
    persisting that fact — ask the provider about the *same* identity
    every time, rather than a new one.
    """
    import base64

    return base64.b32hexencode(mapping_id.bytes).decode("ascii").lower().rstrip("=")


def provider_configured(provider: str) -> bool:
    """Instance-level readiness: has an operator set the provider's OAuth
    client credentials? Independent of any particular clinic/connection —
    this is what the settings page calls "not configured"."""
    if provider == "google":
        return bool(settings.GOOGLE_CALENDAR_CLIENT_ID and settings.GOOGLE_CALENDAR_CLIENT_SECRET)
    if provider == "microsoft":
        return bool(
            settings.MICROSOFT_CALENDAR_CLIENT_ID and settings.MICROSOFT_CALENDAR_CLIENT_SECRET
        )
    raise ValueError(f"Unknown calendar provider: {provider!r}")


def redirect_uri_for(provider: str) -> str:
    if provider == "google":
        return settings.GOOGLE_CALENDAR_REDIRECT_URI
    if provider == "microsoft":
        return settings.MICROSOFT_CALENDAR_REDIRECT_URI
    raise ValueError(f"Unknown calendar provider: {provider!r}")


class CalendarSyncService:
    # ------------------------------------------------------------- settings
    @staticmethod
    async def get_connection(
        db: AsyncSession, clinic_id: UUID, user_id: UUID, provider: str
    ) -> CalendarConnection | None:
        return (
            await db.execute(
                select(CalendarConnection).where(
                    CalendarConnection.clinic_id == clinic_id,
                    CalendarConnection.user_id == user_id,
                    CalendarConnection.provider == provider,
                )
            )
        ).scalar_one_or_none()

    @staticmethod
    async def list_connections_for_user(
        db: AsyncSession, clinic_id: UUID, user_id: UUID
    ) -> list[CalendarConnection]:
        return list(
            (
                await db.execute(
                    select(CalendarConnection).where(
                        CalendarConnection.clinic_id == clinic_id,
                        CalendarConnection.user_id == user_id,
                    )
                )
            )
            .scalars()
            .all()
        )

    # --------------------------------------------------------------- connect
    @staticmethod
    def build_authorization_url(provider: str, *, clinic_id: UUID, user_id: UUID) -> str:
        """Build the provider's consent-screen URL. Raises ``ValueError`` if
        the instance has no client credentials configured for this
        provider — callers must check ``provider_configured`` first (the
        router does, returning 400 rather than redirecting to a consent
        screen that will fail)."""
        if not provider_configured(provider):
            raise ValueError(f"{provider} calendar sync is not configured on this instance")
        state = sign_state(clinic_id=clinic_id, user_id=user_id, provider=provider)
        adapter = get_adapter(provider)
        return adapter.build_authorization_url(state=state, redirect_uri=redirect_uri_for(provider))

    @staticmethod
    async def complete_connect(
        db: AsyncSession,
        provider: str,
        *,
        clinic_id: UUID,
        user_id: UUID,
        code: str,
        state: str,
    ) -> CalendarConnection:
        """Exchange ``code`` for tokens, verify with a live "list calendars"
        call, and persist the connection. Only marks ``status="connected"``
        once that live call has actually succeeded (honest-status pattern,
        issue precedent: KapsoSettingsPage/TelephonySettingsPage)."""
        verify_state(state, clinic_id=clinic_id, user_id=user_id, provider=provider)

        adapter = get_adapter(provider)
        tokens = await adapter.exchange_code(code=code, redirect_uri=redirect_uri_for(provider))

        connection = await CalendarSyncService.get_connection(db, clinic_id, user_id, provider)
        # GitHub #107 (DF-106): captured before any mutation below — a
        # connection that was NOT already `connected` (disconnected,
        # error, or brand new) means mappings may have gone stale while
        # this account's dispatch was skipped. `_dispatch_one` marks a
        # mapping `skipped` on every tick while `connection.status ==
        # "disconnected"` (service.py's own gotcha), and
        # `mark_pending_for_appointment` excludes a disconnected
        # connection from the set it reopens to `pending` at all — so an
        # appointment cancelled or reassigned while this account was
        # disconnected left its mapping frozen at whatever it was
        # (`synced`/`skipped`), never re-evaluated, with nothing else to
        # trigger reconciliation until some unrelated future edit on the
        # same appointment happened to touch it.
        was_connected = connection is not None and connection.status == "connected"
        if connection is None:
            connection = CalendarConnection(
                clinic_id=clinic_id, user_id=user_id, provider=provider, status="error"
            )
            db.add(connection)

        connection.access_token_encrypted = encrypt_password(tokens.access_token)
        connection.token_expires_at = tokens.expires_at
        # Some providers (Google, after the user's first-ever consent) omit
        # `refresh_token` on later exchanges — keep whatever is already
        # stored in that case rather than overwriting it with an empty
        # value. A brand-new connection that gets no refresh token at all
        # cannot self-renew once the access token expires; surfaced below
        # as an honest `error` status rather than a silent `connected`.
        if tokens.refresh_token:
            connection.refresh_token_encrypted = encrypt_password(tokens.refresh_token)
        elif not connection.refresh_token_encrypted:
            connection.refresh_token_encrypted = ""

        try:
            calendars = await adapter.list_calendars(access_token=tokens.access_token)
            primary = next((c for c in calendars if c.is_primary), None) or (
                calendars[0] if calendars else None
            )
            if primary is None:
                connection.status = "error"
                connection.last_error = "no writable calendar returned by the provider"
            elif not connection.refresh_token_encrypted:
                connection.external_calendar_id = primary.id
                connection.status = "error"
                connection.last_error = (
                    "provider did not return a refresh token; disconnect and "
                    "reconnect to grant consent again"
                )
            else:
                connection.external_calendar_id = primary.id
                connection.status = "connected"
                connection.last_error = None
                # GitHub #110 (DF-109): this is OAuth/transport success,
                # not an appointment sync — `last_synced_at` is reserved
                # for `_dispatch_one`'s own real appointment-write success.
                connection.last_connected_at = datetime.now(UTC)
        except CalendarProviderAdapterError as exc:
            connection.status = "error"
            connection.last_error = str(exc)[:2000]

        if connection.status == "connected" and not was_connected:
            # Re-open every mapping this connection already has — except
            # ones already queued (`pending`/`failed`, left alone so a
            # concurrent dispatch tick isn't clobbered) — so the next
            # dispatch re-evaluates each one against the appointment's
            # CURRENT state (`_dispatch_one` always re-reads it live,
            # never trusts a snapshot). This never transmits anything
            # itself — same DB-only, no-network contract as
            # `mark_pending_for_appointment` — the scheduled dispatch
            # tick does the actual provider calls, once reconnected.
            await db.execute(
                sql_update(CalendarEventMapping)
                .where(
                    CalendarEventMapping.connection_id == connection.id,
                    CalendarEventMapping.sync_status.not_in(("pending", "failed")),
                )
                .values(sync_status="pending", last_error=None, attempts=0)
            )

        await db.commit()
        await db.refresh(connection)
        return connection

    @staticmethod
    async def disconnect(
        db: AsyncSession, clinic_id: UUID, user_id: UUID, provider: str
    ) -> CalendarConnection | None:
        connection = await CalendarSyncService.get_connection(db, clinic_id, user_id, provider)
        if connection is None:
            return None
        connection.status = "disconnected"
        connection.access_token_encrypted = ""
        connection.refresh_token_encrypted = ""
        connection.token_expires_at = None
        connection.last_error = None
        await db.commit()
        await db.refresh(connection)
        return connection

    # ------------------------------------------------------- outbox: enqueue
    @staticmethod
    async def mark_pending_for_appointment(
        db: AsyncSession, *, clinic_id: UUID, professional_id: UUID, appointment_id: UUID
    ) -> None:
        """Upsert one pending ``CalendarEventMapping`` per active connection
        belonging to the appointment's assigned professional.

        DB-only, no network I/O — the scheduled dispatch tick does the
        provider calls. Safe to call from both a transactional handler
        (``db=`` the publisher's session) and an own-session handler.
        """
        # Bug A4: on reassignment, the OLD professional's mapping row —
        # already `synced`, with a real external_event_id — was never
        # touched by this function. `_dispatch_one`'s query only ever
        # selects `pending`/`failed` rows, so a `synced` row for a
        # professional who no longer owns this appointment would stay
        # `synced` forever: never re-evaluated, never deleted, the
        # dispatcher never even looks at it again. Reconciling against
        # *every* existing mapping for this appointment (not only the
        # current professional's connections) re-opens any mapping whose
        # owner no longer matches — `_dispatch_one`'s own ownership check
        # (below) then deletes the external event on the next tick,
        # exactly like the existing cancellation branch. This re-runs
        # correctly on every call (idempotent under repeated
        # reassignment): a mapping that's already correctly owned is left
        # alone (only re-opened when its connection stops matching), and
        # one that's already `pending` for the right reason stays as-is.
        existing_mappings = (
            (
                await db.execute(
                    select(CalendarEventMapping)
                    .join(
                        CalendarConnection,
                        CalendarEventMapping.connection_id == CalendarConnection.id,
                    )
                    .where(
                        CalendarEventMapping.appointment_id == appointment_id,
                        CalendarEventMapping.sync_status.not_in(("pending", "skipped")),
                        CalendarConnection.user_id != professional_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        for stale in existing_mappings:
            stale.sync_status = "pending"
            stale.last_error = None
            stale.attempts = 0

        connections = (
            (
                await db.execute(
                    select(CalendarConnection).where(
                        CalendarConnection.clinic_id == clinic_id,
                        CalendarConnection.user_id == professional_id,
                        CalendarConnection.status.in_(("connected", "error")),
                    )
                )
            )
            .scalars()
            .all()
        )

        for connection in connections:
            mapping = (
                await db.execute(
                    select(CalendarEventMapping).where(
                        CalendarEventMapping.appointment_id == appointment_id,
                        CalendarEventMapping.connection_id == connection.id,
                    )
                )
            ).scalar_one_or_none()
            if mapping is None:
                db.add(
                    CalendarEventMapping(
                        appointment_id=appointment_id,
                        connection_id=connection.id,
                        clinic_id=clinic_id,
                        sync_status="pending",
                    )
                )
            else:
                mapping.sync_status = "pending"
                mapping.last_error = None
                mapping.attempts = 0
        await db.flush()

    # ------------------------------------------------------ outbox: dispatch
    @staticmethod
    async def dispatch_pending(db: AsyncSession, limit: int = _DISPATCH_BATCH) -> int:
        """Drain a batch of pending/failed mappings. Returns count actually
        claimed and dispatched by this call (not merely candidates — see
        ``_claim_and_dispatch_one``).

        GitHub #73 (DF-72): a single ``FOR UPDATE SKIP LOCKED`` batch claim
        used to be held across the WHOLE loop, with ``db.commit()`` inside
        it per row (Bug A2's fix, see ``_claim_and_dispatch_one``'s own
        docstring). The first commit ends the transaction that batch claim
        locked every row under — releasing the locks on every row still
        left to process, not just the one in flight. A second worker's own
        batch claim could then select any of those not-yet-processed rows
        immediately, while this worker's loop still held the SAME rows as
        plain Python objects with no lock at all and would go on to
        dispatch them anyway — redundant provider calls, a stale write
        clobbering the other worker's, or both.

        Fixed by only ever listing *candidate* ids here (no lock at all —
        a plain snapshot) and re-claiming each one fresh, right before
        it's processed, in ``_claim_and_dispatch_one``. Candidates already
        claimed (or no longer eligible) by the time this worker gets to
        them are silently skipped via the same ``SKIP LOCKED`` semantics,
        scoped now to one row's own short-lived lock instead of the
        batch's."""
        candidate_ids = (
            (
                await db.execute(
                    select(CalendarEventMapping.id)
                    .where(
                        CalendarEventMapping.sync_status.in_(("pending", "failed")),
                        CalendarEventMapping.attempts < CalendarEventMapping.max_attempts,
                    )
                    .order_by(CalendarEventMapping.updated_at)
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )

        attempted = 0
        for mapping_id in candidate_ids:
            if await CalendarSyncService._claim_and_dispatch_one(db, mapping_id):
                attempted += 1
        return attempted

    @staticmethod
    async def _claim_and_dispatch_one(db: AsyncSession, mapping_id: UUID) -> bool:
        """Re-claim ``mapping_id`` — ``FOR UPDATE SKIP LOCKED`` scoped to
        this one row, re-checking the same eligibility the batch
        candidate list used — then dispatch and commit it. Returns
        ``False`` (no-op) when a concurrent worker already holds or has
        already resolved this row; the caller must not count that as an
        attempt of its own.

        Bug A2 (calendar_sync's own instance of the same defect class):
        the commit below must happen right after this ONE row, not at
        the end of a whole batch loop — a crash mid-batch would otherwise
        roll back every row processed so far in this tick, including ones
        whose ``adapter.create_event()`` had *already* succeeded against
        the real provider, and retrying those next tick would create a
        second, duplicate external event. Committing per row bounds a
        crash's blast radius to at most the one row in flight, matching
        the notifications outbox's own per-row commit discipline
        (``integrations.gateway.WebhookGateway._dispatch_one``)."""
        mapping = (
            await db.execute(
                select(CalendarEventMapping)
                .where(
                    CalendarEventMapping.id == mapping_id,
                    CalendarEventMapping.sync_status.in_(("pending", "failed")),
                    CalendarEventMapping.attempts < CalendarEventMapping.max_attempts,
                )
                .with_for_update(skip_locked=True)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if mapping is None:
            return False

        try:
            async with db.begin_nested():
                await CalendarSyncService._dispatch_one(db, mapping)
        except Exception as exc:  # noqa: BLE001 — isolate one poisoned row
            logger.error(
                "calendar_sync dispatch failed for mapping %s: %s",
                mapping.id,
                exc,
                exc_info=True,
            )
        await db.commit()
        return True

    @staticmethod
    async def _dispatch_one(db: AsyncSession, mapping: CalendarEventMapping) -> None:
        mapping.last_attempt_at = datetime.now(UTC)
        mapping.attempts += 1

        connection = await db.get(CalendarConnection, mapping.connection_id)
        if connection is None or connection.status == "disconnected":
            mapping.sync_status = "skipped"
            mapping.last_error = "connection disconnected or missing"
            return

        appointment = await db.get(Appointment, mapping.appointment_id)
        if appointment is None:
            mapping.sync_status = "skipped"
            mapping.last_error = "appointment no longer exists"
            return

        adapter = get_adapter(connection.provider)

        try:
            access_token = await CalendarSyncService._valid_access_token(db, connection, adapter)
        except CalendarProviderAdapterError as exc:
            mapping.sync_status = "failed"
            mapping.last_error = f"token refresh failed: {exc}"[:2000]
            connection.status = "error"
            connection.last_error = mapping.last_error
            return

        # Bug A4: re-derived fresh on every tick, never trusted from a
        # payload snapshot — same philosophy as the cancellation check
        # right below, which also re-reads current truth rather than
        # relying on what the triggering event said. A mapping whose
        # connection belongs to a professional whose this appointment is
        # no longer assigned to must be deleted, exactly like a
        # cancelled appointment — never updated, which would actively
        # keep a different, no-longer-authorized professional's calendar
        # synchronized with this patient's current details. Robust to
        # repeated reassignment and to out-of-order event delivery: this
        # check depends only on the two current rows, never on which
        # event triggered this tick or in what order.
        reassigned_away = connection.user_id != appointment.professional_id

        try:
            if appointment.status == "cancelled" or reassigned_away:
                # GitHub #27 (DF-26): the event being deleted here must be
                # looked up on the calendar it was actually CREATED on
                # (``mapping.synced_calendar_id``, set at create/update
                # time below) — never ``connection.external_calendar_id``,
                # today's active selection. The calendar-selection-change
                # branch further down already gets this right; this
                # branch (cancellation/reassignment) didn't, so a calendar
                # selection change landing *before* a cancellation or
                # reassignment made this delete target the NEW calendar
                # with an event id that only ever existed on the OLD one
                # — the provider call fails (or silently no-ops) and the
                # real stale event is left behind on the original
                # calendar, visible to whoever still has it open.
                if mapping.external_event_id and mapping.synced_calendar_id:
                    await adapter.delete_event(
                        access_token=access_token,
                        calendar_id=mapping.synced_calendar_id,
                        external_event_id=mapping.external_event_id,
                    )
                # GitHub #72 (DF-71): external_event_id/synced_calendar_id
                # used to survive this transition untouched. A→B→A left
                # A's mapping "skipped" but still pointing at the event
                # just deleted on the provider; mark_pending_for_appointment
                # reopens it to "pending" without touching either field
                # either, so a return to A fell into the `else` (update)
                # branch below against an id the provider had already
                # discarded — permanently `failed`, never falling back to
                # create. Cleared here (only reached after the delete
                # above has actually run — a transient delete failure
                # raises before this point and leaves both fields intact
                # for a clean retry next tick, same as the calendar-
                # selection-change branch below): a future reopen of this
                # mapping has nothing stale left to reuse and goes through
                # `create_event` fresh.
                mapping.external_event_id = None
                mapping.synced_calendar_id = None
                mapping.sync_status = "skipped"
                mapping.last_error = None
            elif connection.external_calendar_id is None:
                mapping.sync_status = "failed"
                mapping.last_error = "connection has no external_calendar_id"
            elif (
                mapping.external_event_id is not None
                and mapping.synced_calendar_id is not None
                and mapping.synced_calendar_id != connection.external_calendar_id
            ):
                # Phase 2 closure (calendar-selection-change gap): the
                # connection now points at a different external calendar
                # than the one this event was created against. Updating
                # in place would target the NEW calendar with an event
                # id that belongs to the OLD one — must not. Clean up the
                # stale event on the old calendar (the same account, just
                # a different calendar within it — unlike bug A4's
                # reassignment case, this never crosses to a different,
                # unauthorized person) and fall through to a fresh create
                # against the new calendar on the *next* tick, by
                # clearing the stale id now.
                #
                # GitHub #106 (DF-105): this used to catch and merely LOG
                # a delete failure here, then clear the stale id and mark
                # `pending` regardless — discarding the only record
                # needed to retry cleanup, while the next tick's create
                # (since external_event_id was cleared) put a second,
                # duplicate visit on the new calendar. A transient
                # failure must do nothing here — same as every other
                # provider call in this method — and let it propagate to
                # the outer `except CalendarProviderAdapterError` below,
                # which marks the mapping `failed` without touching
                # either field. A later retry re-enters this exact branch
                # (the condition only depends on the two still-unchanged
                # fields) and retries the SAME delete against the SAME
                # id, rather than silently losing track of it.
                await adapter.delete_event(
                    access_token=access_token,
                    calendar_id=mapping.synced_calendar_id,
                    external_event_id=mapping.external_event_id,
                )
                mapping.external_event_id = None
                mapping.synced_calendar_id = None
                mapping.sync_status = "pending"
                mapping.last_error = None
            elif mapping.external_event_id is None:
                event_data = CalendarSyncService._event_data(appointment)
                client_event_id = (
                    _stable_client_event_id(mapping.id)
                    if adapter.supports_client_event_id
                    else None
                )
                transaction_id = str(mapping.id) if adapter.supports_transaction_id else None
                try:
                    mapping.external_event_id = await adapter.create_event(
                        access_token=access_token,
                        calendar_id=connection.external_calendar_id,
                        event=event_data,
                        event_id=client_event_id,
                        transaction_id=transaction_id,
                    )
                except CalendarEventAlreadyExistsError:
                    # Bug A2 closure: this id was already created — by
                    # this exact row's own prior attempt, crashed before
                    # it could persist that fact. Reconcile (adopt the
                    # existing event) instead of treating this as a
                    # generic failure to retry, which would otherwise
                    # keep re-asking for the same id forever.
                    existing = await adapter.get_event(
                        access_token=access_token,
                        calendar_id=connection.external_calendar_id,
                        external_event_id=client_event_id,
                    )
                    if existing is None:
                        # The provider says the id is taken but won't
                        # show it to us (permissions, a different
                        # calendar entirely) — a genuinely unresolvable
                        # state, not one to guess through.
                        raise
                    mapping.external_event_id = client_event_id
                mapping.synced_calendar_id = connection.external_calendar_id
                mapping.sync_status = "synced"
                mapping.last_error = None
                # GitHub #69 (DF-68): attempts only ever incremented,
                # never reset — a creation plus four successful updates
                # exhausted the default budget of five permanently, so a
                # later edit/cancellation stayed pending forever and left
                # a stale external event. Reset on every success: each
                # genuinely new change gets a fresh retry budget.
                mapping.attempts = 0
            else:
                event_data = CalendarSyncService._event_data(appointment)
                await adapter.update_event(
                    access_token=access_token,
                    calendar_id=connection.external_calendar_id,
                    external_event_id=mapping.external_event_id,
                    event=event_data,
                )
                mapping.sync_status = "synced"
                mapping.last_error = None
                mapping.attempts = 0
            connection.last_synced_at = datetime.now(UTC)
            if connection.status == "error":
                connection.status = "connected"
                connection.last_error = None
        except CalendarAuthError as exc:
            mapping.sync_status = "failed"
            mapping.last_error = str(exc)[:2000]
            connection.status = "error"
            connection.last_error = mapping.last_error
        except CalendarProviderAdapterError as exc:
            mapping.sync_status = "failed"
            mapping.last_error = str(exc)[:2000]

    @staticmethod
    async def _valid_access_token(db: AsyncSession, connection: CalendarConnection, adapter) -> str:
        """Return a usable access token, refreshing it first if expired."""
        now = datetime.now(UTC)
        if connection.token_expires_at is None or connection.token_expires_at > now:
            token = decrypt_password(connection.access_token_encrypted)
            if token:
                return token

        refresh_token = decrypt_password(connection.refresh_token_encrypted)
        if not refresh_token:
            raise CalendarAuthError("no refresh token stored; reconnect required")

        result = await adapter.refresh_access_token(refresh_token=refresh_token)
        connection.access_token_encrypted = encrypt_password(result.access_token)
        connection.token_expires_at = result.expires_at
        if result.refresh_token:
            connection.refresh_token_encrypted = encrypt_password(result.refresh_token)
        await db.flush()
        return result.access_token

    @staticmethod
    def _event_data(appointment: Appointment) -> CalendarEventData:
        product_name = settings.DENTISFLOW_PRODUCT_NAME
        # GitHub #28 (DF-27): the title is commonly surfaced separately from
        # the description (shared calendars, notification previews, synced
        # devices) — never put the treatment type there. A configurable
        # privacy mode (patient name, clinic name/location, etc.) is a
        # deferred Stage C feature (see this module's own CLAUDE.md); this
        # is the minimal fix — always generic, never the appointment's own
        # treatment_type.
        summary = f"{product_name} appointment"
        description = (
            f"{product_name} appointment ({appointment.status}). "
            f"Managed by {product_name} — edits made here are not reflected back."
        )
        return CalendarEventData(
            summary=summary,
            description=description,
            start_time=appointment.start_time,
            end_time=appointment.end_time,
        )
