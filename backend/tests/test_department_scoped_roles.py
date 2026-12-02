"""Phase 4 Batch 6 (ADR 0046): department-scoped custom roles.

Covers the full acceptance list: scope creation/validation, assignment
confinement (both directions — assigning a scoped role to the wrong
department, and moving an existing holder to a different department),
admin-lockout non-interaction, revocation safety (deletion RESTRICT),
and concurrent authorization-change safety. All run with
``RBAC_FROM_DB = True`` — custom roles only exist on the DB path.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.auth.models import Clinic, Department, Role
from app.core.auth.rbac import invalidate_rbac_cache
from app.core.auth.seed_rbac import seed_rbac
from app.database import async_session_maker


@pytest_asyncio.fixture
async def rbac_from_db(db_session: AsyncSession) -> AsyncGenerator[None, None]:
    settings.RBAC_FROM_DB = True
    try:
        invalidate_rbac_cache()
        await seed_rbac(db_session)
        yield
    finally:
        settings.RBAC_FROM_DB = False
        invalidate_rbac_cache()


@pytest_asyncio.fixture
async def two_departments(
    db_session: AsyncSession, test_clinic: Clinic
) -> tuple[Department, Department]:
    ortho = Department(id=uuid4(), clinic_id=test_clinic.id, name="Ortho")
    general = Department(id=uuid4(), clinic_id=test_clinic.id, name="General")
    db_session.add_all([ortho, general])
    await db_session.commit()
    return ortho, general


async def _create_user_in_department(
    client: AsyncClient,
    auth_headers: dict[str, str],
    *,
    email: str,
    role: str,
    department_id: str | None = None,
) -> dict:
    """Create a user and land them on ``role`` + ``department_id``.

    Always creates with the clinic-wide ``receptionist`` role first
    (``UserCreate`` has no ``department_id`` field, so a department-
    scoped ``role`` would be rejected at creation — see ADR 0046's
    documented two-step path). If ``role`` is department-scoped, the
    department is set in the *same* follow-up call that assigns it, so
    the confinement check sees the correct effective department.
    """
    created = await client.post(
        "/api/v1/auth/users",
        json={
            "email": email,
            "password": "Str0ngPassw0rd!!",
            "first_name": "Dept",
            "last_name": "Staff",
            "role": "receptionist",
        },
        headers=auth_headers,
    )
    assert created.status_code == 201, created.text
    user = created.json()["data"]

    payload: dict[str, str] = {}
    if role != "receptionist":
        payload["role"] = role
    if department_id is not None:
        payload["department_id"] = department_id
    if payload:
        updated = await client.put(
            f"/api/v1/auth/users/{user['id']}", json=payload, headers=auth_headers
        )
        assert updated.status_code == 200, updated.text
    return user


@pytest.mark.asyncio
async def test_create_department_scoped_role(
    client: AsyncClient,
    auth_headers: dict[str, str],
    two_departments: tuple[Department, Department],
    rbac_from_db: None,
) -> None:
    ortho, _ = two_departments
    resp = await client.post(
        "/api/v1/roles",
        json={
            "name": "ortho_front_desk",
            "permissions": ["patients.read"],
            "department_id": str(ortho.id),
        },
        headers=auth_headers,
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["data"]["department_id"] == str(ortho.id)


@pytest.mark.asyncio
async def test_system_role_cannot_be_department_scoped(
    db_session: AsyncSession,
    two_departments: tuple[Department, Department],
    rbac_from_db: None,
) -> None:
    """DB `CHECK` enforces this independent of any API path — try the
    raw model construction, not just the (API-level-only) 422."""
    ortho, _ = two_departments
    system_role = await db_session.scalar(
        select(Role).where(Role.clinic_id.is_(None), Role.name == "receptionist")
    )
    assert system_role is not None
    system_role.department_id = ortho.id
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


@pytest.mark.asyncio
async def test_role_department_must_belong_to_callers_own_clinic(
    client: AsyncClient,
    auth_headers: dict[str, str],
    db_session: AsyncSession,
    test_clinic: Clinic,
    rbac_from_db: None,
) -> None:
    """Scoping a role to a department in a *different* clinic is
    rejected — the department lookup is clinic-scoped, so a
    foreign-clinic department id resolves as not-found, not silently
    cross-clinic."""
    other_clinic = Clinic(id=uuid4(), name="Other Clinic", tax_id="B99999999")
    db_session.add(other_clinic)
    await db_session.flush()
    foreign_dept = Department(id=uuid4(), clinic_id=other_clinic.id, name="Foreign")
    db_session.add(foreign_dept)
    await db_session.commit()

    resp = await client.post(
        "/api/v1/roles",
        json={
            "name": "cross_clinic_attempt",
            "permissions": ["patients.read"],
            "department_id": str(foreign_dept.id),
        },
        headers=auth_headers,
    )
    assert resp.status_code == 422, resp.text


@pytest.mark.asyncio
async def test_assigning_scoped_role_to_mismatched_department_is_rejected(
    client: AsyncClient,
    auth_headers: dict[str, str],
    two_departments: tuple[Department, Department],
    rbac_from_db: None,
) -> None:
    ortho, general = two_departments
    role = await client.post(
        "/api/v1/roles",
        json={
            "name": "ortho_only",
            "permissions": ["patients.read"],
            "department_id": str(ortho.id),
        },
        headers=auth_headers,
    )
    assert role.status_code == 201, role.text

    # Staff member sits in General, not Ortho — assigning the
    # ortho-scoped role must fail even though the role itself is a
    # perfectly valid custom role in this clinic.
    user = await _create_user_in_department(
        client,
        auth_headers,
        email=f"gen-{uuid4().hex[:8]}@test.clinic",
        role="receptionist",
        department_id=str(general.id),
    )
    assign = await client.put(
        f"/api/v1/auth/users/{user['id']}",
        json={"role": "ortho_only"},
        headers=auth_headers,
    )
    assert assign.status_code == 422, assign.text


@pytest.mark.asyncio
async def test_assigning_scoped_role_with_matching_department_in_same_call_succeeds(
    client: AsyncClient,
    auth_headers: dict[str, str],
    two_departments: tuple[Department, Department],
    rbac_from_db: None,
) -> None:
    """Both role and department_id change in the *same* PUT — the
    effective, post-update department must be what's checked, not the
    membership's pre-update (unset) one."""
    ortho, _ = two_departments
    role = await client.post(
        "/api/v1/roles",
        json={
            "name": "ortho_combo",
            "permissions": ["patients.read"],
            "department_id": str(ortho.id),
        },
        headers=auth_headers,
    )
    assert role.status_code == 201, role.text

    user = await _create_user_in_department(
        client,
        auth_headers,
        email=f"combo-{uuid4().hex[:8]}@test.clinic",
        role="receptionist",
    )
    assign = await client.put(
        f"/api/v1/auth/users/{user['id']}",
        json={"role": "ortho_combo", "department_id": str(ortho.id)},
        headers=auth_headers,
    )
    assert assign.status_code == 200, assign.text
    assert assign.json()["data"]["department_id"] == str(ortho.id)


