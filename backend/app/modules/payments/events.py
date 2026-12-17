"""Event handlers consumed by the payments module.

Earned entries are keyed on ``(treatment_id, source_session_id)``:

- ``odontogram.treatment.performed`` and the legacy
  ``treatment_plan.treatment_completed`` handler still upsert with
  ``source_session_id = NULL`` (single-session semantics).
- ``treatment_plan.item_session_completed`` upserts one row per
  session — multi-session treatments thus produce N rows whose
  amounts add up to the treatment price.

Idempotency: the composite unique constraint dedupes session rows and
the partial index ``uq_earned_treatment_null_session`` dedupes the
NULL-session row (plain unique constraints treat NULLs as distinct).

Exclusivity between the two paths is the *publishers'* responsibility,
not reconciled here: when treatment_plan finalizes a sessioned item it
calls ``perform(publish_price=False)`` so the performed event carries
``unit_price: None`` (skipped below); when the odontogram performs
first, treatment_plan cancels the item's pending sessions so session
events can never fire on top of the NULL row.

Both handlers are **transactional** (ADR 0019): revenue is booked in the
same transaction as the treatment that earned it. On their own session they
committed independently, so a request that failed after the publish left an
earned entry for a treatment that never existed — and ``treatment_id``
carries no FK to stop it (issue #183).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from .models import PatientEarnedEntry

logger = logging.getLogger(__name__)


def _parse_uuid(value: Any) -> UUID | None:
    if value is None:
        return None
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except (ValueError, TypeError):
        return None


def _parse_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


def _parse_amount(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


async def _sum_existing_earned(db: AsyncSession, treatment_id: UUID) -> Decimal:
    result = await db.execute(
        select(func.coalesce(func.sum(PatientEarnedEntry.amount), 0)).where(
            PatientEarnedEntry.treatment_id == treatment_id
        )
    )
    return Decimal(result.scalar_one())


async def _upsert_earned_entry(
    data: dict[str, Any],
    source_event: str,
    *,
    db: AsyncSession,
    source_session_id: UUID | None = None,
    amount_override: Any = None,
    description: str | None = None,
    performed_at_override: Any = None,
) -> None:
    clinic_id = _parse_uuid(data.get("clinic_id"))
    patient_id = _parse_uuid(data.get("patient_id"))
    treatment_id = _parse_uuid(data.get("treatment_id"))
    performed_at = _parse_datetime(
        performed_at_override
        if performed_at_override is not None
        else (data.get("performed_at") or data.get("occurred_at"))
    )
    if amount_override is not None:
        amount = _parse_amount(amount_override)
    else:
        amount = _parse_amount(data.get("unit_price") or data.get("price_snapshot"))

    if not (clinic_id and patient_id and treatment_id and performed_at):
        logger.debug(
            "%s: missing required fields, skipping earned upsert (data=%s)",
            source_event,
            data,
        )
        return
    if amount is None:
        logger.info(
            "%s: no amount in payload, skipping (treatment_id=%s)",
            source_event,
            treatment_id,
        )
        return

    catalog_item_id = _parse_uuid(data.get("catalog_item_id"))
    professional_id = _parse_uuid(data.get("performed_by") or data.get("professional_id"))
    # DIR-01 (financial architecture program F3): the tax rate frozen at
    # the moment this treatment was created/priced (odontogram's
    # `Treatment.vat_rate_snapshot`), carried through so a later direct
    # invoice-from-this-entry link preserves the rate that actually
    # applied. `None` (no `vat_rate` in the payload — e.g. a
    # session-keyed entry, which doesn't carry one yet) means the
    # eventual invoice line falls back to 0%, the same convention a
    # manual line with no VAT info already uses today — not a new risk.
    vat_rate = _parse_amount(data.get("vat_rate"))

    stmt = (
        pg_insert(PatientEarnedEntry)
        .values(
            clinic_id=clinic_id,
            patient_id=patient_id,
            treatment_id=treatment_id,
            catalog_item_id=catalog_item_id,
            source_session_id=source_session_id,
            description=description,
            amount=amount,
            vat_rate=vat_rate,
            performed_at=performed_at,
            professional_id=professional_id,
            source_event=source_event,
        )
        # Bare form: swallows conflicts on the composite constraint
        # AND the partial NULL-session index alike.
        .on_conflict_do_nothing()
    )
    await db.execute(stmt)


async def on_treatment_performed(data: dict[str, Any], *, db: AsyncSession) -> None:
    """Handler for ``odontogram.treatment.performed`` (single-session row).

    FIN-16: a direct completion can land after one or more of the same
    treatment's sessions already booked their own share (item still
    ``pending`` until every session is terminal — a direct perform can
    fire while 2 of 3 are already completed, force-completing the item
    and cancelling the rest). The old behavior re-booked the *full*
    ``unit_price`` on top of what sessions already booked. Books only
    the remainder still owed against ``price_snapshot`` — never
    re-booking what's already there, and never going negative.

    Concurrency: the read below is safe against a genuinely concurrent
    session-completion for the same treatment because the *publisher*
    of this event already serializes against it — ``treatment_plan``'s
    own ``on_treatment_performed`` (events.py) and ``complete_session``
    (service.py) both row-lock the exact same ``PlannedTreatmentItem``
    before either can proceed, so one request's full completion chain
    (status change through this earned-ledger write) always finishes
    before the other's begins. This module declares no lock of its own
    for the same key — one authoritative serialization mechanism, not
    two that could drift out of sync.
    """
    treatment_id = _parse_uuid(data.get("treatment_id"))
    total = _parse_amount(data.get("unit_price") or data.get("price_snapshot"))
    if treatment_id is not None and total is not None:
        already_booked = await _sum_existing_earned(db, treatment_id)
        remaining = total - already_booked
        if remaining <= 0:
            logger.info(
                "odontogram.treatment.performed: treatment %s already fully recognized "
                "(%s already booked against %s total) — skipping",
                treatment_id,
                already_booked,
                total,
            )
            return
        await _upsert_earned_entry(
            data,
            source_event="odontogram.treatment.performed",
            db=db,
            amount_override=remaining,
        )
        return
    # unit_price is None (publish_price=False — sessions already booked
    # this treatment's money) or treatment_id is malformed: fall through
    # to the original no-op/skip behavior unchanged.
    await _upsert_earned_entry(data, source_event="odontogram.treatment.performed", db=db)


async def on_session_completed(data: dict[str, Any], *, db: AsyncSession) -> None:
    """Handler for ``treatment_plan.item_session_completed``.

    Books a per-session earned row keyed on ``(treatment_id,
    source_session_id)``. Treatments without a session_id (legacy single
    completion through ``odontogram.treatment.performed``) live on a
    separate row whose ``source_session_id`` is NULL.

    FIN-16: this handler's own amount is always the session's fixed,
    pre-determined share, never adjusted — nothing here needs to read
    other earned rows. Concurrency safety against a racing direct
    completion for the same treatment comes from the publisher side,
    same as ``on_treatment_performed`` above: ``treatment_plan``'s
    ``complete_session`` row-locks the ``PlannedTreatmentItem`` before
    firing this event, so it can never interleave with that module's own
    ``on_treatment_performed`` handler for the same treatment.
    """
    session_id = _parse_uuid(data.get("session_id"))
    description = data.get("label")
    await _upsert_earned_entry(
        data,
        source_event="treatment_plan.item_session_completed",
        db=db,
        source_session_id=session_id,
        amount_override=data.get("amount"),
        description=description if isinstance(description, str) else None,
        performed_at_override=data.get("occurred_at"),
    )


async def on_treatment_reversed(data: dict[str, Any], *, db: AsyncSession) -> None:
    """Handler for ``odontogram.treatment.reversed`` (FIN-13, financial
    architecture program F3/§4).

    A treatment has exactly one earned entry when it was completed
    directly (``source_session_id IS NULL``), but a staged/plan-linked
    treatment completed via session-by-session billing has one entry
    *per completed session* instead (``source_session_id`` set, one
    row per session — see this module's own docstring above). A
    reversal must compensate *every* un-reversed entry for the
    treatment, not just the direct-completion shape — leaving the
    others untouched would mark the treatment "reversed" while its
    actual booked revenue (and any invoice lines drawn from it) stays
    fully intact, a silent no-op dressed up as a success.

    Creates one compensating negative entry per original, each pointing
    at it via ``reverses_entry_id`` and preserving its
    ``source_session_id`` (not forced to NULL — the partial unique
    indexes on ``patient_earned_entries`` are narrowed to
    ``reverses_entry_id IS NULL`` specifically so an original and its
    compensating row can share the same ``(treatment_id,
    source_session_id)`` without colliding). If the treatment never
    earned anything (no ``price_snapshot`` at creation), there is
    nothing to compensate — not an error.

    Idempotent against event redelivery two ways: ``on_conflict_do_
    nothing`` against ``uq_earned_entry_reverses`` (at most one
    compensating entry per original), and odontogram's own
    ``uq_treatment_reversal_treatment`` means this event only ever
    fires once per treatment in the first place.
    """
    treatment_id = _parse_uuid(data.get("treatment_id"))
    if treatment_id is None:
        logger.debug("odontogram.treatment.reversed: missing treatment_id, skipping")
        return

    originals = (
        (
            await db.execute(
                select(PatientEarnedEntry).where(
                    PatientEarnedEntry.treatment_id == treatment_id,
                    PatientEarnedEntry.reverses_entry_id.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    if not originals:
        logger.info(
            "odontogram.treatment.reversed: no earned entry for treatment %s — "
            "nothing to compensate",
            treatment_id,
        )
        return

    reversed_at = _parse_datetime(data.get("reversed_at")) or datetime.now(UTC)
    reason = data.get("reason")
    for original in originals:
        stmt = (
            pg_insert(PatientEarnedEntry)
            .values(
                clinic_id=original.clinic_id,
                patient_id=original.patient_id,
                treatment_id=original.treatment_id,
                catalog_item_id=original.catalog_item_id,
                source_session_id=original.source_session_id,
                description=f"Reversal: {reason}"[:160] if reason else "Reversal",
                amount=-original.amount,
                vat_rate=original.vat_rate,
                performed_at=reversed_at,
                professional_id=_parse_uuid(data.get("authorized_by")),
                source_event="odontogram.treatment.reversed",
                reverses_entry_id=original.id,
            )
            .on_conflict_do_nothing(index_elements=["reverses_entry_id"])
        )
        await db.execute(stmt)
