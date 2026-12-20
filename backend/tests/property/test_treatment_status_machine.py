"""Hypothesis stateful test for the Treatment status state machine (P06
Task 12, QA infrastructure program).

Models one ``Treatment`` row through ``planned -> performed -> reversed``
via ``TreatmentService.{perform, reverse, delete}`` (real, unmodified
service calls against a real database — not a model of the logic,
the logic itself), asserting the state machine's actual current
contract, confirmed by direct read of ``app/modules/odontogram/service.py``
before writing this test:

- ``reverse()`` only ever succeeds when the current status is
  ``'performed'`` — it raises ``ValueError`` otherwise (the guard is
  exact: ``if treatment.status != TreatmentStatus.PERFORMED.value:
  raise``).
- ``delete()`` only ever succeeds when the current status is **not**
  ``'performed'`` — i.e. both ``'planned'`` and ``'reversed'`` succeed.
  This is narrower than it may first look: the guard in
  ``TreatmentService.delete`` only rejects ``'performed'``, never
  ``'reversed'`` — a reversed treatment's financial consequences are
  already compensated (the ``TreatmentReversal`` audit row lives in its
  own table and is untouched by a later soft-delete of the ``Treatment``
  row itself), so this is confirmed as the real, intentional current
  contract, not an undiscovered variant of the ``perform()`` gap below.
- A treatment's ``TreatmentReversal`` row count is always 0 or 1, never
  more (``uq_treatment_reversal_treatment`` + the savepoint-guarded
  insert inside ``reverse()``).
- Once a treatment is soft-deleted (``deleted_at`` set), every one of
  the three methods calls the same ``get_treatment(..., include_deleted=
  False)`` internally — so all three become silent no-ops (``None``/
  ``False``, never an exception) from that point on, since the row is no
  longer "found" from the service's point of view.

Price/catalog/budget are deliberately left unset on the fixture
treatment, so the event-bus side effects this triggers
(``payments.events.on_treatment_performed``/``on_treatment_reversed``,
``billing.events.on_treatment_reversed``) are confirmed no-ops by
direct read of both handlers (each bails out early when there's no
amount/no earned entry to compensate) — this test is about the
odontogram status/audit-row invariants themselves, not the cross-module
financial consequences, which already have their own dedicated
end-to-end tests (``test_treatment_reversal.py``).

Each ``RuleBasedStateMachine`` instance owns one ``asyncio`` event loop
and one ``NullPool`` engine for its own lifetime (``__init__``/
``teardown``) — Hypothesis drives stateful rules synchronously by
design, and this file never uses pytest-asyncio, deliberately, so there
is never an already-running loop for ``loop.run_until_complete`` to
collide with.
"""

from __future__ import annotations

import asyncio
from collections.abc import Generator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from hypothesis import settings as hyp_settings
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule, run_state_machine_as_test
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.core.auth.models import Clinic, Organization, User
from app.core.auth.service import hash_password
from app.database import Base
from app.database import engine as app_engine
from app.modules.odontogram.constants import TreatmentStatus
from app.modules.odontogram.models import Treatment, TreatmentReversal
from app.modules.odontogram.service import TreatmentService
from app.modules.patients.models import Patient


def _run(loop: asyncio.AbstractEventLoop, coro: Any) -> Any:
    return loop.run_until_complete(coro)