@pytest.mark.asyncio
async def test_moving_an_existing_holder_out_of_department_is_rejected(
    client: AsyncClient,
    auth_headers: dict[str, str],
    two_departments: tuple[Department, Department],
    rbac_from_db: None,
) -> None:
    """A role-unchanged request that only moves ``department_id`` must
    still be refused if it would strand a department-scoped role's
    holder outside that department."""
    ortho, general = two_departments
    role = await client.post(
        "/api/v1/roles",
        json={
            "name": "ortho_mover",
            "permissions": ["patients.read"],
            "department_id": str(ortho.id),
        },
        headers=auth_headers,
    )
    assert role.status_code == 201, role.text

    user = await _create_user_in_department(
        client,
        auth_headers,
        email=f"mover-{uuid4().hex[:8]}@test.clinic",
        role="ortho_mover",
        department_id=str(ortho.id),
    )
    move = await client.put(
        f"/api/v1/auth/users/{user['id']}",
        json={"department_id": str(general.id)},
        headers=auth_headers,
    )
    assert move.status_code == 422, move.text


@pytest.mark.asyncio
async def test_department_scoped_role_cannot_be_assigned_at_creation(
    client: AsyncClient,
    auth_headers: dict[str, str],
    two_departments: tuple[Department, Department],
    rbac_from_db: None,
) -> None:
    """UserCreate has no department_id field (documented gap, ADR 0046)
    — a brand-new membership always starts with department_id=None, so
    assigning a department-scoped role at creation must be rejected,
    not silently succeed with a mismatched (absent) department."""
    ortho, _ = two_departments
    role = await client.post(
        "/api/v1/roles",
        json={
            "name": "ortho_at_creation",
            "permissions": ["patients.read"],
            "department_id": str(ortho.id),
        },
        headers=auth_headers,
    )
    assert role.status_code == 201, role.text

    created = await client.post(
        "/api/v1/auth/users",
        json={
            "email": f"newhire-{uuid4().hex[:8]}@test.clinic",
            "password": "Str0ngPassw0rd!!",
            "first_name": "New",
            "last_name": "Hire",
            "role": "ortho_at_creation",
        },
        headers=auth_headers,
    )
    assert created.status_code == 422, created.text


