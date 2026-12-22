"""Authoritative WhatsApp connection-readiness mechanism.

"Fully managed WhatsApp" mandate, Phase 2. One place that answers "is this
clinic's WhatsApp actually operational" by composing independently
evidence-backed dimensions — never a single boolean, and never an
inference drawn from a signal this module doesn't actually have.

Hard rule throughout this file, from the live 2026-12-09 investigation: a
connected number, a successfully registered webhook, a positive Kapso
balance, or an HTTP 200 from Kapso's ``/messages`` endpoint must never by
themselves prove operational readiness. Kapso accepting a send only means
Meta accepted the API call — it says nothing about whether it was ever
delivered, and nothing at all about whether *this* backend's own webhook
endpoint received and correctly processed anything. The only dimensions
allowed to report ``VERIFIED`` are the ones backed by evidence this
backend observed and recorded itself:

- ``outbound_evidence`` reaching ``VERIFIED`` requires a ``delivered``/
  ``read`` status on a real ``CommunicationMessage`` row — which can only
  be set by :meth:`NotificationGateway.record_delivery_status`, which can
  only run from a staged, signature-verified ``/webhook`` delivery this
  backend actually received. So reaching ``VERIFIED`` here is already
  full, self-contained proof this backend's webhook pipeline works end to
  end for status events — not inferred, not assumed from the provider
  side.
- ``inbound_evidence`` is the same proof for patient-initiated messages
  specifically. Its absence does not gate ``operational`` on its own (a
  clinic sending one-way appointment reminders may legitimately never
  receive a reply), but it is always reported, because conflating
  "Meta/Kapso says the message was delivered and read" with "this
  specific Dentisflow deployment ever heard about it" is exactly the
  mistake this mechanism exists to prevent.

Direct Meta payment-method lookup is deliberately NOT used as a signal
anywhere in this file: the 2026-12-09 live evidence showed it reporting
"no payment method" while a Kapso-funded send succeeded moments later
with no corresponding change on Meta's side — it is simply not reliable.
``payment_eligibility`` is instead derived the same evidence-based way as
everything else: real recent send outcomes, most-recent-evidence-wins.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.notifications.gateway import _DELIVERY_FAILED_STATUS
from app.modules.notifications.models import CommunicationMessage
from app.modules.notifications.service import NotificationService

from .models import WhatsappKapsoSettings, WhatsappKapsoTemplate
from .service import KapsoService

logger = logging.getLogger(__name__)

# record_delivery_status (gateway.py) remaps an incoming webhook's
# status="failed" to the distinct terminal state _DELIVERY_FAILED_STATUS
# ("delivery_failed", GitHub #85/DF-84) so a delivery-failed message is
# never mistaken for one still eligible for resubmission. Every failure
# signal this module reads must recognize both the pre-remap literal and
# the remapped value, or a real failure silently reads as healthy.
_FAILED_STATUSES = frozenset({"failed", _DELIVERY_FAILED_STATUS})

# Evidence-freshness policy — one authoritative, documented table, never a
# single constant silently reused for every dimension regardless of how
# fast that specific kind of evidence can actually go stale. Each entry's
# window is a deliberate choice, not an arbitrary shared default:
#
# - outbound_evidence / payment_eligibility / provider_availability: 7
#   days. These track live delivery and billing health, which can change
#   within hours — a funding lapse, an account restriction, a transient
#   outage. Matches the existing B24 integration-health convention
#   (NotificationService.HEALTH_WINDOW_DAYS) deliberately, so this
#   doesn't introduce a second, divergent notion of "recent" over the
#   same underlying communication_messages data.
# - inbound_evidence: 30 days. A one-way-reminder clinic may legitimately
#   go weeks between patient-initiated replies without anything being
#   wrong — low inbound volume is not the same signal as low outbound
#   health. This window only affects the reported `stale` flag; absence
#   of inbound evidence already never gates `operational` (see _rollup).
# - templates: 90 days. Meta template approval does not time-decay —
#   once approved, a template stays approved indefinitely absent an
#   explicit policy-violation event (which arrives as its own signal,
#   never a silent expiry) — so a short window would mislabel a
#   long-stable, simply-unsynced-recently template as "stale" for no
#   real reason. 90 days is a "re-sync at some point" nudge, not a claim
#   that anything is actually wrong before then.
#
# Historical successful delivery must never substitute for *current*
# provider health or funding eligibility: this table is what keeps those
# two specifically on the tightest (7-day) window, matched to how fast a
# funding/provider problem can actually develop — never widened to borrow
# templates' or inbound's more lenient window.
EVIDENCE_FRESHNESS_DAYS: dict[str, int] = {
    "outbound_evidence": NotificationService.HEALTH_WINDOW_DAYS,
    "payment_eligibility": NotificationService.HEALTH_WINDOW_DAYS,
    "provider_availability": NotificationService.HEALTH_WINDOW_DAYS,
    "inbound_evidence": 30,
    "templates": 90,
}

# How many of the most recent outbound rows to pull before classifying —
# bounded by count, not by a time window, so "what's the most recent
# evidence" is never hidden behind an arbitrary cutoff; staleness is
# assessed separately, from that evidence's own age.
_RECENT_OUTBOUND_SAMPLE = 20

# The one Meta error code this investigation has live, confirmed evidence
# for (2026-12-09): a billable template send was rejected with 131042,
# then a later send with the same template/number succeeded with no
# corresponding change in Meta's own reported payment-method status. That
# is exactly why this is the ONLY code treated as a funding/eligibility
# signal, and only ever through the most-recent-evidence-wins rule below —
# never a permanent flag once seen. Extend this tuple only from a
# similarly confirmed, documented Meta error code — never guessed, and
# never a broader pattern match on error text in general.
_KNOWN_PAYMENT_ELIGIBILITY_ERROR_CODES = ("131042",)

# client.py's own ``_post``/``_get`` format every transport-level failure
# (DNS, TCP, timeout — Kapso never answered at all) with exactly this
# literal prefix, distinct from ``"Kapso returned HTTP ..."`` (Kapso DID
# answer, just rejected the content/account). Matching it is matching our
# own code's own error-formatting convention, not guessing at an external
# API's wire format — it only ever goes stale if client.py's own prefix
# changes, in the same file this would need updating alongside.
_TRANSPORT_ERROR_PREFIX = "HTTP error talking to Kapso"


class ReadinessState(StrEnum):
    """Every dimension below reports exactly one of these — never a bare
    boolean, and ``VERIFIED``/``BLOCKED`` are always evidence-backed
    claims carrying a timestamp, never inferred from configuration alone.
    """

    CONFIGURED = "configured"  # structurally set up; no outcome evidence yet
    VERIFIED = "verified"  # confirmed working by real, specific evidence
    DEGRADED = "degraded"  # working evidence exists but is mixed, partial, or stale
    BLOCKED = "blocked"  # the most recent signal is a known, provider-reported hard block
    UNKNOWN = "unknown"  # no supported signal exists, or no evidence either way
    NOT_APPLICABLE = "not_applicable"  # this dimension doesn't apply to this clinic's setup


@dataclass(frozen=True)
class DimensionStatus:
    state: ReadinessState
    detail: str
    evidence_at: datetime | None = None
    stale: bool = False


@dataclass(frozen=True)
class WhatsappReadiness:
    clinic_id: UUID
    connection: DimensionStatus
    ownership: DimensionStatus
    webhook_registration: DimensionStatus
    outbound_evidence: DimensionStatus
    inbound_evidence: DimensionStatus
    payment_eligibility: DimensionStatus
    templates: DimensionStatus
    provider_availability: DimensionStatus
    funding_configuration: DimensionStatus
    display_name: DimensionStatus
    organization_quota: DimensionStatus
    event_processing_health: DimensionStatus
    operational: bool
    operational_detail: str


# --------------------------------------------------------------------------- #
# Organization-quota integration contract. Clean seam for the dedicated
# whatsapp-platform-admin worktree's own quota enforcement — no quota logic
# lives here, and this module never implements a temporary/competing one.
# Mirrors notifications.channels.registry.ChannelRegistry's shape exactly
# (idempotent register, safe default when nothing has registered).
# --------------------------------------------------------------------------- #


class OrganizationQuotaEligibilityProvider(Protocol):
    async def check(
        self, db: AsyncSession, organization_id: UUID, credential_mode: str
    ) -> DimensionStatus: ...


class _UnavailableQuotaProvider:
    """Safe default when nothing has registered a real provider.

    ``not_applicable`` must never be read as "this organization is
    within its allowance" — it means no enforcement mechanism exists to
    check at all. That distinction must not be silent: the first call in
    this process logs a warning so an operator can find out this
    deployment has no quota enforcement wired in (expected pre-worktree,
    but a loud, observable fact — not a quiet default that could be
    mistaken for a verified "no problem")."""

    _warned = False

    async def check(
        self, db: AsyncSession, organization_id: UUID, credential_mode: str
    ) -> DimensionStatus:
        if not _UnavailableQuotaProvider._warned:
            logger.warning(
                "whatsapp_kapso: no organization-quota provider is registered — "
                "organization_quota will report 'not_applicable' for every clinic "
                "until whatsapp-platform-admin's quota work registers one via "
                "organization_quota_provider_registry.register(). This is NOT a "
                "confirmation that any organization is within its allowance."
            )
            _UnavailableQuotaProvider._warned = True
        return DimensionStatus(
            state=ReadinessState.NOT_APPLICABLE,
            detail=(
                "Organization-level WhatsApp quota enforcement is not yet "
                "available on this deployment — owned by the dedicated "
                "whatsapp-platform-admin work, not implemented here. This is not "
                "a confirmation that this organization is within any allowance."
            ),
        )


class _QuotaProviderRegistry:
    def __init__(self) -> None:
        self._provider: OrganizationQuotaEligibilityProvider = _UnavailableQuotaProvider()

    def register(self, provider: OrganizationQuotaEligibilityProvider) -> None:
        self._provider = provider

    def reset_to_default(self) -> None:
        self._provider = _UnavailableQuotaProvider()

    @property
    def provider(self) -> OrganizationQuotaEligibilityProvider:
        return self._provider


organization_quota_provider_registry = _QuotaProviderRegistry()


def _is_stale(evidence_at: datetime | None, dimension: str) -> bool:
    if evidence_at is None:
        return False
    window_days = EVIDENCE_FRESHNESS_DAYS[dimension]
    return evidence_at < datetime.now(UTC) - timedelta(days=window_days)


def _ts(message: CommunicationMessage) -> datetime:
    """The authoritative ordering timestamp for 'when did this backend
    learn this outcome' — keyed off the message's CURRENT status, never
    a blind newest-of-all-four-columns fallback. A message first ``sent``
    (``sent_at`` set) that only later ``failed`` via an async webhook
    must be ordered by its failure time (``updated_at`` — the only column
    ``record_delivery_status``'s ``failed`` branch actually touches),
    never by its now-superseded ``sent_at``. Picking ``sent_at`` there
    would misorder a genuinely later failure as older evidence than it
    is — exactly the out-of-order mistake this module's whole
    most-recent-evidence-wins precedence rule exists to avoid.
    """
    if message.status == "read":
        return message.read_at or message.delivered_at or message.sent_at or message.updated_at
    if message.status == "delivered":
        return message.delivered_at or message.sent_at or message.updated_at
    if message.status == "sent":
        return message.sent_at or message.updated_at
    return message.updated_at


def _connection_status(settings: WhatsappKapsoSettings | None) -> DimensionStatus:
    if settings is None or settings.credential_mode == "unconfigured":
        return DimensionStatus(
            ReadinessState.UNKNOWN, "WhatsApp has not been connected for this clinic yet."
        )
    if settings.credential_mode == "self_managed":
        # Deliberately NOT keyed off connection_status here: that field is
        # only reliably maintained for centrally-managed rows (exclusively
        # written by the platform webhook handlers). A self-managed row's
        # own phone_number_id is the one thing every write path — the
        # fixed upsert_settings, a test fixture, an admin script — always
        # sets consistently, so it's the robust signal, not a proxy for one.
        if settings.phone_number_id:
            # Phase 7 fix: never fall back to the raw Meta phone_number_id
            # in human-facing text — the same exposure principle already
            # documented and honored by _ownership_status below (never
            # embeds the raw kapso_customer_id either). A row genuinely
            # missing display_phone_number says so generically instead.
            return DimensionStatus(
                ReadinessState.CONFIGURED,
                f"Number {settings.display_phone_number or '(display number not set)'} is "
                "connected (self-managed).",
                evidence_at=settings.updated_at,
            )
        return DimensionStatus(
            ReadinessState.UNKNOWN,
            "Self-managed credentials are set but no phone number is connected yet.",
        )
    if settings.connection_status == "connected" and settings.phone_number_id:
        return DimensionStatus(
            ReadinessState.CONFIGURED,
            f"Number {settings.display_phone_number or '(display number not set)'} is "
            "registered as connected.",
            evidence_at=settings.updated_at,
        )
    if settings.connection_status == "pending":
        return DimensionStatus(
            ReadinessState.CONFIGURED,
            "Onboarding started; waiting for the clinic to finish connecting a number "
            "on Kapso's hosted setup page.",
            evidence_at=settings.updated_at,
        )
    if settings.connection_status == "error":
        return DimensionStatus(
            ReadinessState.BLOCKED,
            "Kapso/Meta reported an account-level problem (restricted or disabled).",
            evidence_at=settings.updated_at,
        )
    if settings.connection_status == "disconnected":
        return DimensionStatus(
            ReadinessState.NOT_APPLICABLE,
            "This clinic's number was disconnected.",
            evidence_at=settings.updated_at,
        )
    return DimensionStatus(ReadinessState.UNKNOWN, "Connection status is not recognized.")


def _ownership_status(settings: WhatsappKapsoSettings | None) -> DimensionStatus:
    if settings is None:
        return DimensionStatus(
            ReadinessState.UNKNOWN, "No WhatsApp connection exists for this clinic."
        )
    mode = settings.credential_mode
    if mode == "self_managed":
        return DimensionStatus(
            ReadinessState.CONFIGURED, "Clinic owns and manages its own Kapso account."
        )
    if mode == "centrally_managed":
        # Not embedding the raw kapso_customer_id: /settings deliberately
        # only ever exposes a boolean (has_kapso_customer) for this same
        # reason — keep this endpoint's exposure no wider than that one.
        return DimensionStatus(
            ReadinessState.CONFIGURED,
            "Onboarded under Dentisflow's central Kapso account.",
        )
    return DimensionStatus(
        ReadinessState.UNKNOWN, "No Kapso customer or self-managed credentials configured."
    )


def _webhook_registration_status(settings: WhatsappKapsoSettings | None) -> DimensionStatus:
    if settings is None or not settings.phone_number_id:
        return DimensionStatus(
            ReadinessState.UNKNOWN,
            "No phone number connected yet; nothing to register a webhook for.",
        )
    if settings.credential_mode == "self_managed":
        # Same reasoning as _connection_status: phone_number_id, not the
        # connection_status text field, is the reliable self-managed
        # signal across every write path.
        if settings.phone_number_id:
            return DimensionStatus(
                ReadinessState.CONFIGURED,
                "Self-managed clinic — this clinic configures its own webhook directly on "
                "Kapso's dashboard; this only confirms this backend's own settings "
                "(phone number + credentials) are complete, not that the clinic's webhook "
                "configuration on Kapso is correct.",
                evidence_at=settings.updated_at,
            )
        return DimensionStatus(
            ReadinessState.UNKNOWN, "Self-managed clinic connection is not yet complete."
        )
    # centrally_managed: Dentisflow registers the webhook automatically
    # (_on_phone_number_created), so 'connected' here is a stronger claim
    # than the self-managed case above.
    if settings.connection_status == "connected":
        return DimensionStatus(
            ReadinessState.CONFIGURED,
            "The number-scoped message webhook was automatically registered with Kapso "
            "during central onboarding.",
            evidence_at=settings.updated_at,
        )
    return DimensionStatus(
        ReadinessState.DEGRADED,
        "A phone number is connected but its message-webhook registration is not confirmed.",
        evidence_at=settings.updated_at,
    )


async def _recent_outbound_rows(db: AsyncSession, clinic_id: UUID) -> list[CommunicationMessage]:
    return list(
        (
            await db.execute(
                select(CommunicationMessage)
                .where(
                    CommunicationMessage.clinic_id == clinic_id,
                    CommunicationMessage.channel == "whatsapp",
                    CommunicationMessage.direction == "outbound",
                )
                .order_by(CommunicationMessage.created_at.desc())
                .limit(_RECENT_OUTBOUND_SAMPLE)
            )
        )
        .scalars()
        .all()
    )


def _outbound_and_payment_status(
    rows: list[CommunicationMessage],
) -> tuple[DimensionStatus, DimensionStatus]:
    if not rows:
        no_evidence = DimensionStatus(
            ReadinessState.UNKNOWN,
            "No outbound WhatsApp messages have been sent yet for this clinic.",
        )
        return no_evidence, no_evidence

    delivered_like = [m for m in rows if m.status in ("delivered", "read")]
    sent_only = [m for m in rows if m.status == "sent"]
    failed = [m for m in rows if m.status in _FAILED_STATUSES]

    latest_delivered = max(delivered_like, key=_ts, default=None)
    latest_sent_only = max(sent_only, key=_ts, default=None)
    latest_failed = max(failed, key=_ts, default=None)

    best_positive = latest_delivered or latest_sent_only
    if best_positive is not None and (
        latest_failed is None or _ts(best_positive) >= _ts(latest_failed)
    ):
        if latest_delivered is not None:
            ev_at = _ts(latest_delivered)
            outbound = DimensionStatus(
                ReadinessState.VERIFIED,
                f"Most recent outbound message reached status '{latest_delivered.status}' "
                "— a real provider delivery/read confirmation this backend received and "
                "recorded via its own webhook, not just provider acceptance.",
                evidence_at=ev_at,
                stale=_is_stale(ev_at, "outbound_evidence"),
            )
        else:
            ev_at = _ts(latest_sent_only)
            outbound = DimensionStatus(
                ReadinessState.CONFIGURED,
                "Most recent outbound message was accepted by the provider (HTTP 200) but "
                "no delivery/read confirmation has been recorded — acceptance alone does "
                "not prove the message reached the patient or that this backend's webhook "
                "received a status update for it.",
                evidence_at=ev_at,
                stale=_is_stale(ev_at, "outbound_evidence"),
            )
    elif latest_failed is not None:
        ev_at = _ts(latest_failed)
        # Deliberately not embedding the raw provider error_message here:
        # it can carry provider-echoed request content, and this endpoint
        # is reachable under whatsapp_kapso.settings.read, which is not
        # necessarily held alongside notifications.logs.read — the
        # permission the raw text is already correctly gated behind.
        # Point there instead of duplicating the exposure under a
        # different permission surface.
        logger.debug(
            "whatsapp readiness: most recent outbound attempt failed (clinic %s): %s",
            latest_failed.clinic_id,
            latest_failed.error_message,
        )
        outbound = DimensionStatus(
            ReadinessState.DEGRADED,
            "Most recent outbound attempt failed. See this clinic's notification logs "
            "for the provider's error detail.",
            evidence_at=ev_at,
            stale=_is_stale(ev_at, "outbound_evidence"),
        )
    else:
        outbound = DimensionStatus(ReadinessState.UNKNOWN, "No conclusive outbound evidence.")

    billing_failures = [
        m
        for m in failed
        if m.error_message
        and any(code in m.error_message for code in _KNOWN_PAYMENT_ELIGIBILITY_ERROR_CODES)
    ]
    latest_billing_failure = max(billing_failures, key=_ts, default=None)
    newer_success = latest_delivered or latest_sent_only
    if latest_billing_failure is not None and (
        newer_success is None or _ts(latest_billing_failure) > _ts(newer_success)
    ):
        payment = DimensionStatus(
            ReadinessState.BLOCKED,
            "The most recent outbound attempt was rejected with a Meta billing/"
            "payment-eligibility error (code 131042) and no later successful send has "
            "superseded it.",
            evidence_at=_ts(latest_billing_failure),
        )
    elif latest_delivered is not None:
        payment = DimensionStatus(
            ReadinessState.VERIFIED,
            "A billable template message was delivered — Meta accepted and billed it, "
            "confirmed more recently than any known billing/eligibility rejection.",
            evidence_at=_ts(latest_delivered),
            stale=_is_stale(_ts(latest_delivered), "payment_eligibility"),
        )
    elif latest_sent_only is not None:
        payment = DimensionStatus(
            ReadinessState.UNKNOWN,
            "A message was accepted by the provider but no delivery confirmation exists "
            "yet to assess billing eligibility either way.",
            evidence_at=_ts(latest_sent_only),
        )
    else:
        payment = DimensionStatus(
            ReadinessState.UNKNOWN,
            "No outbound evidence to assess payment/funding eligibility from. Direct Meta "
            "payment-method lookup is known to be unreliable (2026-12-09 live evidence) "
            "and is deliberately not used as a signal here.",
        )

    return outbound, payment


def _provider_availability_status(rows: list[CommunicationMessage]) -> DimensionStatus:
    transport_failures = [
        m
        for m in rows
        if m.status in _FAILED_STATUSES
        and m.error_message
        and m.error_message.startswith(_TRANSPORT_ERROR_PREFIX)
    ]
    if not transport_failures:
        if rows:
            return DimensionStatus(
                ReadinessState.VERIFIED,
                "No transport-level failures contacting Kapso among recent outbound attempts.",
            )
        return DimensionStatus(
            ReadinessState.UNKNOWN,
            "No recent outbound activity to assess provider availability from.",
        )
    latest = max(transport_failures, key=lambda m: m.updated_at)
    return DimensionStatus(
        ReadinessState.DEGRADED,
        "A recent attempt to reach Kapso failed at the transport level (network/"
        "connectivity) rather than a message- or account-specific rejection.",
        evidence_at=latest.updated_at,
        stale=_is_stale(latest.updated_at, "provider_availability"),
    )


async def _inbound_evidence_status(db: AsyncSession, clinic_id: UUID) -> DimensionStatus:
    received_at = await db.scalar(
        select(CommunicationMessage.created_at)
        .where(
            CommunicationMessage.clinic_id == clinic_id,
            CommunicationMessage.channel == "whatsapp",
            CommunicationMessage.direction == "inbound",
        )
        .order_by(CommunicationMessage.created_at.desc())
        .limit(1)
    )
    if received_at is None:
        return DimensionStatus(
            ReadinessState.UNKNOWN,
            "No inbound WhatsApp message has ever been received and processed end-to-end "
            "by this backend for this clinic. A successful Meta/Kapso-side send does not "
            "establish this — only a real, processed inbound delivery does.",
        )
    return DimensionStatus(
        ReadinessState.VERIFIED,
        "A real inbound WhatsApp message was received and processed end-to-end by this "
        "backend's own webhook.",
        evidence_at=received_at,
        stale=_is_stale(received_at, "inbound_evidence"),
    )


async def _templates_status(db: AsyncSession, clinic_id: UUID) -> DimensionStatus:
    rows = (
        await db.execute(
            select(WhatsappKapsoTemplate.status, WhatsappKapsoTemplate.synced_at).where(
                WhatsappKapsoTemplate.clinic_id == clinic_id
            )
        )
    ).all()
    if not rows:
        return DimensionStatus(
            ReadinessState.UNKNOWN, "No templates have been synced from Meta yet."
        )
    approved = [r for r in rows if r.status == "approved"]
    synced_at = max((r.synced_at for r in rows if r.synced_at), default=None)
    if approved:
        return DimensionStatus(
            ReadinessState.VERIFIED,
            f"{len(approved)} of {len(rows)} synced templates are approved.",
            evidence_at=synced_at,
            stale=_is_stale(synced_at, "templates"),
        )
    return DimensionStatus(
        ReadinessState.BLOCKED,
        "Templates are synced but none are approved yet — proactive messaging needs at "
        "least one approved template.",
        evidence_at=synced_at,
        stale=_is_stale(synced_at, "templates"),
    )


def _event_processing_health_status(counts: dict[str, int]) -> DimensionStatus:
    """Phase 6 (monitoring): surfaces permanently-failed staged webhook
    rows (dead-lettered past ``max_attempts``) for this clinic.

    Deliberately NOT a blocker for ``operational`` (see ``_rollup``): one
    dead-lettered inbound message among a healthy stream of others
    doesn't mean the integration is down, and a dead-lettered
    ``phone_number.created`` platform event only matters for a clinic
    that isn't already connected — the ``connection``/``webhook_
    registration`` dimensions already independently reflect that case.
    This dimension exists purely so a stuck/failed row is visible
    *before* a human has to go digging in the database to find it.
    """
    dead_inbound = counts.get("dead_lettered_inbound_events", 0)
    dead_platform = counts.get("dead_lettered_platform_events", 0)
    if dead_inbound == 0 and dead_platform == 0:
        return DimensionStatus(
            ReadinessState.VERIFIED,
            "No permanently-failed webhook events are on record for this clinic.",
        )
    parts = []
    if dead_platform:
        parts.append(
            f"{dead_platform} onboarding/account platform event(s) permanently failed "
            "processing after exhausting all retries"
        )
    if dead_inbound:
        parts.append(
            f"{dead_inbound} inbound message event(s) permanently failed processing "
            "after exhausting all retries"
        )
    return DimensionStatus(
        ReadinessState.BLOCKED,
        "; ".join(parts) + " — needs operator investigation (not auto-retried).",
    )


def _funding_configuration_status() -> DimensionStatus:
    return DimensionStatus(
        ReadinessState.UNKNOWN,
        "Kapso does not expose a supported, confirmed API signal for funding "
        "configuration to an API-key holder as of this investigation (2026-12-09). "
        "Deliberately not inferred from anything else — see payment_eligibility for the "
        "evidence-based signal that actually matters operationally.",
    )


def _display_name_status() -> DimensionStatus:
    return DimensionStatus(
        ReadinessState.UNKNOWN,
        "No supported provider signal exists for display-name approval or "
        "messaging-limit tier in this investigation. Not inferred from message outcomes.",
    )


def _rollup(
    *,
    connection: DimensionStatus,
    webhook_registration: DimensionStatus,
    outbound_evidence: DimensionStatus,
    payment_eligibility: DimensionStatus,
    templates: DimensionStatus,
    provider_availability: DimensionStatus,
    organization_quota: DimensionStatus,
) -> tuple[bool, str]:
    """``inbound_evidence`` is deliberately NOT a blocker here: a clinic
    sending one-way reminders may legitimately never receive a reply.
    ``outbound_evidence`` reaching VERIFIED already requires a real
    delivered/read status this backend's own webhook recorded, which is
    already complete, self-contained proof the webhook pipeline works —
    this is not a weaker substitute for inbound proof, it is proof of the
    same pipeline from the other direction.
    """
    blockers: list[str] = []
    if connection.state not in (ReadinessState.CONFIGURED, ReadinessState.VERIFIED):
        blockers.append(f"connection: {connection.state.value}")
    if webhook_registration.state not in (ReadinessState.CONFIGURED, ReadinessState.VERIFIED):
        blockers.append(f"webhook_registration: {webhook_registration.state.value}")
    if outbound_evidence.state != ReadinessState.VERIFIED:
        blockers.append(
            f"outbound_evidence: {outbound_evidence.state.value} "
            "(provider acceptance alone is not enough)"
        )
    if payment_eligibility.state == ReadinessState.BLOCKED:
        blockers.append("payment_eligibility: blocked")
    if templates.state == ReadinessState.BLOCKED:
        blockers.append("templates: no approved template")
    if provider_availability.state == ReadinessState.BLOCKED:
        blockers.append("provider_availability: blocked")
    if organization_quota.state == ReadinessState.BLOCKED:
        blockers.append("organization_quota: exhausted")

    if blockers:
        return False, "Not operational — " + "; ".join(blockers)
    return (
        True,
        "Operational: real outbound delivery is confirmed by this backend's own recorded "
        "evidence, with no known blocking condition.",
    )


class DoctorFacingStatus(StrEnum):
    """ "Fully managed WhatsApp" mandate, Phase 7. A deliberately small,
    doctor-safe vocabulary derived from :class:`WhatsappReadiness` and
    :class:`WhatsappKapsoSettings` — never a second, independently
    computed notion of connection health. Every internal/provider-side
    problem this derivation can see (payment, templates, provider
    transport, dead-lettered events, account restrictions) maps to
    ``LIMITED`` or ``TEMPORARILY_UNAVAILABLE``, never to an instruction
    aimed at the clinic — see router.py's own docstring on why a doctor
    is never told to add a payment card, fix a webhook, buy credits, or
    repair a template mapping. ``ACTION_REQUIRED`` is reserved for the
    one case that genuinely needs the clinic to act: a hosted
    authorization session that expired before they finished it.
    """

    NOT_CONNECTED = "not_connected"
    AWAITING_AUTHORIZATION = "awaiting_authorization"
    ACTION_REQUIRED = "action_required"
    PROCESSING_ISSUE = "processing_issue"
    CONNECTED_PREPARING = "connected_preparing"
    OPERATIONAL = "operational"
    LIMITED = "limited"
    TEMPORARILY_UNAVAILABLE = "temporarily_unavailable"
    DISCONNECTED = "disconnected"


def derive_doctor_facing_status(
    readiness: WhatsappReadiness, settings: WhatsappKapsoSettings | None
) -> DoctorFacingStatus:
    if settings is None or settings.credential_mode == "unconfigured":
        return DoctorFacingStatus.NOT_CONNECTED

    if settings.credential_mode == "self_managed":
        # Self-managed is the legacy, clinic-owns-its-own-Kapso-account
        # path — it has no onboarding lifecycle of its own to reflect
        # (no setup link, no platform webhook), so it only ever reports
        # the two states a number can meaningfully be in once configured.
        if not settings.phone_number_id:
            return DoctorFacingStatus.NOT_CONNECTED
        return (
            DoctorFacingStatus.OPERATIONAL if readiness.operational else DoctorFacingStatus.LIMITED
        )

    status = settings.connection_status
    if status == "pending":
        if readiness.event_processing_health.state == ReadinessState.BLOCKED:
            # A platform event (e.g. the completion webhook itself)
            # permanently failed processing on our side — this is never
            # the clinic's fault and never something they can fix.
            return DoctorFacingStatus.PROCESSING_ISSUE
        if settings.setup_link_expires_at is not None and settings.setup_link_expires_at < (
            datetime.now(UTC)
        ):
            return DoctorFacingStatus.ACTION_REQUIRED
        return DoctorFacingStatus.AWAITING_AUTHORIZATION

    if status == "connected":
        if readiness.operational:
            return DoctorFacingStatus.OPERATIONAL
        if (
            readiness.provider_availability.state == ReadinessState.DEGRADED
            or readiness.event_processing_health.state == ReadinessState.BLOCKED
            or readiness.webhook_registration.state == ReadinessState.DEGRADED
        ):
            # Phase 7 final-acceptance audit (2026-12-10): an unconfirmed
            # webhook registration is an internal/provider-side problem
            # (section J forbids ever telling a doctor to "configure a
            # webhook") — without this branch it fell through to the
            # catch-all CONNECTED_PREPARING below, which misleadingly
            # reads as "just needs a few more minutes" for a condition
            # that may never resolve on its own.
            return DoctorFacingStatus.TEMPORARILY_UNAVAILABLE
        if (
            readiness.templates.state == ReadinessState.BLOCKED
            or readiness.payment_eligibility.state == ReadinessState.BLOCKED
        ):
            return DoctorFacingStatus.LIMITED
        return DoctorFacingStatus.CONNECTED_PREPARING

    if status == "error":
        # An account-level Kapso/Meta restriction — internal/provider
        # side by construction; never framed as something the clinic
        # must act on.
        return DoctorFacingStatus.TEMPORARILY_UNAVAILABLE

    if status == "disconnected":
        return DoctorFacingStatus.DISCONNECTED

    return DoctorFacingStatus.NOT_CONNECTED


async def get_readiness(
    db: AsyncSession, clinic_id: UUID, organization_id: UUID | None
) -> WhatsappReadiness:
    settings = await KapsoService.get_settings(db, clinic_id)
    rows = await _recent_outbound_rows(db, clinic_id)

    connection = _connection_status(settings)
    ownership = _ownership_status(settings)
    webhook_registration = _webhook_registration_status(settings)
    outbound_evidence, payment_eligibility = _outbound_and_payment_status(rows)
    inbound_evidence = await _inbound_evidence_status(db, clinic_id)
    templates = await _templates_status(db, clinic_id)
    provider_availability = _provider_availability_status(rows)
    funding_configuration = _funding_configuration_status()
    display_name = _display_name_status()
    dead_letter_counts = await KapsoService.count_dead_lettered_events(db, clinic_id)
    event_processing_health = _event_processing_health_status(dead_letter_counts)

    if organization_id is not None:
        credential_mode = settings.credential_mode if settings is not None else "unconfigured"
        organization_quota = await organization_quota_provider_registry.provider.check(
            db, organization_id, credential_mode
        )
    else:
        organization_quota = DimensionStatus(
            ReadinessState.NOT_APPLICABLE, "No organization context available."
        )

    operational, operational_detail = _rollup(
        connection=connection,
        webhook_registration=webhook_registration,
        outbound_evidence=outbound_evidence,
        payment_eligibility=payment_eligibility,
        templates=templates,
        provider_availability=provider_availability,
        organization_quota=organization_quota,
    )

    return WhatsappReadiness(
        clinic_id=clinic_id,
        connection=connection,
        ownership=ownership,
        webhook_registration=webhook_registration,
        outbound_evidence=outbound_evidence,
        inbound_evidence=inbound_evidence,
        payment_eligibility=payment_eligibility,
        templates=templates,
        provider_availability=provider_availability,
        funding_configuration=funding_configuration,
        display_name=display_name,
        organization_quota=organization_quota,
        event_processing_health=event_processing_health,
        operational=operational,
        operational_detail=operational_detail,
    )