async def _build_fixtures() -> dict[str, UUID]:
    engine = create_async_engine(settings.DATABASE_URL, echo=False, poolclass=NullPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with AsyncSession(engine, expire_on_commit=False) as db:
        org = Organization(id=uuid4(), name="Stateful Reversal Org")
        db.add(org)
        await db.flush()
        clinic = Clinic(
            id=uuid4(),
            name="Stateful Reversal Clinic",
            tax_id=f"B{uuid4().int % 10**8:08d}",
            organization_id=org.id,
            address={},
            settings={},
        )
        db.add(clinic)
        user = User(
            id=uuid4(),
            email=f"stateful-{uuid4().hex[:8]}@example.com",
            password_hash=hash_password("Str0ngPassw0rd!!"),
            first_name="Stateful",
            last_name="Tester",
        )
        db.add(user)
        await db.flush()
        patient = Patient(
            id=uuid4(), clinic_id=clinic.id, first_name="Stateful", last_name="Patient"
        )
        db.add(patient)
        await db.commit()
        ids = {"clinic_id": clinic.id, "patient_id": patient.id, "user_id": user.id}
    await engine.dispose()
    return ids


async def _drop_schema() -> None:
    engine = create_async_engine(settings.DATABASE_URL, echo=False, poolclass=NullPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.fixture(scope="module")
def shared_ids() -> Generator[dict[str, UUID], None, None]:
    loop = asyncio.new_event_loop()
    try:
        yield loop.run_until_complete(_build_fixtures())
    finally:
        loop.run_until_complete(_drop_schema())
        loop.close()


class TreatmentStatusMachine(RuleBasedStateMachine):
    """Drives one ``Treatment`` row through real ``perform``/``reverse``/
    ``delete`` calls, asserting the contract described in this module's
    own docstring."""

    def __init__(self, ids: dict[str, UUID]) -> None:
        super().__init__()
        self.ids = ids
        self.loop = asyncio.new_event_loop()
        self.engine = create_async_engine(settings.DATABASE_URL, echo=False, poolclass=NullPool)
        self.deleted = False
        self.treatment_id = _run(self.loop, self._create_treatment())

    async def _create_treatment(self) -> UUID:
        async with AsyncSession(self.engine, expire_on_commit=False) as db:
            treatment = Treatment(
                id=uuid4(),
                clinic_id=self.ids["clinic_id"],
                patient_id=self.ids["patient_id"],
                clinical_type="cleaning",
                scope="global_mouth",
                status=TreatmentStatus.PLANNED.value,
                recorded_at=datetime.now(UTC),
            )
            db.add(treatment)
            await db.commit()
            return treatment.id

    async def _status(self) -> str:
        async with AsyncSession(self.engine, expire_on_commit=False) as db:
            treatment = await db.get(Treatment, self.treatment_id)
            assert treatment is not None
            return treatment.status

    async def _reversal_count(self) -> int:
        async with AsyncSession(self.engine, expire_on_commit=False) as db:
            rows = (
                await db.execute(
                    select(TreatmentReversal.id).where(
                        TreatmentReversal.treatment_id == self.treatment_id
                    )
                )
            ).scalars().all()
            return len(rows)

    async def _perform(self) -> Treatment | None:
        async with AsyncSession(self.engine, expire_on_commit=False) as db:
            result = await TreatmentService.perform(
                db, self.ids["clinic_id"], self.treatment_id, self.ids["user_id"]
            )
            await db.commit()
            return result

    async def _reverse(self) -> Treatment | None:
        async with AsyncSession(self.engine, expire_on_commit=False) as db:
            result = await TreatmentService.reverse(
                db,
                self.ids["clinic_id"],
                self.treatment_id,
                self.ids["user_id"],
                reason="property test reversal",
            )
            await db.commit()
            return result

    async def _delete(self) -> bool:
        async with AsyncSession(self.engine, expire_on_commit=False) as db:
            result = await TreatmentService.delete(
                db, self.ids["clinic_id"], self.treatment_id, self.ids["user_id"]
            )
            await db.commit()
            return result

    @rule()
    def perform(self) -> None:
        status_before = _run(self.loop, self._status())
        deleted_before = self.deleted
        result: Treatment | None
        try:
            result = _run(self.loop, self._perform())
        except ValueError:
            result = None
        status_after = _run(self.loop, self._status())
        if deleted_before:
            # Soft-deleted: get_treatment can't find it, perform() is a
            # silent no-op (never raises).
            assert result is None
            assert status_after == status_before
        elif status_before == TreatmentStatus.PLANNED.value:
            assert status_after == TreatmentStatus.PERFORMED.value
        # else (already performed or reversed, not deleted): the
        # documented gap (odontogram/CLAUDE.md "Known gap, not fixed
        # here") — perform() has no guard there. Not asserted in this
        # rule; see test_perform_is_rejected_or_noop_after_reverse for
        # the dedicated, explicit, xfail'd assertion of the DESIRED
        # contract.

    @rule()
    def reverse(self) -> None:
        status_before = _run(self.loop, self._status())
        deleted_before = self.deleted
        # reverse() guards on *two* independent things, not just status:
        # `if treatment.status != PERFORMED: raise` AND a separate
        # `TreatmentReversal` existing-row check that fires regardless
        # of status. The second guard matters here because of the
        # perform()-after-reverse gap (see the `perform` rule above): a
        # treatment can legitimately be back at status 'performed' a
        # *second* time while still carrying its first reversal's
        # `TreatmentReversal` row — reverse() correctly rejects that
        # (confirmed by a real run of this machine finding exactly this
        # sequence: perform -> reverse -> perform [gap] -> reverse
        # raising on the existing-row guard, not the status one).
        already_reversed_before = _run(self.loop, self._reversal_count()) > 0
        raised = False
        try:
            _run(self.loop, self._reverse())
        except ValueError:
            raised = True
        status_after = _run(self.loop, self._status())
        if deleted_before:
            assert not raised
            assert status_after == status_before
        elif status_before == TreatmentStatus.PERFORMED.value and not already_reversed_before:
            assert not raised
            assert status_after == TreatmentStatus.REVERSED.value
        else:
            assert raised
            assert status_after == status_before

    @rule()
    def delete(self) -> None:
        status_before = _run(self.loop, self._status())
        deleted_before = self.deleted
        raised = False
        result = False
        try:
            result = _run(self.loop, self._delete())
        except ValueError:
            raised = True
        if deleted_before:
            assert not raised
            assert result is False
        elif status_before == TreatmentStatus.PERFORMED.value:
            assert raised
        else:
            assert not raised
            assert result is True
            self.deleted = True

    @invariant()
    def reversal_row_count_is_at_most_one(self) -> None:
        # Deliberately just the row-count bound from the plan, not also
        # "count == 1 implies status == reversed" — that stronger,
        # tempting version is exactly what the documented perform()
        # gap breaks: perform() -> reverse() -> perform() again leaves
        # one TreatmentReversal row (never re-reversed) but flips
        # status back to 'performed', which a real run of this machine
        # reproduced directly (status/reversal-row count genuinely
        # decouple once the gap is hit). That's the dedicated
        # xfail test's job, not this one's.
        assert _run(self.loop, self._reversal_count()) in (0, 1)

    def teardown(self) -> None:
        # Own-session event handlers (patient_timeline & co., ADR 0019)
        # use the module-level app.database.engine, not self.engine —
        # its pooled connections stay bound to self.loop and would leak
        # across machine instances (each with its own fresh loop)
        # otherwise, exactly the reason conftest.py's own
        # _dispose_app_engine autouse fixture exists for ordinary tests.
        _run(self.loop, app_engine.dispose())
        _run(self.loop, self.engine.dispose())
        self.loop.close()


@pytest.mark.hypothesis_slow
def test_treatment_status_machine(shared_ids: dict[str, UUID]) -> None:
    run_state_machine_as_test(
        lambda: TreatmentStatusMachine(shared_ids),
        settings=hyp_settings(max_examples=25, stateful_step_count=12, deadline=None),
    )


@pytest.mark.xfail(
    strict=True,
    reason="documented gap, odontogram/CLAUDE.md 'Known gap, not fixed here': "
    "perform() has no guard against being called on an already-reversed "
    "treatment — it currently flips status back to 'performed', which is "
    "undesired. This test asserts the DESIRED contract (perform() should "
    "raise, or leave the status unchanged at 'reversed') and is expected "
    "to fail against today's code; it must start passing, and only then "
    "be un-xfailed, once the gap is actually fixed (a separate, deferred "
    "business-logic change).",
)
async def test_perform_is_rejected_or_noop_after_reverse(db_session, test_clinic) -> None:
    from app.core.auth.models import User

    user = User(
        email=f"xfail-{uuid4().hex[:8]}@example.com",
        password_hash=hash_password("TestPass1234"),
        first_name="Xfail",
        last_name="Tester",
    )
    db_session.add(user)
    patient = Patient(
        id=uuid4(), clinic_id=test_clinic.id, first_name="Xfail", last_name="Patient"
    )
    db_session.add(patient)
    await db_session.flush()

    treatment = Treatment(
        id=uuid4(),
        clinic_id=test_clinic.id,
        patient_id=patient.id,
        clinical_type="cleaning",
        scope="global_mouth",
        status=TreatmentStatus.PLANNED.value,
        recorded_at=datetime.now(UTC),
    )
    db_session.add(treatment)
    await db_session.commit()

    await TreatmentService.perform(db_session, test_clinic.id, treatment.id, user.id)
    await TreatmentService.reverse(
        db_session, test_clinic.id, treatment.id, user.id, reason="xfail setup reversal"
    )
    await db_session.refresh(treatment)
    assert treatment.status == TreatmentStatus.REVERSED.value

    with pytest.raises(ValueError):
        await TreatmentService.perform(db_session, test_clinic.id, treatment.id, user.id)
    await db_session.refresh(treatment)
    assert treatment.status == TreatmentStatus.REVERSED.value
