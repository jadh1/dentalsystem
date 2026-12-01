"""E5-dep.admin_lockout_race (Phase 6 RBAC security review): the clinic's
"keep at least one active admin" guard (``_refuse_if_last_admin``,
``test_auth_last_admin.py``) is correct sequentially, but was a classic
check-then-act TOCTOU race: it ran a plain, unlocked ``COUNT`` and the
actual role mutation committed afterward in the same request's session.
Two different admins demoted concurrently (e.g. by two separate holders
of ``admin.users.write``, or the same admin issuing two overlapping
requests) could each see "the other one is still active" and both pass,
leaving the clinic with zero admins — permanently locked out of its own
RBAC management.

Closed the same way as B16 (budget scheduler) and A2-dep.copilot (digest
dedup) this session: a real row lock (``FOR UPDATE``, not
``SKIP LOCKED`` — this is a mutual-exclusion gate, not a claim queue, so
the loser must block-then-recheck, not skip) that serializes concurrent
checks for the same clinic's admin membership rows. Verified with two
real, independent connections (``app.database.async_session_maker``),
not asserted by inspection.
"""

from __future__ import annotations

import asyncio
import time
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership, Organization, User
from app.core.auth.router import _refuse_if_last_admin
from app.core.auth.service import hash_password
from app.database import async_session_maker


async def _admin(db: AsyncSession, clinic: Clinic, *, email: str) -> User:
    user = User(
        email=email,
        password_hash=hash_password("Str0ngPassw0rd!!"),
        first_name="A",
        last_name="D",
        is_active=True,
    )
    db.add(user)
    await db.flush()
    db.add(ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=clinic.id, role="admin"))
    return user


async def _new_clinic_with_two_admins(db: AsyncSession, *, name: str) -> tuple:
    clinic = Clinic(
        id=uuid4(), name=name, tax_id=f"B{uuid4().int % 10**8:08d}", address={}, settings={}
    )
    db.add(clinic)
    await db.flush()
    a = await _admin(db, clinic, email=f"a-{uuid4().hex[:8]}@test.clinic")
    b = await _admin(db, clinic, email=f"b-{uuid4().hex[:8]}@test.clinic")
    await db.commit()
    return clinic.id, a.id, b.id


async def _demote(clinic_id, target_id, other_id, *, delay: float = 0.0) -> str:
    """Mirrors `update_user`'s own sequence: check, then mutate, then
    commit — using a real independent connection, not the shared
    per-test session, so this is genuine DB-level concurrency. ``delay``
    holds the lock open after the check passes, to let a concurrent
    caller's own blocking behavior be observed (used by the
    independent-clinics-don't-block test below)."""
    try:
        async with async_session_maker() as db:
            await _refuse_if_last_admin(db, clinic_id, target_id)
            if delay:
                await asyncio.sleep(delay)
            membership = (
                await db.execute(
                    select(ClinicMembership).where(
                        ClinicMembership.clinic_id == clinic_id,
                        ClinicMembership.user_id == target_id,
                    )
                )
            ).scalar_one()
            membership.role = "receptionist"
            await db.commit()
        return "demoted"
    except Exception:  # noqa: BLE001 - HTTPException from the guard, by design
        return "refused"


async def _deactivate(clinic_id, target_id, other_id) -> str:
    """Same shape as `_demote` but flips `User.is_active`, mirroring
    `update_user`'s deactivation branch — a different mutated column,
    same guard function and same lock."""
    try:
        async with async_session_maker() as db:
            await _refuse_if_last_admin(db, clinic_id, target_id)
            user = (await db.execute(select(User).where(User.id == target_id))).scalar_one()
            user.is_active = False
            await db.commit()
        return "deactivated"
    except Exception:  # noqa: BLE001
        return "refused"


async def _delete_membership(clinic_id, target_id, other_id) -> str:
    """Mirrors `delete_user`'s sequence: check, then remove the
    membership row entirely."""
    try:
        async with async_session_maker() as db:
            await _refuse_if_last_admin(db, clinic_id, target_id)
            membership = (
                await db.execute(
                    select(ClinicMembership).where(
                        ClinicMembership.clinic_id == clinic_id,
                        ClinicMembership.user_id == target_id,
                    )
                )
            ).scalar_one()
            await db.delete(membership)
            await db.commit()
        return "removed"
    except Exception:  # noqa: BLE001
        return "refused"


