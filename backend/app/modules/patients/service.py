"""PatientService — business logic for patient CRUD.

Moved from ``app.modules.clinical.service`` in Fase B.1 chunk 2.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import and_, column, func, or_, select, table, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import EventType, event_bus
from app.core.list_query import parse_sort
from app.core.phone import normalize_phone_number

from .models import Patient, PatientLocationAccess, PatientSequence

#: The three recognized reasons two patient records are considered the
#: same person — see ``duplicate_match_reason`` for the tiered predicate.
DuplicateMatchReason = Literal["national_id", "email+date_of_birth", "phone+name"]


@dataclass(frozen=True)
class DuplicateMatch:
    """A candidate existing patient that the incoming data matches."""

    patient_id: UUID
    matched_on: DuplicateMatchReason


class DuplicatePatientError(Exception):
    """Raised by ``create_patient`` when a duplicate is found and the
    caller did not pass ``allow_duplicate=True``."""

    def __init__(self, match: DuplicateMatch) -> None:
        self.match = match
        super().__init__(
            f"Potential duplicate patient (matched on {match.matched_on}): {match.patient_id}"
        )


def _ci_eq(a: Any, b: Any) -> bool:
    """Case-insensitive string equality. Both sides must be non-empty —
    callers are responsible for the "both present" check; this only
    normalizes case/whitespace."""
    return str(a).strip().lower() == str(b).strip().lower()


# Public field name → SQL column. Decouples the URL from internal naming
# and prevents callers from sorting by arbitrary columns.
#
# ``last_visit`` is handled out-of-band (see ``list_patients``) because it
# lives in the ``agenda.appointments`` table and ``patients`` is foundational
# (``depends=[]``) — same workaround as ``get_recent_patients``.
_SORT_ALLOW = {
    "last_name": Patient.last_name,
    "first_name": Patient.first_name,
    "created_at": Patient.created_at,
    "updated_at": Patient.updated_at,
}
_SORT_DEFAULT = "last_visit:desc"
_SORT_LAST_VISIT = "last_visit"

# Lightweight reference to the agenda ``appointments`` table — avoids
# importing ``Appointment`` from the agenda module while keeping the
# query in SQLAlchemy Core rather than raw text(). The table name is
# the only contract; agenda renames must be coordinated here.
_appointments_t = table(
    "appointments",
    column("patient_id"),
    column("clinic_id"),
    column("start_time"),
    column("status"),
)


# Fields a free-text search term is matched against. Concatenated
# ``first_name || ' ' || last_name`` is added per-term so a single term
# can span the name boundary (e.g. matching "an Sm" against "Juan Smith").
_SEARCH_FIELDS = (
    Patient.first_name,
    Patient.last_name,
    Patient.phone,
    Patient.email,
    Patient.national_id,
)
_FULL_NAME = func.concat(Patient.first_name, " ", Patient.last_name)


def _search_condition(search: str | None):
    """Build the WHERE clause for a free-text patient search.

    The query is split on whitespace into terms. A patient matches when
    **every** term matches **some** field (AND across terms, OR across
    fields). This makes "first last" — and the reversed "last first" —
    find a patient whose name is split across ``first_name`` and
    ``last_name``, which a single substring ILIKE could never do.
    """
    if not search or not search.strip():
        return None
    terms = search.split()
    per_term = []
    for term in terms:
        like = f"%{term}%"
        per_term.append(
            or_(
                *(field.ilike(like) for field in _SEARCH_FIELDS),
                _FULL_NAME.ilike(like),
            )
        )
    return and_(*per_term)


class PatientService:
    """Service for patient CRUD."""

    @staticmethod
    async def get_recent_patients(
        db: AsyncSession,
        clinic_id: UUID,
        limit: int = 8,
    ) -> list[Patient]:
        """Patients ordered by last visit, falling back to newest created.

        A "visit" is a **completed** appointment — the same definition
        the patient-summary last-visit card uses — so a future booking
        never counts as having been seen.

        ``last_visit`` lives in the consumer ``agenda.appointments``
        table. ``patients`` is foundational (``depends=[]``) so we
        cannot import the ``Appointment`` model — instead we read the
        table through a raw SQL fragment. The table name is the only
        contract; agenda renames must be coordinated here.
        """
        last_visit_rows = (
            await db.execute(
                text(
                    """
                    SELECT patient_id, MAX(start_time) AS last_visit
                    FROM appointments
                    WHERE clinic_id = :clinic_id
                      AND patient_id IS NOT NULL
                      AND status = 'completed'
                    GROUP BY patient_id
                    ORDER BY last_visit DESC
                    LIMIT :limit
                    """
                ),
                {"clinic_id": clinic_id, "limit": limit},
            )
        ).all()

        ordered_ids: list[UUID] = [row.patient_id for row in last_visit_rows]

        if not ordered_ids:
            result = await db.execute(
                select(Patient)
                .where(
                    Patient.clinic_id == clinic_id,
                    Patient.status != "archived",
                )
                .order_by(Patient.created_at.desc())
                .limit(limit)
            )
            return list(result.scalars().all())

        result = await db.execute(
            select(Patient).where(
                Patient.clinic_id == clinic_id,
                Patient.id.in_(ordered_ids),
                Patient.status != "archived",
            )
        )
        by_id = {p.id: p for p in result.scalars().all()}
        # Preserve the visit-ordered ranking from the raw query.
        return [by_id[i] for i in ordered_ids if i in by_id]

    @staticmethod
    async def list_patients(
        db: AsyncSession,
        clinic_id: UUID,
        search: str | None = None,
        page: int = 1,
        page_size: int = 20,
        *,
        patient_ids: list[UUID] | None = None,
        city: str | None = None,
        do_not_contact: bool | None = None,
        include_archived: bool = False,
        statuses: list[str] | None = None,
        sort: str | None = None,
    ) -> tuple[list[Patient], int]:
        """List patients with optional search + filters + sort.

        ``patient_ids`` is used by cross-module intersections (e.g.
        "Patients with debt > 0" comes from the payments module). Empty
        list short-circuits to an empty result so callers can pass the
        payments-side result without extra branching.

        ``statuses`` selects exactly those statuses and wins over
        ``include_archived`` (#473). The boolean could only ever say
        "active" or "active and archived", so a caller asking for
        archived patients alone got active ones too. ``include_archived``
        stays for existing callers and for the no-``status`` case.
        """
        page_size = min(max(page_size, 1), 100)
        page = max(page, 1)
        offset = (page - 1) * page_size

        # Empty intersection set → no rows. Don't query.
        if patient_ids is not None and not patient_ids:
            return [], 0

        conditions = [Patient.clinic_id == clinic_id]
        wanted = [value for value in (statuses or []) if value]
        if wanted:
            conditions.append(Patient.status.in_(wanted))
        elif not include_archived:
            conditions.append(Patient.status != "archived")

        if patient_ids:
            conditions.append(Patient.id.in_(patient_ids))

        if city:
            # JSONB ->> 'city' ilike. address may be null.
            conditions.append(Patient.address["city"].astext.ilike(f"%{city}%"))

        if do_not_contact is not None:
            conditions.append(Patient.do_not_contact.is_(do_not_contact))

        search_clause = _search_condition(search)
        if search_clause is not None:
            conditions.append(search_clause)

        total = (await db.execute(select(func.count(Patient.id)).where(*conditions))).scalar() or 0

        sort_raw = (sort or _SORT_DEFAULT).strip()
        sort_field, _, sort_dir = sort_raw.partition(":")
        sort_field = sort_field.strip()
        sort_dir = (sort_dir or "asc").strip().lower()

        if sort_field == _SORT_LAST_VISIT:
            if sort_dir not in ("asc", "desc"):
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Invalid sort direction {sort_dir!r}. Use 'asc' or 'desc'.",
                )
            # "Last visit" is the last **completed** appointment — kept in
            # lock step with the patient-summary last-visit card, so the
            # list order never disagrees with the card (a future or
            # cancelled appointment is not a visit).
            last_visit_sq = (
                select(
                    _appointments_t.c.patient_id.label("patient_id"),
                    func.max(_appointments_t.c.start_time).label("last_visit"),
                )
                .where(
                    _appointments_t.c.clinic_id == clinic_id,
                    _appointments_t.c.patient_id.is_not(None),
                    _appointments_t.c.status == "completed",
                )
                .group_by(_appointments_t.c.patient_id)
                .subquery()
            )
            last_visit_col = last_visit_sq.c.last_visit
            order_clause = (
                last_visit_col.desc().nulls_last()
                if sort_dir == "desc"
                else last_visit_col.asc().nulls_last()
            )
            query = (
                select(Patient)
                .outerjoin(last_visit_sq, last_visit_sq.c.patient_id == Patient.id)
                .where(*conditions)
                .order_by(order_clause, Patient.last_name, Patient.first_name, Patient.id)
                .offset(offset)
                .limit(page_size)
            )
        else:
            query = (
                select(Patient)
                .where(*conditions)
                .order_by(
                    parse_sort(sort, _SORT_ALLOW, _SORT_DEFAULT), Patient.first_name, Patient.id
                )
                .offset(offset)
                .limit(page_size)
            )

        result = await db.execute(query)
        return list(result.scalars().all()), total

    @staticmethod
    async def get_patient(
        db: AsyncSession,
        clinic_id: UUID,
        patient_id: UUID,
        *,
        required_scope: str | None = None,
    ) -> Patient | None:
        """Look up a patient by id — the patient's own home clinic, or an
        explicit, active `PatientLocationAccess` grant to `clinic_id`
        (Phase 4 Batch 3's only new authorization primitive — see
        `models.py`'s own docstring). A home-clinic match always
        satisfies either caller.

        `required_scope="treatment"` additionally requires the grant's
        own `scope` to be `"treatment"`, not `"read_only"` — used by
        write endpoints (update/delete/restore); the default `None` is
        the read-only lookup, satisfied by a grant of either scope.
        """
        result = await db.execute(
            select(Patient).where(
                Patient.id == patient_id,
                Patient.clinic_id == clinic_id,
            )
        )
        patient = result.scalar_one_or_none()
        if patient is not None:
            return patient

        stmt = (
            select(Patient)
            .join(PatientLocationAccess, PatientLocationAccess.patient_id == Patient.id)
            .where(
                Patient.id == patient_id,
                PatientLocationAccess.clinic_id == clinic_id,
                PatientLocationAccess.revoked_at.is_(None),
            )
        )
        if required_scope is not None:
            stmt = stmt.where(PatientLocationAccess.scope == required_scope)
        return (await db.execute(stmt)).scalar_one_or_none()

    @staticmethod
    async def allocate_patient_number(db: AsyncSession, clinic_id: UUID) -> str:
        """Concurrency-safe per-clinic counter — same two-step shape as
        ``india_gst``'s document sequence (itself modeled on billing's
        ``InvoiceSeriesService.generate_number``): ``INSERT ... ON
        CONFLICT DO NOTHING`` creates the counter row on first use
        (atomic — no get-then-insert race window), then ``SELECT ... FOR
        UPDATE`` serializes the increment. A plain get-or-create (select,
        then insert if missing) was tried first and failed under real
        concurrency — two simultaneous first-patient creates for the same
        clinic both saw no row and both tried to INSERT, and the loser
        hit a raw UniqueViolationError instead of proceeding — this is
        the actual race-free fix, pinned by
        test_concurrent_patient_creation_never_collides.
        """
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        await db.execute(
            pg_insert(PatientSequence)
            .values(clinic_id=clinic_id, current_number=0)
            .on_conflict_do_nothing(index_elements=["clinic_id"])
        )
        result = await db.execute(
            select(PatientSequence)
            .where(PatientSequence.clinic_id == clinic_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        sequence = result.scalar_one()
        sequence.current_number += 1
        await db.flush()
        return f"P-{sequence.current_number:06d}"

    @staticmethod
    def duplicate_match_reason(
        existing: Mapping[str, Any],
        incoming: Mapping[str, Any],
        *,
        default_country: str,
    ) -> DuplicateMatchReason | None:
        """Pure, DB-free predicate: are ``existing`` and ``incoming`` the
        same person?

        Both arguments are plain field mappings with ``national_id``,
        ``email``, ``date_of_birth``, ``phone``, ``first_name``,
        ``last_name`` keys — this is the single source of truth for "are
        these two the same person", called both against DB-fetched
        candidates (``find_potential_duplicate``) and against earlier
        rows in the same import file (Task 7), so a same-file repeat and
        a same-file-vs-database match are judged by the exact same
        rule.

        ``incoming["phone"]`` is assumed already normalized by the
        caller; ``existing["phone"]`` is normalized here (lenient) so a
        legacy, never-normalized stored value still matches.

        Tier order:
          1. Both sides have a non-empty ``national_id``: equal (case-
             insensitive) -> ``"national_id"``. Differ -> ``None``
             immediately (a whole-function veto — an explicit, differing
             national ID is proof of two distinct people, overriding any
             weaker signal below).
          2. Else both sides have a non-empty ``email`` AND
             ``date_of_birth``: both equal -> ``"email+date_of_birth"``.
             Otherwise fall through to tier 3 (a mismatch here is not
             itself proof of distinctness).
          3. Else both sides have a non-empty ``phone`` and matching
             ``first_name``/``last_name`` (case-insensitive) -> normalize
             ``existing["phone"]`` and compare to ``incoming["phone"]``
             -> ``"phone+name"`` on a match.
          4. Otherwise ``None``.
        """
        existing_national_id = existing.get("national_id")
        incoming_national_id = incoming.get("national_id")
        if existing_national_id and incoming_national_id:
            if _ci_eq(existing_national_id, incoming_national_id):
                return "national_id"
            return None

        existing_email = existing.get("email")
        incoming_email = incoming.get("email")
        existing_dob = existing.get("date_of_birth")
        incoming_dob = incoming.get("date_of_birth")
        if existing_email and incoming_email and existing_dob and incoming_dob:
            if _ci_eq(existing_email, incoming_email) and existing_dob == incoming_dob:
                return "email+date_of_birth"

        existing_phone = existing.get("phone")
        incoming_phone = incoming.get("phone")
        existing_first = existing.get("first_name")
        incoming_first = incoming.get("first_name")
        existing_last = existing.get("last_name")
        incoming_last = incoming.get("last_name")
        if (
            existing_phone
            and incoming_phone
            and existing_first
            and incoming_first
            and existing_last
            and incoming_last
            and _ci_eq(existing_first, incoming_first)
            and _ci_eq(existing_last, incoming_last)
        ):
            normalized_existing_phone = normalize_phone_number(existing_phone, default_country)
            if normalized_existing_phone == incoming_phone:
                return "phone+name"

        return None

    @staticmethod
    async def find_potential_duplicate(
        db: AsyncSession,
        clinic_id: UUID,
        *,
        national_id: str | None,
        email: str | None,
        date_of_birth: date | None,
        phone: str | None,
        first_name: str | None,
        last_name: str | None,
        default_country: str,
    ) -> DuplicateMatch | None:
        """The single matching function every creation path and the
        dry-run CSV preview (Task 7) both call — there is no second
        implementation anywhere.

        Fetches clinic-scoped, non-archived candidates narrowed by
        national_id equality, email equality, and/or name equality
        (three narrow, selective conditions, not a full scan), then runs
        ``duplicate_match_reason`` against each, returning the first
        non-``None`` result.
        """
        conditions = []
        if national_id:
            conditions.append(func.lower(Patient.national_id) == national_id.strip().lower())
        if email:
            conditions.append(func.lower(Patient.email) == email.strip().lower())
        if first_name and last_name:
            conditions.append(
                and_(
                    func.lower(Patient.first_name) == first_name.strip().lower(),
                    func.lower(Patient.last_name) == last_name.strip().lower(),
                )
            )
        if not conditions:
            return None

        result = await db.execute(
            select(Patient).where(
                Patient.clinic_id == clinic_id,
                Patient.status != "archived",
                or_(*conditions),
            )
        )
        incoming = {
            "national_id": national_id,
            "email": email,
            "date_of_birth": date_of_birth,
            "phone": phone,
            "first_name": first_name,
            "last_name": last_name,
        }
        for candidate in result.scalars().all():
            existing = {
                "national_id": candidate.national_id,
                "email": candidate.email,
                "date_of_birth": candidate.date_of_birth,
                "phone": candidate.phone,
                "first_name": candidate.first_name,
                "last_name": candidate.last_name,
            }
            matched_on = PatientService.duplicate_match_reason(
                existing, incoming, default_country=default_country
            )
            if matched_on is not None:
                return DuplicateMatch(patient_id=candidate.id, matched_on=matched_on)
        return None

    @staticmethod
    async def create_patient(
        db: AsyncSession,
        clinic_id: UUID,
        data: dict,
        *,
        suppress_triggered_notifications: bool = False,
        allow_duplicate: bool = False,
        created_by_user_id: UUID | None = None,
    ) -> Patient:
        # organization_id is denormalized from the clinic, stamped once
        # at creation (Phase 4 Batch 3) — looked up here rather than
        # threaded through every caller (router, CSV import, agent tool,
        # leads conversion) so none of them need to change. ``settings``
        # is selected alongside it (no second query) to resolve the
        # clinic's configured country for phone normalization/matching —
        # same fallback as core/auth/router.py.
        from app.core.auth.models import Clinic

        clinic_row = (
            await db.execute(
                select(Clinic.organization_id, Clinic.settings).where(Clinic.id == clinic_id)
            )
        ).one_or_none()
        organization_id = clinic_row.organization_id if clinic_row is not None else None
        clinic_settings = (clinic_row.settings if clinic_row is not None else None) or {}
        default_country = clinic_settings.get("country") or "LB"

        # Normalize in place (lenient variant — this path must never
        # reject a manually-entered, unusual-but-intentional number) so
        # the stored value and the duplicate check both see the
        # canonical form from here on.
        data = dict(data)
        if "phone" in data:
            data["phone"] = normalize_phone_number(data.get("phone"), default_country)

        # Serialize per-clinic patient creation for the duration of this
        # transaction so the duplicate check below can't race a
        # concurrent create for the same clinic — same call shape as
        # budget/service.py's per-clinic number allocator.
        await db.execute(
            select(
                func.pg_advisory_xact_lock(func.hashtextextended(f"patient_create:{clinic_id}", 0))
            )
        )

        # Always run the check, even when allow_duplicate=True — the
        # result is needed either to raise or to audit the override,
        # never to decide silently.
        match = await PatientService.find_potential_duplicate(
            db,
            clinic_id,
            national_id=data.get("national_id"),
            email=data.get("email"),
            date_of_birth=data.get("date_of_birth"),
            phone=data.get("phone"),
            first_name=data.get("first_name"),
            last_name=data.get("last_name"),
            default_country=default_country,
        )
        if match is not None and not allow_duplicate:
            raise DuplicatePatientError(match)

        patient_number = await PatientService.allocate_patient_number(db, clinic_id)
        patient = Patient(
            clinic_id=clinic_id,
            organization_id=organization_id,
            patient_number=patient_number,
            **data,
        )
        db.add(patient)
        await db.flush()

        event_payload: dict[str, Any] = {
            "patient_id": str(patient.id),
            "clinic_id": str(clinic_id),
            "suppress_triggered_notifications": suppress_triggered_notifications,
        }
        if created_by_user_id is not None:
            # First key activity_journal/events.py's _ACTOR_KEYS checks —
            # this is how a duplicate override becomes audited with the
            # real actor, with zero new code in that module.
            event_payload["user_id"] = str(created_by_user_id)
        if match is not None and allow_duplicate:
            event_payload["duplicate_override_of"] = str(match.patient_id)
            event_payload["duplicate_override_matched_on"] = match.matched_on

        await event_bus.publish(
            EventType.PATIENT_CREATED,
            event_payload,
            db=db,
        )
        return patient

    @staticmethod
    async def update_patient(db: AsyncSession, patient: Patient, data: dict) -> Patient:
        """Update an existing patient.

        ``data`` should come from ``model_dump(exclude_unset=True)`` so
        unspecified fields are preserved and explicit ``None`` clears.

        A ``status`` goes through ``archive_patient`` / ``restore_patient``,
        whose events drive the media and imaging cascades. The column is NOT
        NULL, so ``None`` leaves it unchanged.
        """
        fields = {key: value for key, value in data.items() if key != "status"}
        for key, value in fields.items():
            setattr(patient, key, value)

        await db.flush()

        if fields:
            await event_bus.publish(
                EventType.PATIENT_UPDATED,
                {
                    "patient_id": str(patient.id),
                    "clinic_id": str(patient.clinic_id),
                    "changes": list(fields.keys()),
                },
            )

        new_status = data.get("status")
        if new_status == "archived" and patient.status != "archived":
            await PatientService.archive_patient(db, patient)
        elif new_status == "active" and patient.status == "archived":
            await PatientService.restore_patient(db, patient)
        elif new_status == "active" and patient.status != "active":
            # A value stored before the schema enforced the vocabulary.
            patient.status = "active"
            await db.flush()
        return patient

    @staticmethod
    async def archive_patient(db: AsyncSession, patient: Patient) -> Patient:
        patient.status = "archived"
        await db.flush()

        await event_bus.publish(
            EventType.PATIENT_ARCHIVED,
            {"patient_id": str(patient.id), "clinic_id": str(patient.clinic_id)},
            db=db,
        )
        return patient

    @staticmethod
    async def restore_patient(db: AsyncSession, patient: Patient) -> Patient:
        """Restore a soft-archived patient. No-op when already active.

        Publishes ``patient.restored`` (transactional) so the media
        cascade reverses and consumers refresh off a dedicated contract.
        """
        if patient.status != "archived":
            return patient
        patient.status = "active"
        await db.flush()

        await event_bus.publish(
            EventType.PATIENT_RESTORED,
            {
                "patient_id": str(patient.id),
                "clinic_id": str(patient.clinic_id),
            },
            db=db,
        )
        return patient
