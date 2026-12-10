"""Organization membership management (Phase 4 Batch 10, ADR 0048).

The new admin surface ADR 0048 §6 calls for: list/assign/revoke the two
seeded organization-system roles (``org_admin``, ``org_reporting_viewer``)
on ``organization_memberships``. Deliberately narrow, matching the ADR's
own scoping note — no organization-custom-role CRUD this increment, the
same "backend/system-roles first, custom later" precedent Batch 4/6 both
already established.

``GET /organizations/me`` has no permission gate beyond authentication —
it is how the frontend discovers which organizations the caller belongs
to at all (the switcher's data source), the organization-scoped
equivalent of ``/me``'s own clinic list.
"""

from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.events import EventType, event_bus
from app.core.schemas import ApiResponse
from app.database import get_db

from .dependencies import (
    OrganizationContext,
    get_current_user,
    get_organization_context,
    require_org_permission,
)
from .models import OrganizationMembership, Role, User
from .rbac import invalidate_rbac_cache
from .schemas import _validate_iana_timezone

router = APIRouter(prefix="/organizations", tags=["organizations"])

OrgRoleName = Literal["org_admin", "org_reporting_viewer"]


class MyOrganizationResponse(BaseModel):
    organization_id: UUID
    organization_name: str
    role: OrgRoleName


class OrganizationMemberResponse(BaseModel):
    membership_id: UUID
    user_id: UUID
    email: str
    full_name: str
    role: OrgRoleName


class OrganizationMemberCreate(BaseModel):
    email: str
    role: OrgRoleName


class OrganizationMemberUpdate(BaseModel):
    role: OrgRoleName


DateFormat = Literal["DD/MM/YYYY", "MM/DD/YYYY", "YYYY-MM-DD"]
TimeFormat = Literal["12h", "24h"]


class OrganizationRegionalSettingsResponse(BaseModel):
    organization_id: UUID
    timezone: str
    date_format: DateFormat
    time_format: TimeFormat


class OrganizationRegionalSettingsUpdate(BaseModel):
    """All-optional + ``exclude_unset`` (same convention as
    ``ClinicUpdate``) — a client PATCHes only the field it changed."""

    timezone: str | None = None
    date_format: DateFormat | None = None
    time_format: TimeFormat | None = None

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str | None) -> str | None:
        # No empty-string clear here, unlike Clinic.timezone's override —
        # Organization.timezone is mandatory (every organization must
        # have one), never optional.
        if value == "":
            raise ValueError("Organization timezone cannot be cleared, only changed")
        return _validate_iana_timezone(value)


async def _org_role_id(db: AsyncSession, role_name: OrgRoleName) -> UUID:
    role = (
        await db.execute(select(Role).where(Role.name == role_name, Role.scope == "organization"))
    ).scalar_one_or_none()
    if role is None:
        # Only reachable if seed_rbac() has never run against this DB —
        # both org-system roles are seeded unconditionally (migration
        # 0014 + seed_rbac.py's own idempotent reconcile).
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Organization role '{role_name}' is not seeded",
        )
    return role.id


