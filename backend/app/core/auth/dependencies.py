"""Authentication dependencies for FastAPI."""

import hmac
from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from jwt import PyJWTError as JWTError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import settings
from app.core.auth.rbac import (
    has_permission_for,
    has_permission_for_org,
    has_permission_for_platform,
)
from app.core.log_context import set_request_context
from app.database import get_db

from .cookies import ACCESS_COOKIE, CSRF_COOKIE, CSRF_HEADER, SAFE_METHODS
from .models import (
    Clinic,
    ClinicMembership,
    Organization,
    OrganizationMembership,
    PlatformMembership,
    Role,
    User,
)
from .service import decode_token

# auto_error=False: a missing bearer header is not a 401 by itself any
# more — the session cookie is the other accepted credential (ADR 0023).
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)


async def get_auth_token(
    request: Request,
    bearer: Annotated[str | None, Depends(oauth2_scheme)],
) -> str:
    """The access token from ``Authorization: Bearer`` **or** the
    ``dp_access`` cookie (header wins).

    Cookie-authenticated *unsafe* requests must also echo the JS-readable
    ``dp_csrf`` cookie in ``X-CSRF-Token`` (double-submit, ADR 0023) —
    bearer clients (scripts, Zapier tokens, the e2e API context) are
    CSRF-immune by construction and skip the check.
    """
    if bearer:
        request.state.auth_via_cookie = False
        return bearer

    cookie_token = request.cookies.get(ACCESS_COOKIE)
    if cookie_token:
        if request.method.upper() not in SAFE_METHODS:
            header = request.headers.get(CSRF_HEADER, "")
            expected = request.cookies.get(CSRF_COOKIE, "")
            if not header or not expected or not hmac.compare_digest(header, expected):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="CSRF token missing or invalid",
                )
        request.state.auth_via_cookie = True
        return cookie_token

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )


class ClinicContext:
    """Context object containing current user and clinic."""

    def __init__(self, user: User, clinic: Clinic, role: str):
        self.user = user
        self.clinic = clinic
        self.role = role
        self.clinic_id = clinic.id
        self.user_id = user.id
        # Phase 2: every clinic belongs to an organization (migration
        # 0011 enforces NOT NULL) — resolved here, alongside clinic_id,
        # so a permission check that needs the organization scope reads
        # it from the same already-validated context, never a second,
        # separately-trusted lookup. getattr, not direct access: several
        # existing tests (test_rbac_database_switch.py,
        # test_rbac_step4.py) construct ClinicContext with a minimal
        # SimpleNamespace(id=...) stand-in for `clinic` — deliberately
        # (their own `# type: ignore[arg-type]`) — to exercise permission
        # logic without a full ORM Clinic. None is the correct value for
        # a context that was never resolved against a real, organization-
        # bearing Clinic in the first place.
        self.organization_id = getattr(clinic, "organization_id", None)


async def get_current_user(
    token: Annotated[str, Depends(get_auth_token)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> User:
    """Get current authenticated user from JWT token."""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    try:
        payload = decode_token(token)
        user_id = payload.get("sub")
        token_type = payload.get("type")
        token_version = payload.get("token_version", 0)

        if user_id is None or token_type != "access":
            raise credentials_exception

    except JWTError:
        raise credentials_exception

    # Fetch user from database
    result = await db.execute(select(User).where(User.id == UUID(user_id)))
    user = result.scalar_one_or_none()

    if user is None:
        raise credentials_exception

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive",
        )

    # Check token version for revocation
    if user.token_version != token_version:
        raise credentials_exception

    return user


async def get_clinic_context(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    clinic_id: UUID | None = None,
) -> ClinicContext:
    """Get clinic context for the current user.

    If clinic_id is not provided and the user has exactly one
    membership, that membership is used. If the user has more than
    one, clinic_id is required — silently defaulting to "the first
    membership" would resolve to whichever row the DB happens to
    return first (no deterministic order), letting a write land
    against the wrong clinic. Raises 403 if user doesn't have access
    to the requested clinic.
    """
    # Get user's clinic memberships; eager-load cabinets so downstream
    # ClinicResponse.model_validate doesn't trigger async lazy loads.
    # 2026-12-08: also eager-load organization — effective_timezone()
    # (core/utils/dates.py) needs clinic.organization loaded to resolve
    # the org-inherited timezone synchronously from an already-fetched
    # ClinicContext, without a second async round trip at every call site.
    from app.core.auth.models import Clinic as ClinicModel

    result = await db.execute(
        select(ClinicMembership)
        .options(
            selectinload(ClinicMembership.clinic).selectinload(ClinicModel.cabinets),
            selectinload(ClinicMembership.clinic).selectinload(ClinicModel.organization),
        )
        .where(ClinicMembership.user_id == current_user.id)
    )
    memberships = result.scalars().all()

    if not memberships:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User is not a member of any clinic",
        )

    # Find the requested clinic or use the first one
    if clinic_id:
        membership = next(
            (m for m in memberships if m.clinic_id == clinic_id),
            None,
        )
        if not membership:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User does not have access to this clinic",
            )
    elif len(memberships) > 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="clinic_id is required: this account has access to multiple clinics",
        )
    else:
        membership = memberships[0]

    # Bind clinic_id + user_id onto the per-request logging context so
    # every log line and event emitted inside this handler carries
    # them automatically (request_id was set by the middleware). Not
    # reset — the middleware drops the whole context at request end.
    set_request_context(clinic_id=membership.clinic.id, user_id=current_user.id)

    return ClinicContext(
        user=current_user,
        clinic=membership.clinic,
        role=membership.role,
    )


