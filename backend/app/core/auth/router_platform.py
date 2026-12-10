"""Platform administration provisioning (platform administration
foundation, 2026-12-10).

Minimal admin surface, per the product owner's explicit scoping: just
enough to provision/rotate platform admins (the chicken-and-egg first
``platform_owner`` is granted via the ``platform grant-owner`` CLI
bootstrap command instead — see ``app/cli/platform.py`` — never over
HTTP) and to carry the WhatsApp-quota admin endpoints a later,
separately authorized stage adds alongside these. No broader "SaaS
owner dashboard" ships here.

``GET /platform/me`` has no permission gate beyond authentication — it
is how the frontend discovers "is this user a platform admin at all,"
the platform-scoped equivalent of ``/me``'s own clinic list and
``GET /organizations/me``.
"""

from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.schemas import ApiResponse
from app.database import get_db

from .dependencies import (
    PlatformContext,
    get_current_user,
    get_platform_context,
    require_platform_permission,
)
from .models import PlatformAuditLog, PlatformMembership, Role, User
from .rbac import invalidate_rbac_cache

router = APIRouter(prefix="/platform", tags=["platform"])

PlatformRoleName = Literal["platform_owner", "platform_admin"]


class MyPlatformResponse(BaseModel):
    is_platform_admin: bool
    role: PlatformRoleName | None = None


class PlatformAdminResponse(BaseModel):
    membership_id: UUID
    user_id: UUID
    email: str
    full_name: str
    role: PlatformRoleName


class PlatformAdminCreate(BaseModel):
    email: str
    role: PlatformRoleName


class PlatformAdminUpdate(BaseModel):
    role: PlatformRoleName


async def _platform_role_id(db: AsyncSession, role_name: PlatformRoleName) -> UUID:
    role = (
        await db.execute(select(Role).where(Role.name == role_name, Role.scope == "platform"))
    ).scalar_one_or_none()
    if role is None:
        # Only reachable if seed_rbac() has never run against this DB —
        # both platform-system roles are seeded unconditionally
        # (migration 0019 + seed_rbac.py's own idempotent reconcile).
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Platform role '{role_name}' is not seeded",
        )
    return role.id


