"""Department CRUD API (Phase 4 Batch 4).

Endpoints live under ``/api/v1/departments``, gated by
``admin.departments.read``/``write``. Staff assignment rides the
existing ``PUT /api/v1/auth/users/{user_id}`` endpoint's new
``department_id`` field.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.core.auth.models import ClinicMembership, Department, User
from app.core.auth.seed_rbac import seed_rbac


@pytest.fixture(autouse=True)
async def _seeded(db_session):
    await seed_rbac(db_session)
    return db_session


async def test_create_list_update_delete_department(client, auth_headers, test_clinic, db_session):
    created = await client.post(
        "/api/v1/departments", json={"name": "Ortodoncia"}, headers=auth_headers
    )
    assert created.status_code == 201
    dept_id = created.json()["data"]["id"]
    assert created.json()["data"]["member_count"] == 0

    listed = await client.get("/api/v1/departments", headers=auth_headers)
    assert listed.status_code == 200
    names = {d["name"] for d in listed.json()["data"]}
    assert "Ortodoncia" in names

    updated = await client.put(
        f"/api/v1/departments/{dept_id}",
        json={"name": "Ortodoncia y Estética"},
        headers=auth_headers,
    )
    assert updated.status_code == 200
    assert updated.json()["data"]["name"] == "Ortodoncia y Estética"

    deleted = await client.delete(f"/api/v1/departments/{dept_id}", headers=auth_headers)
    assert deleted.status_code == 204

    listed_after = await client.get("/api/v1/departments", headers=auth_headers)
    assert dept_id not in {d["id"] for d in listed_after.json()["data"]}


async def test_duplicate_department_name_is_409(client, auth_headers, test_clinic):
    await client.post("/api/v1/departments", json={"name": "Higiene"}, headers=auth_headers)
    dup = await client.post("/api/v1/departments", json={"name": "Higiene"}, headers=auth_headers)
    assert dup.status_code == 409


async def test_department_not_found_is_404(client, auth_headers, test_clinic):
    resp = await client.put(
        f"/api/v1/departments/{uuid4()}", json={"name": "x"}, headers=auth_headers
    )
    assert resp.status_code == 404


async def test_department_scoped_to_clinic(client, auth_headers, db_session, test_clinic):
    """A department created by one clinic is invisible/inaccessible from
    another — the authorization boundary stays the clinic, per the
    model's own docstring."""
    from app.core.auth.models import Clinic

    other_clinic = Clinic(
        id=uuid4(), name="Other Clinic", tax_id="B88800001", address={}, settings={}
    )
    db_session.add(other_clinic)
    await db_session.flush()
    other_dept = Department(id=uuid4(), clinic_id=other_clinic.id, name="Foreign Dept")
    db_session.add(other_dept)
    await db_session.commit()

    resp = await client.put(
        f"/api/v1/departments/{other_dept.id}", json={"name": "hijacked"}, headers=auth_headers
    )
    assert resp.status_code == 404

    listed = await client.get("/api/v1/departments", headers=auth_headers)
    assert other_dept.id not in {d["id"] for d in listed.json()["data"]}


async def test_assign_and_unassign_staff_to_department(
    client, auth_headers, test_clinic, db_session
):
    dept_resp = await client.post(
        "/api/v1/departments", json={"name": "Recepción"}, headers=auth_headers
    )
    dept_id = dept_resp.json()["data"]["id"]

    staff_user = User(
        id=uuid4(),
        email=f"staff-{uuid4().hex[:8]}@test.com",
        password_hash="x",
        first_name="Staff",
        last_name="Member",
    )
    db_session.add(staff_user)
    await db_session.flush()
    db_session.add(
        ClinicMembership(
            id=uuid4(), user_id=staff_user.id, clinic_id=test_clinic.id, role="receptionist"
        )
    )
    await db_session.commit()

    assign = await client.put(
        f"/api/v1/auth/users/{staff_user.id}",
        json={"department_id": dept_id},
        headers=auth_headers,
    )
    assert assign.status_code == 200
    assert assign.json()["data"]["department_id"] == dept_id

    members = await client.get("/api/v1/departments", headers=auth_headers)
    recepcion = next(d for d in members.json()["data"] if d["id"] == dept_id)
    assert recepcion["member_count"] == 1

    unassign = await client.put(
        f"/api/v1/auth/users/{staff_user.id}",
        json={"department_id": None},
        headers=auth_headers,
    )
    assert unassign.status_code == 200
    assert unassign.json()["data"]["department_id"] is None


async def test_assigning_a_foreign_department_is_422(client, auth_headers, test_clinic, db_session):
    from app.core.auth.models import Clinic

    other_clinic = Clinic(
        id=uuid4(), name="Other Clinic 2", tax_id="B88800002", address={}, settings={}
    )
    db_session.add(other_clinic)
    await db_session.flush()
    foreign_dept = Department(id=uuid4(), clinic_id=other_clinic.id, name="Foreign")
    db_session.add(foreign_dept)
    staff_user = User(
        id=uuid4(),
        email=f"staff2-{uuid4().hex[:8]}@test.com",
        password_hash="x",
        first_name="Staff",
        last_name="Two",
    )
    db_session.add(staff_user)
    await db_session.flush()
    db_session.add(
        ClinicMembership(
            id=uuid4(), user_id=staff_user.id, clinic_id=test_clinic.id, role="receptionist"
        )
    )
    await db_session.commit()

    resp = await client.put(
        f"/api/v1/auth/users/{staff_user.id}",
        json={"department_id": str(foreign_dept.id)},
        headers=auth_headers,
    )
    assert resp.status_code == 422


async def test_deleting_a_department_does_not_orphan_the_membership(
    client, auth_headers, test_clinic, db_session
):
    """ON DELETE SET NULL (models.py) — the member becomes unassigned,
    not left pointing at a dangling id or rejected."""
    dept_resp = await client.post(
        "/api/v1/departments", json={"name": "Temporal"}, headers=auth_headers
    )
    dept_id = dept_resp.json()["data"]["id"]
    staff_user = User(
        id=uuid4(),
        email=f"staff3-{uuid4().hex[:8]}@test.com",
        password_hash="x",
        first_name="Staff",
        last_name="Three",
    )
    db_session.add(staff_user)
    await db_session.flush()
    membership = ClinicMembership(
        id=uuid4(),
        user_id=staff_user.id,
        clinic_id=test_clinic.id,
        role="receptionist",
        department_id=dept_id,
    )
    db_session.add(membership)
    await db_session.commit()

    delete_resp = await client.delete(f"/api/v1/departments/{dept_id}", headers=auth_headers)
    assert delete_resp.status_code == 204

    await db_session.refresh(membership)
    assert membership.department_id is None
