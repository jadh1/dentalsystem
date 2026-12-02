"""TimelineService — queries + inserts for the patient timeline."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from .models import PatientTimeline, PatientTimelineOutbox
from .schemas import TimelineEntry

logger = logging.getLogger(__name__)

# B16-dep-style cap: after this many failed apply attempts a row stops
# being retried automatically and is marked ``failed`` for investigation,
# mirroring ``CommunicationMessage.max_attempts``'s existing precedent —
# never retried forever, never silently dropped.
_MAX_APPLY_ATTEMPTS = 5
_SWEEP_BATCH = 50


class TimelineService:
    """Business logic for the patient timeline."""

    @staticmethod
    async def get_timeline(
        db: AsyncSession,
        clinic_id: UUID,
        patient_id: UUID,
        category: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[TimelineEntry], int]:
        """Return paginated timeline entries for a patient."""
        page_size = min(max(page_size, 1), 100)
        page = max(page, 1)
        offset = (page - 1) * page_size

        conditions = [
            PatientTimeline.clinic_id == clinic_id,
            PatientTimeline.patient_id == patient_id,
        ]
        if category:
            conditions.append(PatientTimeline.event_category == category)

        total = (
            await db.execute(select(func.count(PatientTimeline.id)).where(*conditions))
        ).scalar() or 0

        result = await db.execute(
            select(PatientTimeline)
            .where(*conditions)
            .order_by(PatientTimeline.occurred_at.desc(), PatientTimeline.id)
            .offset(offset)
            .limit(page_size)
        )
        entries = result.scalars().all()

        return [TimelineEntry.model_validate(e) for e in entries], total

    @staticmethod
    async def add_entry(
        db: AsyncSession,
        clinic_id: UUID,
        patient_id: UUID,
        event_type: str,
        event_category: str,
        source_table: str,
        source_id: UUID,
        title: str,
        description: str | None = None,
        event_data: dict | None = None,
        occurred_at: datetime | None = None,
        created_by: UUID | None = None,
        source_outbox_id: UUID | None = None,
    ) -> PatientTimeline | None:
        """Insert a new timeline entry.

        ``source_outbox_id`` is set only when called from
        ``process_outbox`` (B15's durable-dispatch apply step). In that
        case the insert goes through ``ON CONFLICT DO NOTHING`` against
        the partial unique index on that column, so re-applying the same
        outbox row (e.g. after a crash between this insert and the
        outbox row being marked ``done``) is a no-op rather than a
        duplicate — returns ``None`` in that case, a real row otherwise.
        Direct callers (not outbox-sourced) keep the old plain-insert
        behavior unchanged.
        """
        values = {
            "clinic_id": clinic_id,
            "patient_id": patient_id,
            "event_type": event_type,
            "event_category": event_category,
            "source_table": source_table,
            "source_id": source_id,
            "title": title,
            "description": description,
            "event_data": event_data,
            "occurred_at": occurred_at or datetime.now(UTC),
            "created_by": created_by,
            "source_outbox_id": source_outbox_id,
        }
        if source_outbox_id is None:
            entry = PatientTimeline(**values)
            db.add(entry)
            await db.flush()
            return entry

        stmt = (
            pg_insert(PatientTimeline)
            .values(**values)
            .on_conflict_do_nothing(
                index_elements=["source_outbox_id"],
                index_where=PatientTimeline.source_outbox_id.isnot(None),
            )
            .returning(PatientTimeline)
        )
        result = await db.execute(stmt)
        await db.flush()
        row = result.scalar_one_or_none()
        if row is None:
            logger.info(
                "patient_timeline: outbox row %s already applied — skipping duplicate apply",
                source_outbox_id,
            )
        return row

    # -----------------------------------------------------------------
    # B15 — durable dispatch outbox
    # -----------------------------------------------------------------

    @staticmethod
    async def enqueue_outbox(
        db: AsyncSession,
        clinic_id: UUID,
        event_type: str,
        payload: dict,
    ) -> PatientTimelineOutbox:
        """Durably record an event for later application (B15).

        Called from each handler's own-session commit — fast, reliable,
        no business logic here. ``payload`` carries everything
        ``_apply_outbox_row`` needs to reconstruct the eventual
        ``add_entry`` call (JSON-serializable only: ids as strings,
        timestamps as ISO strings).
        """
        row = PatientTimelineOutbox(
            clinic_id=clinic_id,
            event_type=event_type,
            payload=payload,
            created_at=datetime.now(UTC),
        )
        db.add(row)
        await db.flush()
        return row

    @staticmethod
    async def _apply_outbox_row(db: AsyncSession, row: PatientTimelineOutbox) -> None:
        """Reconstruct and perform the ``add_entry`` call for one outbox row."""
        p = row.payload
        occurred_at = p.get("occurred_at")
        await TimelineService.add_entry(
            db=db,
            clinic_id=UUID(p["clinic_id"]),
            patient_id=UUID(p["patient_id"]),
            event_type=row.event_type,
            event_category=p["event_category"],
            source_table=p["source_table"],
            source_id=UUID(p["source_id"]),
            title=p["title"],
            description=p.get("description"),
            event_data=p.get("event_data"),
            occurred_at=datetime.fromisoformat(occurred_at) if occurred_at else None,
            created_by=UUID(p["created_by"]) if p.get("created_by") else None,
            source_outbox_id=row.id,
        )

    @staticmethod
    async def process_outbox(db: AsyncSession, limit: int = _SWEEP_BATCH) -> int:
        """Apply a batch of pending outbox rows to ``patient_timeline``.

        ``FOR UPDATE SKIP LOCKED`` + per-row commit (B15-dep.partial_failure
        — one poisoned row cannot block the rest of the batch, mirroring
        ``calendar_sync``'s own ``test_dispatch_commits_per_row_not_once_
        per_batch`` precedent and ``notifications.dispatch_outbox``'s
        shape exactly). A crash between claiming a row and committing it
        simply releases the lock on rollback — the row stays ``pending``
        and is picked up by the next tick, with no separate stale-claim
        recovery sweep needed (same reasoning this pass's B16 fix used
        for the budget jobs: nothing persists an intermediate "claimed"
        state outside this one transaction).
        """
        rows = (
            (
                await db.execute(
                    select(PatientTimelineOutbox)
                    .where(PatientTimelineOutbox.status == "pending")
                    .order_by(PatientTimelineOutbox.created_at)
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                    .execution_options(populate_existing=True)
                )
            )
            .scalars()
            .all()
        )

        processed = 0
        for row in rows:
            processed += 1
            try:
                await TimelineService._apply_outbox_row(db, row)
                row.status = "done"
                row.processed_at = datetime.now(UTC)
                await db.commit()
            except Exception as exc:  # noqa: BLE001 — isolate one poisoned row
                await db.rollback()
                await TimelineService._mark_outbox_attempt_failed(db, row.id, str(exc))
        return processed

    @staticmethod
    async def _mark_outbox_attempt_failed(db: AsyncSession, row_id: UUID, error: str) -> None:
        """Record a failed apply attempt; give up after ``_MAX_APPLY_ATTEMPTS``."""
        row = await db.get(PatientTimelineOutbox, row_id)
        if row is None:
            return
        row.attempts += 1
        row.last_error = error[:2000]
        if row.attempts >= _MAX_APPLY_ATTEMPTS:
            row.status = "failed"
            logger.error(
                "patient_timeline outbox row %s giving up after %d attempts: %s",
                row_id,
                row.attempts,
                error,
            )
        else:
            logger.warning(
                "patient_timeline outbox row %s apply failed (attempt %d/%d): %s",
                row_id,
                row.attempts,
                _MAX_APPLY_ATTEMPTS,
                error,
            )
        await db.commit()