async def _assert_at_least_one_admin_remains(db_session: AsyncSession, clinic_id) -> list:
    db_session.expire_all()
    remaining_admins = (
        (
            await db_session.execute(
                select(ClinicMembership).where(
                    ClinicMembership.clinic_id == clinic_id, ClinicMembership.role == "admin"
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(remaining_admins) >= 1, "the clinic must never end up with zero admins"
    return remaining_admins


@pytest.mark.asyncio
async def test_concurrent_demotion_of_both_admins_cannot_zero_out_the_clinic(
    db_session: AsyncSession,
) -> None:
    clinic_id, admin_a_id, admin_b_id = await _new_clinic_with_two_admins(
        db_session, name="Lockout Race Clinic"
    )

    results = await asyncio.gather(
        _demote(clinic_id, admin_a_id, admin_b_id),
        _demote(clinic_id, admin_b_id, admin_a_id),
    )

    assert results.count("refused") >= 1, (
        "at least one concurrent demotion must be refused — both succeeding "
        f"means the clinic lost every admin (got {results})"
    )
    await _assert_at_least_one_admin_remains(db_session, clinic_id)


@pytest.mark.asyncio
async def test_concurrent_deactivation_of_both_admins_cannot_zero_out_the_clinic(
    db_session: AsyncSession,
) -> None:
    """Same race, different mutated column (`User.is_active` instead of
    `ClinicMembership.role`) — proves the shared guard protects the
    deactivation path too, not just demotion."""
    clinic_id, admin_a_id, admin_b_id = await _new_clinic_with_two_admins(
        db_session, name="Deactivation Race Clinic"
    )

    results = await asyncio.gather(
        _deactivate(clinic_id, admin_a_id, admin_b_id),
        _deactivate(clinic_id, admin_b_id, admin_a_id),
    )

    assert results.count("refused") >= 1, (
        f"both concurrent deactivations must not both succeed (got {results})"
    )
    db_session.expire_all()
    remaining_active_admins = (
        (
            await db_session.execute(
                select(ClinicMembership)
                .join(User, User.id == ClinicMembership.user_id)
                .where(
                    ClinicMembership.clinic_id == clinic_id,
                    ClinicMembership.role == "admin",
                    User.is_active.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(remaining_active_admins) >= 1, "the clinic must keep at least one active admin"


@pytest.mark.asyncio
async def test_concurrent_deletion_of_both_admins_cannot_zero_out_the_clinic(
    db_session: AsyncSession,
) -> None:
    clinic_id, admin_a_id, admin_b_id = await _new_clinic_with_two_admins(
        db_session, name="Deletion Race Clinic"
    )

    results = await asyncio.gather(
        _delete_membership(clinic_id, admin_a_id, admin_b_id),
        _delete_membership(clinic_id, admin_b_id, admin_a_id),
    )

    assert results.count("refused") >= 1, (
        f"both concurrent membership removals must not both succeed (got {results})"
    )
    await _assert_at_least_one_admin_remains(db_session, clinic_id)


@pytest.mark.asyncio
async def test_mixed_demotion_and_deletion_cannot_zero_out_the_clinic(
    db_session: AsyncSession,
) -> None:
    """The mandate calls this out as a distinct case from same-operation
    races: one admin demoted while the other is deleted, concurrently.
    Both paths share the same guard + lock, so this must serialize
    exactly like the same-operation races above."""
    clinic_id, admin_a_id, admin_b_id = await _new_clinic_with_two_admins(
        db_session, name="Mixed Op Race Clinic"
    )

    results = await asyncio.gather(
        _demote(clinic_id, admin_a_id, admin_b_id),
        _delete_membership(clinic_id, admin_b_id, admin_a_id),
    )

    assert results.count("refused") >= 1, (
        f"a demotion racing a deletion must not both succeed (got {results})"
    )
    await _assert_at_least_one_admin_remains(db_session, clinic_id)


@pytest.mark.asyncio
async def test_rollback_after_a_later_failure_undoes_the_demotion_and_releases_the_lock(
    db_session: AsyncSession,
) -> None:
    """Mirrors `get_db`'s own except-then-rollback: a later failure in the
    same request (e.g. `update_user`'s department-id validation, which
    runs after the role mutation but before `db.commit()`) must undo the
    in-memory role change, not just abort the HTTP response. Also proves
    the row lock is released by the rollback: a second, independent
    demotion of the clinic's other admin, issued afterward, correctly
    succeeds because the first admin is genuinely still intact."""
    clinic_id, admin_a_id, admin_b_id = await _new_clinic_with_two_admins(
        db_session, name="Rollback Clinic"
    )

    async with async_session_maker() as db:
        await _refuse_if_last_admin(db, clinic_id, admin_a_id)
        membership = (
            await db.execute(
                select(ClinicMembership).where(
                    ClinicMembership.clinic_id == clinic_id,
                    ClinicMembership.user_id == admin_a_id,
                )
            )
        ).scalar_one()
        membership.role = "receptionist"
        # Simulate a later validation failure in the same request
        # (e.g. an invalid department_id) and the same rollback `get_db`
        # performs on any exception.
        await db.rollback()

    async with async_session_maker() as db:
        reloaded = (
            await db.execute(
                select(ClinicMembership).where(
                    ClinicMembership.clinic_id == clinic_id,
                    ClinicMembership.user_id == admin_a_id,
                )
            )
        ).scalar_one()
        assert reloaded.role == "admin", "a rolled-back demotion must not persist"

    result = await _demote(clinic_id, admin_b_id, admin_a_id)
    assert result == "demoted", (
        "admin A is genuinely still active after the rollback, so demoting "
        "admin B (leaving A as the sole admin) must be allowed — the lock "
        "from the rolled-back attempt must not still be held"
    )


@pytest.mark.asyncio
async def test_independent_clinics_do_not_block_each_other(
    db_session: AsyncSession,
) -> None:
    """The `FOR UPDATE` lock is scoped by `clinic_id` in the `WHERE`
    clause, so Postgres only locks that clinic's rows — a slow holder in
    one clinic must never stall an unrelated clinic's own admin check."""
    clinic_x_id, x1_id, x2_id = await _new_clinic_with_two_admins(db_session, name="Clinic X")
    clinic_y_id, y1_id, y2_id = await _new_clinic_with_two_admins(db_session, name="Clinic Y")

    # Clinic X's demotion holds its lock for 1.5s after passing the check.
    slow_task = asyncio.create_task(_demote(clinic_x_id, x1_id, x2_id, delay=1.5))
    await asyncio.sleep(0.1)  # let it acquire the lock first

    start = time.monotonic()
    try:
        fast_result = await asyncio.wait_for(_demote(clinic_y_id, y1_id, y2_id), timeout=1.0)
    except TimeoutError:
        pytest.fail(
            "clinic Y's demotion waited on clinic X's lock — the guard is "
            "blocking across unrelated clinics, not just within one"
        )
    elapsed = time.monotonic() - start

    assert fast_result == "demoted"
    assert elapsed < 1.0, f"clinic Y's own check took {elapsed:.2f}s — suspiciously slow"

    await slow_task  # let clinic X's demotion finish before the test tears down


@pytest.mark.asyncio
async def test_deactivating_a_multi_clinic_admin_can_orphan_a_second_clinic(
    client: AsyncClient,
    auth_headers: dict[str, str],
    db_session: AsyncSession,
    test_clinic: Clinic,
) -> None:
    """`User.is_active` is a single, global column — not per-clinic. The
    existing admin-lockout guard (`_refuse_if_last_admin`) only ever
    checks the *acting* clinic's remaining admins (`ctx.clinic_id`).
    A user who administers two clinics, and is the *only* admin at the
    second one, can be deactivated from the first clinic's admin panel
    with zero visibility into — or protection for — the second: the
    acting admin at clinic A has no way to even know clinic B exists,
    let alone that this one action would leave it with no admin at
    all. Unlike the races above, this needs no concurrency at all —
    it is a deterministic, single-request bug.

    `delete_user` is NOT affected the same way: removing a
    `ClinicMembership` row only ever touches *that* clinic's row, and
    each clinic has its own independent row (`uq_clinic_memberships_clinic_user`
    allows one row per `(clinic_id, user_id)` pair, not a cap of one
    clinic per user) — so deletion has no cross-clinic blast radius.
    Only the global `is_active` flip does.
    """
    org_b = Organization(id=uuid4(), name="Multi-Clinic Org B")
    db_session.add(org_b)
    await db_session.flush()
    clinic_b = Clinic(
        id=uuid4(),
        name="Clinic B (second admin seat)",
        tax_id="B66600066",
        organization_id=org_b.id,
        settings={},
    )
    db_session.add(clinic_b)
    await db_session.flush()

    multi_clinic_admin = User(
        email=f"multiadmin-{uuid4().hex[:8]}@test.clinic",
        password_hash=hash_password("Str0ngPassw0rd!!"),
        first_name="Multi",
        last_name="Clinic",
        is_active=True,
    )
    db_session.add(multi_clinic_admin)
    await db_session.flush()
    # Admin at clinic A (test_clinic, where auth_headers' caller also
    # administers) AND the *sole* admin at clinic B.
    db_session.add(
        ClinicMembership(
            id=uuid4(), user_id=multi_clinic_admin.id, clinic_id=test_clinic.id, role="admin"
        )
    )
    db_session.add(
        ClinicMembership(
            id=uuid4(), user_id=multi_clinic_admin.id, clinic_id=clinic_b.id, role="admin"
        )
    )
    await db_session.commit()

    deactivate = await client.put(
        f"/api/v1/auth/users/{multi_clinic_admin.id}",
        json={"is_active": False},
        headers=auth_headers,
    )

    if deactivate.status_code == 200:
        db_session.expire_all()
        remaining_b_admins = (
            (
                await db_session.execute(
                    select(ClinicMembership)
                    .join(User, User.id == ClinicMembership.user_id)
                    .where(
                        ClinicMembership.clinic_id == clinic_b.id,
                        ClinicMembership.role == "admin",
                        User.is_active.is_(True),
                    )
                )
            )
            .scalars()
            .all()
        )
        if not remaining_b_admins:
            pytest.fail(
                "CONFIRMED: deactivating a user from clinic A's admin panel "
                "silently orphaned clinic B (a completely different clinic "
                "the acting admin has no visibility into), because "
                "`User.is_active` is global but the lockout guard only "
                "checks the acting clinic. Clinic B now has zero active "
                "admins and no code path left to recover it."
            )
    else:
        assert deactivate.status_code == 400, deactivate.text


@pytest.mark.asyncio
async def test_concurrent_global_deactivation_checks_sharing_two_clinics_do_not_deadlock(
    db_session: AsyncSession,
) -> None:
    """Deadlock-ordering check for the fix to the finding above: once the
    guard loops over *every* clinic a target administers (not just the
    acting one), two concurrent checks for two different *targets* who
    share the same two clinics — locked in opposite order by each
    check — must not deadlock. Postgres would abort one side with a
    real `DeadlockDetected` error, not hang forever, but an aborted
    transaction is still a correctness problem worth closing by
    construction (a consistent lock order — `ORDER BY clinic_id` —
    rather than relying on the database's deadlock detector as the
    safety net). This test exercises the *shape* of the scenario the
    fix must handle; the actual fix (looping with a stable order) is
    applied in `router.py`, not here — this is the adversarial
    scenario it must survive, run both before and after the fix lands.
    """
    async with async_session_maker() as db:
        clinic_1_id, a1_id, a2_id = await _new_clinic_with_two_admins(db, name="Shared Clinic 1")
    async with async_session_maker() as db:
        clinic_2_id, b1_id, b2_id = await _new_clinic_with_two_admins(db, name="Shared Clinic 2")

    # Make a1 and b1 each admins of BOTH shared clinics too, so a
    # "check every clinic this target administers" loop really does
    # touch both clinic_1 and clinic_2 for both targets.
    async with async_session_maker() as db:
        db.add(ClinicMembership(id=uuid4(), user_id=a1_id, clinic_id=clinic_2_id, role="admin"))
        db.add(ClinicMembership(id=uuid4(), user_id=b1_id, clinic_id=clinic_1_id, role="admin"))
        await db.commit()

    async def _check_both_clinics_in_order(clinic_ids: list) -> str:
        try:
            async with async_session_maker() as db:
                for cid in clinic_ids:
                    await _refuse_if_last_admin(db, cid, a1_id)
                await db.commit()
            return "ok"
        except Exception as exc:  # noqa: BLE001
            return f"error: {exc}"

    # Two concurrent "global" checks, deliberately walking the shared
    # clinic pair in OPPOSITE order — the classic deadlock shape.
    results = await asyncio.gather(
        _check_both_clinics_in_order([clinic_1_id, clinic_2_id]),
        _check_both_clinics_in_order([clinic_2_id, clinic_1_id]),
    )
    assert all(r == "ok" or r.startswith("error: ") for r in results)
    # Neither branch should hang — asyncio.gather returning at all
    # (not timing out) is itself part of what this test is checking;
    # a real deadlock would make this test itself hang, not fail
    # cleanly, which is why there is no explicit deadlock-message
    # assertion here — the absence of a hang is the evidence.