async def _refuse_if_last_org_admin(db: AsyncSession, organization_id: UUID, user_id: UUID) -> None:
    """400 when ``user_id`` is the organization's only active ``org_admin``.

    Mirrors ``router.py``'s ``_refuse_if_last_admin`` exactly (ADR 0048's
    own flagged-open admin-lockout item, resolved here the same way):
    ``FOR UPDATE`` across the joined tables so two concurrent demotions
    can't both observe "someone else is still admin" and leave the
    organization with zero.
    """
    rows = (
        (
            await db.execute(
                select(OrganizationMembership.user_id)
                .join(Role, Role.id == OrganizationMembership.role_id)
                .join(User, User.id == OrganizationMembership.user_id)
                .where(
                    OrganizationMembership.organization_id == organization_id,
                    Role.name == "org_admin",
                    User.is_active.is_(True),
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    if not any(uid != user_id for uid in rows):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This is the organization's last org_admin: they can't be demoted or removed",
        )


async def _member_response(
    db: AsyncSession, membership: OrganizationMembership
) -> OrganizationMemberResponse:
    role = await db.get(Role, membership.role_id)
    user = membership.user
    return OrganizationMemberResponse(
        membership_id=membership.id,
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=role.name,  # type: ignore[arg-type]
    )


@router.get("/me", response_model=ApiResponse[list[MyOrganizationResponse]])
async def list_my_organizations(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[list[MyOrganizationResponse]]:
    """Every organization the caller holds an ``OrganizationMembership``
    in. The switcher's data source — intentionally ungated beyond
    authentication, the org-scoped equivalent of ``/me``'s clinic list."""
    rows = (
        (
            await db.execute(
                select(OrganizationMembership)
                .options(selectinload(OrganizationMembership.organization))
                .where(OrganizationMembership.user_id == current_user.id)
            )
        )
        .scalars()
        .all()
    )
    result = []
    for m in rows:
        role = await db.get(Role, m.role_id)
        result.append(
            MyOrganizationResponse(
                organization_id=m.organization_id,
                organization_name=m.organization.name,
                role=role.name,  # type: ignore[arg-type]
            )
        )
    return ApiResponse(data=result)


@router.get(
    "/regional-settings", response_model=ApiResponse[OrganizationRegionalSettingsResponse]
)
async def get_organization_regional_settings(
    ctx: Annotated[OrganizationContext, Depends(get_organization_context)],
    _: Annotated[None, Depends(require_org_permission("admin.organizations.read"))],
) -> ApiResponse[OrganizationRegionalSettingsResponse]:
    """The authoritative timezone/date-format/time-format source (date/time
    architecture program, Option 1) — ``ctx.organization`` is already
    loaded by ``get_organization_context``, no extra query needed."""
    org = ctx.organization
    return ApiResponse(
        data=OrganizationRegionalSettingsResponse(
            organization_id=org.id,
            timezone=org.timezone,
            date_format=org.date_format,
            time_format=org.time_format,
        )
    )


@router.put(
    "/regional-settings", response_model=ApiResponse[OrganizationRegionalSettingsResponse]
)
async def update_organization_regional_settings(
    data: OrganizationRegionalSettingsUpdate,
    ctx: Annotated[OrganizationContext, Depends(get_organization_context)],
    _: Annotated[None, Depends(require_org_permission("admin.organizations.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[OrganizationRegionalSettingsResponse]:
    """Update the organization's authoritative regional configuration.

    Every clinic that has no explicit ``timezone`` override inherits
    this immediately for any *future* wall-clock resolution — existing
    stored instants (appointments, invoices, ...) never move, since
    storage has always been UTC and this only changes which IANA zone a
    *subsequent* read resolves through. See
    ``docs/technical/date-time-architecture.md`` for the full timezone-
    change-behavior verification this relies on.
    """
    org = ctx.organization
    changes: dict[str, dict[str, str]] = {}
    for field, new_value in data.model_dump(exclude_unset=True).items():
        if new_value is None:
            continue
        old_value = getattr(org, field)
        if new_value != old_value:
            changes[field] = {"from": old_value, "to": new_value}
            setattr(org, field, new_value)

    if changes:
        await event_bus.publish(
            EventType.ORGANIZATION_SETTINGS_UPDATED,
            {
                "organization_id": str(ctx.organization_id),
                "changes": changes,
                "changed_by": str(ctx.user_id),
            },
            db=db,
        )
    await db.commit()
    await db.refresh(org)
    return ApiResponse(
        data=OrganizationRegionalSettingsResponse(
            organization_id=org.id,
            timezone=org.timezone,
            date_format=org.date_format,
            time_format=org.time_format,
        )
    )


@router.get("/members", response_model=ApiResponse[list[OrganizationMemberResponse]])
async def list_organization_members(
    ctx: Annotated[OrganizationContext, Depends(get_organization_context)],
    _: Annotated[None, Depends(require_org_permission("admin.organizations.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[list[OrganizationMemberResponse]]:
    rows = (
        (
            await db.execute(
                select(OrganizationMembership)
                .options(selectinload(OrganizationMembership.user))
                .where(OrganizationMembership.organization_id == ctx.organization_id)
            )
        )
        .scalars()
        .all()
    )
    result = [await _member_response(db, m) for m in rows]
    return ApiResponse(data=result)


@router.post(
    "/members",
    response_model=ApiResponse[OrganizationMemberResponse],
    status_code=status.HTTP_201_CREATED,
)
async def add_organization_member(
    data: OrganizationMemberCreate,
    ctx: Annotated[OrganizationContext, Depends(get_organization_context)],
    _: Annotated[None, Depends(require_org_permission("admin.organizations.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[OrganizationMemberResponse]:
    """Grant an existing user an organization-scoped role.

    Takes an email, not a ``user_id`` picker: the realistic case this
    increment serves is granting org-level access to someone who already
    has an account (usually already a clinic admin somewhere) — not
    onboarding a brand-new, clinic-less user, which stays out of scope
    per ADR 0048's own open items (no org-only signup/invite flow yet).
    """
    user = (await db.execute(select(User).where(User.email == data.email))).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No user with that email")

    existing = (
        await db.execute(
            select(OrganizationMembership).where(
                OrganizationMembership.organization_id == ctx.organization_id,
                OrganizationMembership.user_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This user already has an organization membership; update its role instead",
        )

    role_id = await _org_role_id(db, data.role)
    membership = OrganizationMembership(
        id=uuid4(), user_id=user.id, organization_id=ctx.organization_id, role_id=role_id
    )
    db.add(membership)
    await db.commit()
    invalidate_rbac_cache()
    await db.refresh(membership, attribute_names=["user"])
    return ApiResponse(data=await _member_response(db, membership))


async def _membership_or_404(
    db: AsyncSession, membership_id: UUID, organization_id: UUID
) -> OrganizationMembership:
    membership = await db.get(OrganizationMembership, membership_id)
    if membership is None or membership.organization_id != organization_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Membership not found")
    return membership


@router.put("/members/{membership_id}", response_model=ApiResponse[OrganizationMemberResponse])
async def update_organization_member(
    membership_id: UUID,
    data: OrganizationMemberUpdate,
    ctx: Annotated[OrganizationContext, Depends(get_organization_context)],
    _: Annotated[None, Depends(require_org_permission("admin.organizations.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[OrganizationMemberResponse]:
    membership = await _membership_or_404(db, membership_id, ctx.organization_id)
    current_role = await db.get(Role, membership.role_id)
    if current_role is not None and current_role.name == "org_admin" and data.role != "org_admin":
        await _refuse_if_last_org_admin(db, ctx.organization_id, membership.user_id)

    membership.role_id = await _org_role_id(db, data.role)
    await db.commit()
    invalidate_rbac_cache()
    await db.refresh(membership, attribute_names=["user"])
    return ApiResponse(data=await _member_response(db, membership))


@router.delete("/members/{membership_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_organization_member(
    membership_id: UUID,
    ctx: Annotated[OrganizationContext, Depends(get_organization_context)],
    _: Annotated[None, Depends(require_org_permission("admin.organizations.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    membership = await _membership_or_404(db, membership_id, ctx.organization_id)
    current_role = await db.get(Role, membership.role_id)
    if current_role is not None and current_role.name == "org_admin":
        await _refuse_if_last_org_admin(db, ctx.organization_id, membership.user_id)

    await db.delete(membership)
    await db.commit()
    invalidate_rbac_cache()