async def _refuse_if_last_platform_owner(db: AsyncSession, user_id: UUID) -> None:
    """400 when ``user_id`` is the platform's only active ``platform_owner``.

    Mirrors ``router_organizations.py``'s ``_refuse_if_last_org_admin``
    exactly (itself mirroring ``router.py``'s ``_refuse_if_last_admin``):
    ``FOR UPDATE`` across the joined tables so two concurrent demotions
    can't both observe "someone else is still owner" and leave the
    platform with zero. Unlike the organization version, there is no
    tenant id to scope by — there is exactly one platform.
    """
    rows = (
        (
            await db.execute(
                select(PlatformMembership.user_id)
                .join(Role, Role.id == PlatformMembership.role_id)
                .join(User, User.id == PlatformMembership.user_id)
                .where(Role.name == "platform_owner", User.is_active.is_(True))
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    if not any(uid != user_id for uid in rows):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This is the platform's last platform_owner: they can't be demoted or removed",
        )


async def _write_audit_log(
    db: AsyncSession,
    *,
    actor_user_id: UUID,
    action: str,
    details: dict,
) -> None:
    db.add(
        PlatformAuditLog(
            id=uuid4(),
            actor_user_id=actor_user_id,
            action=action,
            details=details,
        )
    )


async def _admin_response(
    db: AsyncSession, membership: PlatformMembership
) -> PlatformAdminResponse:
    role = await db.get(Role, membership.role_id)
    user = membership.user
    return PlatformAdminResponse(
        membership_id=membership.id,
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=role.name,  # type: ignore[arg-type]
    )


@router.get("/me", response_model=ApiResponse[MyPlatformResponse])
async def get_my_platform_membership(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[MyPlatformResponse]:
    """Whether the caller holds a ``PlatformMembership`` at all — the
    switcher/nav-visibility data source, ungated beyond authentication."""
    membership = (
        await db.execute(
            select(PlatformMembership).where(PlatformMembership.user_id == current_user.id)
        )
    ).scalar_one_or_none()
    if membership is None:
        return ApiResponse(data=MyPlatformResponse(is_platform_admin=False, role=None))
    role = await db.get(Role, membership.role_id)
    return ApiResponse(
        data=MyPlatformResponse(
            is_platform_admin=True,
            role=role.name if role is not None else None,  # type: ignore[arg-type]
        )
    )


@router.get("/admins", response_model=ApiResponse[list[PlatformAdminResponse]])
async def list_platform_admins(
    ctx: Annotated[PlatformContext, Depends(get_platform_context)],
    _: Annotated[None, Depends(require_platform_permission("platform.admins.manage"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[list[PlatformAdminResponse]]:
    rows = (
        (
            await db.execute(
                select(PlatformMembership).options(selectinload(PlatformMembership.user))
            )
        )
        .scalars()
        .all()
    )
    result = [await _admin_response(db, m) for m in rows]
    return ApiResponse(data=result)


@router.post(
    "/admins",
    response_model=ApiResponse[PlatformAdminResponse],
    status_code=status.HTTP_201_CREATED,
)
async def add_platform_admin(
    data: PlatformAdminCreate,
    ctx: Annotated[PlatformContext, Depends(get_platform_context)],
    _: Annotated[None, Depends(require_platform_permission("platform.admins.manage"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PlatformAdminResponse]:
    """Grant an existing user a platform-scoped role. Takes an email, not
    a ``user_id`` picker — same reasoning as ``add_organization_member``:
    the realistic case is provisioning someone who already has an
    account, not a brand-new signup flow."""
    user = (await db.execute(select(User).where(User.email == data.email))).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No user with that email")

    existing = (
        await db.execute(select(PlatformMembership).where(PlatformMembership.user_id == user.id))
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This user already has a platform membership; update its role instead",
        )

    role_id = await _platform_role_id(db, data.role)
    membership = PlatformMembership(id=uuid4(), user_id=user.id, role_id=role_id)
    db.add(membership)
    await _write_audit_log(
        db,
        actor_user_id=ctx.user_id,
        action="platform.admins.grant",
        details={"target_user_id": str(user.id), "role": data.role},
    )
    await db.commit()
    invalidate_rbac_cache()
    await db.refresh(membership, attribute_names=["user"])
    return ApiResponse(data=await _admin_response(db, membership))


async def _membership_or_404(db: AsyncSession, membership_id: UUID) -> PlatformMembership:
    membership = await db.get(PlatformMembership, membership_id)
    if membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Membership not found")
    return membership


@router.put("/admins/{membership_id}", response_model=ApiResponse[PlatformAdminResponse])
async def update_platform_admin(
    membership_id: UUID,
    data: PlatformAdminUpdate,
    ctx: Annotated[PlatformContext, Depends(get_platform_context)],
    _: Annotated[None, Depends(require_platform_permission("platform.admins.manage"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[PlatformAdminResponse]:
    membership = await _membership_or_404(db, membership_id)
    current_role = await db.get(Role, membership.role_id)
    from_role = current_role.name if current_role is not None else None
    if from_role == "platform_owner" and data.role != "platform_owner":
        await _refuse_if_last_platform_owner(db, membership.user_id)

    membership.role_id = await _platform_role_id(db, data.role)
    await _write_audit_log(
        db,
        actor_user_id=ctx.user_id,
        action="platform.admins.role_change",
        details={"target_user_id": str(membership.user_id), "from": from_role, "to": data.role},
    )
    await db.commit()
    invalidate_rbac_cache()
    await db.refresh(membership, attribute_names=["user"])
    return ApiResponse(data=await _admin_response(db, membership))


@router.delete("/admins/{membership_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_platform_admin(
    membership_id: UUID,
    ctx: Annotated[PlatformContext, Depends(get_platform_context)],
    _: Annotated[None, Depends(require_platform_permission("platform.admins.manage"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    membership = await _membership_or_404(db, membership_id)
    current_role = await db.get(Role, membership.role_id)
    if current_role is not None and current_role.name == "platform_owner":
        await _refuse_if_last_platform_owner(db, membership.user_id)

    await _write_audit_log(
        db,
        actor_user_id=ctx.user_id,
        action="platform.admins.revoke",
        details={
            "target_user_id": str(membership.user_id),
            "role": current_role.name if current_role is not None else None,
        },
    )
    await db.delete(membership)
    await db.commit()
    invalidate_rbac_cache()