async def block_in_demo() -> None:
    """Reject the request on the public demo instance (DEMO_MODE=true).

    Guards operations that would lock out or break the shared demo for
    other visitors; the rest of the app stays fully interactive.
    """
    if settings.DEMO_MODE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This action is disabled on the public demo.",
        )


class OrganizationContext:
    """Organization-scoped sibling of :class:`ClinicContext` (Phase 4
    Batch 10, ADR 0048). Resolved from the caller's
    :class:`OrganizationMembership` rows only — never from
    :class:`ClinicMembership` — so a caller with an organization
    membership and zero clinic memberships anywhere still resolves one,
    the actual Model B motivating case."""

    def __init__(self, user: User, organization: Organization, role: str):
        self.user = user
        self.organization = organization
        self.organization_id = organization.id
        self.role = role
        self.user_id = user.id


async def get_organization_context(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    organization_id: UUID | None = None,
) -> OrganizationContext:
    """Get organization context for the current user.

    Mirrors :func:`get_clinic_context` exactly: if ``organization_id`` is
    not supplied and the user has exactly one ``OrganizationMembership``,
    that one is used; with more than one, ``organization_id`` is
    required (no deterministic "first" to silently default to); with
    zero, 403. Never derived from ``ClinicContext`` or any
    ``ClinicMembership`` — that is the whole point of this being a
    separate dependency (ADR 0048 §4's explicit non-goal: a
    ``ClinicMembership``/clinic role must never satisfy
    ``require_org_permission``, even an admin-wildcard one).
    """
    result = await db.execute(
        select(OrganizationMembership)
        .options(selectinload(OrganizationMembership.organization))
        .where(OrganizationMembership.user_id == current_user.id)
    )
    memberships = result.scalars().all()

    if not memberships:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User is not a member of any organization",
        )

    if organization_id:
        membership = next(
            (m for m in memberships if m.organization_id == organization_id),
            None,
        )
        if not membership:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User does not have access to this organization",
            )
    elif len(memberships) > 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="organization_id is required: this account has access to multiple organizations",
        )
    else:
        membership = memberships[0]

    role_row = await db.get(Role, membership.role_id)

    return OrganizationContext(
        user=current_user,
        organization=membership.organization,
        role=role_row.name if role_row is not None else "",
    )


def require_org_permission(permission: str) -> Callable:
    """FastAPI dependency factory requiring a specific organization-scoped
    permission. Same shape as :func:`require_permission`, checking
    :func:`has_permission_for_org` against :class:`OrganizationContext`
    instead of :class:`ClinicContext`.
    """

    async def permission_checker(
        ctx: Annotated[OrganizationContext, Depends(get_organization_context)],
        db: Annotated[AsyncSession, Depends(get_db)],
    ) -> None:
        if not await has_permission_for_org(db, ctx.organization_id, ctx.role, permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Permission denied: {permission}",
            )

    return permission_checker


class PlatformContext:
    """Platform-scoped sibling of :class:`OrganizationContext` (platform
    administration foundation, 2026-12-10). Resolved purely from the
    caller's :class:`PlatformMembership` — never from
    :class:`ClinicContext`/:class:`OrganizationContext` or any
    :class:`ClinicMembership`/:class:`OrganizationMembership` row. No
    ``*_id`` disambiguation parameter, unlike the clinic/organization
    contexts: there is exactly one platform, so there is nothing to pick
    between."""

    def __init__(self, user: User, role: str):
        self.user = user
        self.role = role
        self.user_id = user.id


async def get_platform_context(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PlatformContext:
    """Get platform context for the current user.

    403 when the caller has no :class:`PlatformMembership` row at all —
    this is the one place a clinic `admin` or organization `org_admin`
    wildcard role is deliberately never consulted (ADR 0048 §4's own
    non-goal, extended a third time): platform administration is not a
    privilege a tenant role can imply, it is its own disjoint scope.
    """
    membership = (
        await db.execute(
            select(PlatformMembership).where(PlatformMembership.user_id == current_user.id)
        )
    ).scalar_one_or_none()
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User is not a platform administrator",
        )

    role_row = await db.get(Role, membership.role_id)

    return PlatformContext(
        user=current_user,
        role=role_row.name if role_row is not None else "",
    )


def require_platform_permission(permission: str) -> Callable:
    """FastAPI dependency factory requiring a specific platform-scoped
    permission. Same shape as :func:`require_org_permission`, checking
    :func:`has_permission_for_platform` against :class:`PlatformContext`
    instead of :class:`OrganizationContext`.
    """

    async def permission_checker(
        ctx: Annotated[PlatformContext, Depends(get_platform_context)],
        db: Annotated[AsyncSession, Depends(get_db)],
    ) -> None:
        if not await has_permission_for_platform(db, ctx.role, permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Permission denied: {permission}",
            )

    return permission_checker


def require_permission(permission: str) -> Callable:
    """FastAPI dependency factory that requires a specific permission.

    Usage:
        @router.get("/patients")
        async def list_patients(
            ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
            _: Annotated[None, Depends(require_permission("clinical.patients.read"))],
        ):
            ...
    """

    async def permission_checker(
        ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
        db: Annotated[AsyncSession, Depends(get_db)],
    ) -> None:
        if not await has_permission_for(db, ctx.clinic_id, ctx.role, permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Permission denied: {permission}",
            )

    return permission_checker