@pytest.mark.asyncio
async def test_updating_role_department_is_rejected_while_members_assigned(
    client: AsyncClient,
    auth_headers: dict[str, str],
    two_departments: tuple[Department, Department],
    rbac_from_db: None,
) -> None:
    """Mirrors delete_role's own guard: changing scope out from under an
    existing holder is rejected, not silently applied."""
    ortho, general = two_departments
    role = await client.post(
        "/api/v1/roles",
        json={"name": "rescoping_attempt", "permissions": ["patients.read"]},
        headers=auth_headers,
    )
    assert role.status_code == 201, role.text
    role_id = role.json()["data"]["id"]

    await _create_user_in_department(
        client,
        auth_headers,
        email=f"holder-{uuid4().hex[:8]}@test.clinic",
        role="rescoping_attempt",
    )

    rescope = await client.put(
        f"/api/v1/roles/{role_id}",
        json={"department_id": str(general.id)},
        headers=auth_headers,
    )
    assert rescope.status_code == 409, rescope.text


@pytest.mark.asyncio
async def test_updating_role_department_succeeds_with_no_members(
    client: AsyncClient,
    auth_headers: dict[str, str],
    two_departments: tuple[Department, Department],
    rbac_from_db: None,
) -> None:
    ortho, general = two_departments
    role = await client.post(
        "/api/v1/roles",
        json={"name": "freely_rescoped", "permissions": ["patients.read"]},
        headers=auth_headers,
    )
    assert role.status_code == 201, role.text
    role_id = role.json()["data"]["id"]

    rescope = await client.put(
        f"/api/v1/roles/{role_id}",
        json={"department_id": str(ortho.id)},
        headers=auth_headers,
    )
    assert rescope.status_code == 200, rescope.text
    assert rescope.json()["data"]["department_id"] == str(ortho.id)

    widen_back = await client.put(
        f"/api/v1/roles/{role_id}",
        json={"department_id": None},
        headers=auth_headers,
    )
    assert widen_back.status_code == 200, widen_back.text
    assert widen_back.json()["data"]["department_id"] is None


