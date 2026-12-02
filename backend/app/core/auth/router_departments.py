"""Department CRUD endpoints (Phase 4 Batch 4).

``Department`` is an optional, location-scoped grouping of staff within
one clinic (see the model's own docstring in ``models.py``) — never an
authorization boundary on its own, so these endpoints never grant or
widen access beyond the caller's own ``ctx.clinic_id``. Staff assignment
to a department rides the existing ``PUT /auth/users/{user_id}``
endpoint's new ``department_id`` field, not a separate endpoint here —
a membership's department is one more attribute of that membership, the
same way its role already is.
"""

from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.schemas import ApiResponse
from app.database import get_db

from .dependencies import ClinicContext, get_clinic_context, require_permission
from .models import ClinicMembership, Department

router = APIRouter(prefix="/departments", tags=["departments"])


class DepartmentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class DepartmentUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class DepartmentResponse(BaseModel):
    id: UUID
    clinic_id: UUID
    name: str
    member_count: int = 0

    model_config = ConfigDict(from_attributes=True)


async def _department_or_404(db: AsyncSession, department_id: UUID, clinic_id: UUID) -> Department:
    dept = await db.get(Department, department_id)
    if dept is None or dept.clinic_id != clinic_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Department not found")
    return dept


async def _member_count(db: AsyncSession, department_id: UUID) -> int:
    return int(
        await db.scalar(
            select(func.count())
            .select_from(ClinicMembership)
            .where(ClinicMembership.department_id == department_id)
        )
        or 0
    )


@router.get("", response_model=ApiResponse[list[DepartmentResponse]])
async def list_departments(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("admin.departments.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[list[DepartmentResponse]]:
    """List the clinic's departments, each with its current member count."""
    rows = (
        (
            await db.execute(
                select(Department)
                .where(Department.clinic_id == ctx.clinic_id)
                .order_by(Department.name)
            )
        )
        .scalars()
        .all()
    )
    result = [
        DepartmentResponse(
            id=d.id, clinic_id=d.clinic_id, name=d.name, member_count=await _member_count(db, d.id)
        )
        for d in rows
    ]
    return ApiResponse(data=result)


@router.post(
    "", response_model=ApiResponse[DepartmentResponse], status_code=status.HTTP_201_CREATED
)
async def create_department(
    data: DepartmentCreate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("admin.departments.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[DepartmentResponse]:
    dept = Department(id=uuid4(), clinic_id=ctx.clinic_id, name=data.name)
    db.add(dept)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Department '{data.name}' already exists in this clinic",
        ) from exc
    return ApiResponse(
        data=DepartmentResponse(id=dept.id, clinic_id=dept.clinic_id, name=dept.name)
    )


@router.put("/{department_id}", response_model=ApiResponse[DepartmentResponse])
async def update_department(
    department_id: UUID,
    data: DepartmentUpdate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("admin.departments.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[DepartmentResponse]:
    dept = await _department_or_404(db, department_id, ctx.clinic_id)
    dept.name = data.name
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Department '{data.name}' already exists in this clinic",
        ) from exc
    return ApiResponse(
        data=DepartmentResponse(
            id=dept.id,
            clinic_id=dept.clinic_id,
            name=dept.name,
            member_count=await _member_count(db, dept.id),
        )
    )


@router.delete("/{department_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_department(
    department_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("admin.departments.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    """Delete a department. Never orphans a membership: ``ClinicMembership
    .department_id`` is ``ON DELETE SET NULL`` (models.py) — any member
    assigned to this department simply becomes unassigned, the same
    outcome an explicit unassign via ``PUT /auth/users/{id}`` would give.

    A department-*scoped role* is different (Phase 4 Batch 6, ADR 0046):
    ``roles.department_id`` is ``ON DELETE RESTRICT``, deliberately —
    silently promoting such a role to clinic-wide would violate "narrows,
    never widens." The caller must delete or reassign the role first;
    surfaced here as a clean 409, not an unhandled 500.
    """
    dept = await _department_or_404(db, department_id, ctx.clinic_id)
    try:
        await db.delete(dept)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Department is still scoped by a custom role; delete or reassign the role first",
        ) from exc