@pytest.mark.asyncio
async def test_deleting_a_department_still_scoped_by_a_role_is_a_clean_409(
    client: AsyncClient,
    auth_headers: dict[str, str],
    two_departments: tuple[Department, Department],
    rbac_from_db: None,
) -> None:
    """RESTRICT must surface as a handled 409, not an unhandled 500 —
    and must not silently widen the role to clinic-wide."""
    ortho, _ = two_departments
    role = await client.post(
        "/api/v1/roles",
        json={
            "name": "keeps_ortho_alive",
            "permissions": ["patients.read"],
            "department_id": str(ortho.id),
        },
        headers=auth_headers,
    )
    assert role.status_code == 201, role.text

    delete_resp = await client.delete(f"/api/v1/departments/{ortho.id}", headers=auth_headers)
    assert delete_resp.status_code == 409, delete_resp.text

    # Confirm it genuinely wasn't deleted and the role's scope is intact.
    still_there = await client.get("/api/v1/departments", headers=auth_headers)
    assert str(ortho.id) in {d["id"] for d in still_there.json()["data"]}
    role_after = await client.get("/api/v1/roles", headers=auth_headers)
    scoped = next(r for r in role_after.json()["data"] if r["name"] == "keeps_ortho_alive")
    assert scoped["department_id"] == str(ortho.id)


@pytest.mark.asyncio
async def test_department_scoped_role_does_not_interact_with_admin_lockout(
    client: AsyncClient,
    auth_headers: dict[str, str],
    db_session: AsyncSession,
    two_departments: tuple[Department, Department],
    rbac_from_db: None,
) -> None:
    """A department-scoped custom role, even one granted broad
    permissions, is a different role *name* than the system ``admin``
    role the lockout guard counts — confirms this is a non-issue rather
    than asserting it from inspection alone."""
    ortho, _ = two_departments
    role = await client.post(
        "/api/v1/roles",
        json={
            "name": "ortho_super",
            "permissions": ["admin.users.write"],
            "department_id": str(ortho.id),
        },
        headers=auth_headers,
    )
    assert role.status_code == 201, role.text

    user = await _create_user_in_department(
        client,
        auth_headers,
        email=f"orthosuper-{uuid4().hex[:8]}@test.clinic",
        role="ortho_super",
        department_id=str(ortho.id),
    )
    # Deactivating this department-scoped-role holder must never be
    # blocked by the admin-lockout guard — it isn't the "admin" role.
    deactivate = await client.put(
        f"/api/v1/auth/users/{user['id']}",
        json={"is_active": False},
        headers=auth_headers,
    )
    assert deactivate.status_code == 200, deactivate.text


@pytest.mark.asyncio
async def test_concurrent_department_deletion_and_role_rescope_do_not_corrupt_state(
    db_session: AsyncSession,
    test_clinic: Clinic,
    two_departments: tuple[Department, Department],
    rbac_from_db: None,
) -> None:
    """Two real, independent connections: one tries to delete the
    department a role is scoped to, the other tries to rescope the role
    away from it at the same time. Whichever commits first must leave a
    consistent end state — either the department survives with the role
    still pointing at it, or the role is cleanly rescoped first and the
    department deletion then succeeds. Never a dangling/corrupted
    department_id."""
    ortho, general = two_departments
    role = Role(
        id=uuid4(),
        clinic_id=test_clinic.id,
        name="concurrent_scope_role",
        is_system=False,
        department_id=ortho.id,
    )
    db_session.add(role)
    await db_session.commit()
    role_id, ortho_id, general_id = role.id, ortho.id, general.id

    async def try_delete_department() -> str:
        async with async_session_maker() as session:
            try:
                dept = await session.get(Department, ortho_id)
                await session.delete(dept)
                await session.commit()
                return "deleted"
            except IntegrityError:
                await session.rollback()
                return "restricted"

    async def try_rescope_role() -> str:
        async with async_session_maker() as session:
            r = await session.get(Role, role_id)
            r.department_id = general_id
            await session.commit()
            return "rescoped"

    results = await asyncio.gather(try_delete_department(), try_rescope_role())
    assert set(results) <= {"deleted", "restricted", "rescoped"}

    async with async_session_maker() as session:
        final_role = await session.get(Role, role_id)
        if final_role.department_id == ortho_id:
            # The rescope lost the race (or didn't run first) — ortho
            # must still exist, uncorrupted.
            assert await session.get(Department, ortho_id) is not None
        else:
            # The rescope won — role now points at `general`, a real
            # department that still exists.
            assert final_role.department_id == general_id
