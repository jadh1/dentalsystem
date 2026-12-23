"""Authentication router with rate limiting."""

import logging
import secrets
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from jwt import PyJWTError as JWTError
from slowapi import Limiter
from slowapi.util import get_remote_address
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import settings
from app.core.events import EventType, event_bus
from app.core.plugins import module_registry
from app.core.schemas import ApiResponse, PaginatedApiResponse
from app.core.utils.dates import effective_timezone
from app.database import get_db

from . import rate_limit_storage
from .cookies import (
    ACCESS_COOKIE,
    CSRF_COOKIE,
    REFRESH_COOKIE,
    clear_session_cookies,
    new_csrf_token,
    set_session_cookies,
)
from .country_presets import COUNTRY_PRESETS, GENERIC, get_preset, tax_id_matches
from .dependencies import (
    ClinicContext,
    block_in_demo,
    get_clinic_context,
    get_current_user,
    require_permission,
)
from .models import Clinic, ClinicMembership, Department, Organization, Role, User
from .permissions import (
    CORE_PERMISSIONS,
    PROFESSIONAL_ROLES,
    ROLES,
    expand_permissions,
    permission_matches,
)
from .rbac import granted_permissions_for, resolve_role_id
from .schemas import (
    RESET_EMAIL_LOCALES,
    RESET_SUBJECT_BY_LOCALE,
    VERIFY_EMAIL_LOCALES,
    VERIFY_EMAIL_SUBJECT_BY_LOCALE,
    AuthResponse,
    ClinicMetadataResponse,
    ClinicMetadataUpdate,
    ClinicResponse,
    ClinicSearchResult,
    ForgotPasswordRequest,
    InviteLinkResponse,
    MeResponse,
    ProfessionalResponse,
    ResetPasswordRequest,
    SetPasswordRequest,
    SetupPresetsResponse,
    SetupStatusResponse,
    SystemSetup,
    TokenRefresh,
    TokenResponse,
    UserCreate,
    UserResponse,
    UserUpdate,
    UserWithRoleResponse,
    VerifyEmailRequest,
)
from .service import (
    RefreshTokenError,
    create_access_token,
    create_email_verification_token,
    create_invite_token,
    create_reset_token,
    decode_token,
    hash_password,
    issue_refresh_token,
    revoke_all_for_user,
    revoke_family,
    rotate_refresh_token,
    validate_password_strength,
    verify_password,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])
# Rate limiting is on everywhere except test runs (#530): a reachable
# non-production deploy (staging, preview, default compose on a public
# host, or a typo in ENVIRONMENT) otherwise has unbounded password
# brute force. pytest sets TESTING=true via conftest; CI e2e sets it in
# its .env (its specs log in far above 5/minute).
_limiter_enabled = not settings.TESTING
# Cross-replica fix (Q.25.4/Q.27): outside tests, count hits in the
# Postgres-backed storage (migration 0017) so N replicas share one
# authoritative counter per key instead of each counting independently.
# Tests keep slowapi's in-process MemoryStorage (storage_uri=None,
# the default) — existing tests that temporarily flip `limiter.enabled`
# (e.g. test_rate_limited_when_limiter_enabled) are calibrated against a
# fresh in-process counter and would become flaky against a durable
# cross-run Postgres counter that doesn't reset between pytest invocations.
_rate_limit_storage_uri = (
    None if settings.TESTING else f"{rate_limit_storage.STORAGE_SCHEME}://local"
)
limiter = Limiter(
    key_func=get_remote_address,
    enabled=_limiter_enabled,
    storage_uri=_rate_limit_storage_uri,
)


async def _role_is_valid_for_clinic(db: AsyncSession, clinic_id: UUID, role: str) -> bool:
    """A role name is valid if it's a system role or a custom role owned by
    ``clinic_id`` (issue #46 allows admins to assign clinic-created roles)."""
    if role in ROLES:
        return True
    if not settings.RBAC_FROM_DB:
        # The static grant map knows nothing about custom roles; assigning one
        # would lock the member out of everything.
        return False
    return (
        await db.execute(select(Role.id).where(Role.clinic_id == clinic_id, Role.name == role))
    ).scalars().first() is not None


async def _refresh_rate_key(request: Request) -> str:
    """Key the refresh limiter by user, not IP.

    A shared edge proxy (Cloudflare → Nuxt SSR → backend) collapses every
    real client to the same socket peer, so an IP-keyed limiter caps the
    whole tenant after a handful of refreshes. Decoding the refresh token
    here gives a per-user bucket; we fall back to the proxy-aware client
    IP if the body is missing or unreadable.
    """
    # The browser's cookie-only refresh sends no body: read the cookie
    # first, or ``request.json()`` raises and the cookie branch is skipped
    # (IP-keyed bucket shared by the whole tenant behind the proxy).
    token: str | None = request.cookies.get(REFRESH_COOKIE)
    try:
        if not token:
            body = await request.json()
            token = body.get("refresh_token") if isinstance(body, dict) else None
        if token:
            payload = decode_token(token)
            sub = payload.get("sub")
            if sub:
                return f"refresh:{sub}"
    except Exception:
        pass
    return get_remote_address(request)


async def _send_verification_email(user: User, locale: str | None = None) -> None:
    """Mint and send a SUB-B email-verification link. Best-effort.

    Called from account-creation and email-change paths; a send failure
    here must never fail the enclosing request — the user already has a
    working, if unverified, account, and can always use
    ``/resend-verification-email`` afterward.
    """
    token, _expires_at = create_email_verification_token(
        user.id, user.email, token_version=user.token_version
    )
    origins = settings.allowed_origins_list
    base = origins[0].rstrip("/") if origins else ""
    verify_url = f"{base}/verify-email?token={token}"
    resolved_locale = locale if locale in VERIFY_EMAIL_LOCALES else "en"

    from app.core.email.service import email_service

    try:
        await email_service.send_templated(
            to_email=user.email,
            template_key="email_verification",
            context={"user_name": user.full_name, "email": user.email, "verify_url": verify_url},
            subject=VERIFY_EMAIL_SUBJECT_BY_LOCALE[resolved_locale].format(
                product=settings.DENTISFLOW_PRODUCT_NAME
            ),
            locale=resolved_locale,
            to_name=user.full_name,
        )
    except Exception:  # noqa: BLE001 — never block the caller on a send failure
        logger.warning("Verification email failed to send", exc_info=True)


@router.get("/setup/status", response_model=ApiResponse[SetupStatusResponse])
async def setup_status(
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[SetupStatusResponse]:
    """Whether the system already has an account (drives the first-run wizard)."""
    count = await db.scalar(select(func.count()).select_from(User))
    return ApiResponse(data=SetupStatusResponse(initialized=bool(count)))


@router.get("/setup/presets", response_model=ApiResponse[SetupPresetsResponse])
async def setup_presets() -> ApiResponse[SetupPresetsResponse]:
    """Country presets for the first-run wizard (public — the wizard runs pre-auth)."""
    return ApiResponse(
        data=SetupPresetsResponse(
            countries=[p.to_dict() for p in COUNTRY_PRESETS.values()],
            fallback=GENERIC.to_dict(),
        )
    )


@router.post("/setup", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit("5/hour")
async def setup(
    request: Request,
    response: Response,
    data: SystemSetup,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> TokenResponse:
    """First-run: create the first admin account and its clinic, then log them in.

    Self-closing: once any user exists the system is initialized and this
    endpoint returns 409.
    """
    # ponytail: guard por count==0; una carrera entre dos setups simultáneos es
    # despreciable en un arranque de operador único. Subir a constraint/lock solo
    # si esto se vuelve multi-tenant self-serve.
    existing = await db.scalar(select(func.count()).select_from(User))
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="System already initialized",
        )

    is_valid, error_msg = validate_password_strength(data.admin_password)
    if not is_valid:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=error_msg,
        )

    # No country on the request → default to Lebanon (LB), not the old
    # Europe/Madrid/EUR "no country" fallback. An unknown/explicit country
    # still resolves through get_preset() → GENERIC as before.
    country = data.country or "LB"
    preset = get_preset(country)
    if not tax_id_matches(preset, data.clinic_tax_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid tax id format for {country} ({preset.tax_id_label})",
        )

    timezone = data.timezone or preset.timezone
    currency = data.currency or preset.currency
    language = data.language or preset.language
    clinic_settings: dict = {"communication_language": language, "country": country}

    address = {
        key: value
        for key, value in {
            "country": country,
            "street": data.clinic_street,
            "city": data.clinic_city,
            "postal_code": data.clinic_postal_code,
        }.items()
        if value
    }
    # Phase 2: every clinic belongs to an organization. A single-location
    # signup never sees this as a separate step — one Organization is
    # auto-created here, named after the clinic, exactly matching the
    # requirement that a single-location organization must work without
    # unnecessary configuration. An administrator can rename it, or add a
    # second location to it, independently afterward.
    #
    # base_currency must agree with the clinic's own `currency` below
    # (same bug class as the demo-seed fix in scripts/seed_demo.py,
    # test_seed_demo.py): leaving it unset falls back to the column's own
    # "USD" server default, which only coincidentally matches the default
    # country preset (LB → USD) — nearly every other country preset
    # resolves to a non-USD currency (country_presets.py), so a real
    # signup for e.g. Spain would seed an organization/clinic pair whose
    # currencies disagree, 422ing the very first payment with no explicit
    # currency.
    organization = Organization(name=data.clinic_name, base_currency=currency)
    db.add(organization)
    await db.flush()

    clinic = Clinic(
        organization_id=organization.id,
        name=data.clinic_name,
        tax_id=data.clinic_tax_id,
        timezone=timezone,
        currency=currency,
        address=address,
        settings=clinic_settings,
        logo=data.clinic_logo or None,
    )
    db.add(clinic)
    await db.flush()

    user = User(
        email=data.admin_email,
        password_hash=hash_password(data.admin_password),
        first_name=data.admin_first_name,
        last_name=data.admin_last_name,
    )
    db.add(user)
    await db.flush()

    db.add(
        ClinicMembership(
            user_id=user.id,
            clinic_id=clinic.id,
            role="admin",
            role_id=await resolve_role_id(db, clinic.id, "admin"),
            is_professional=data.admin_is_professional,
        )
    )
    await db.commit()

    # Modules seed their defaults (catalog + VAT preset, invoice series,
    # cabinet, weekly hours) in their own sessions. Awaited so the clinic is
    # ready on first login; handler failures are logged, never raised.
    await event_bus.publish(
        EventType.CLINIC_CREATED,
        {
            "clinic_id": str(clinic.id),
            "country": country,
            "currency": currency,
            "timezone": timezone,
            "language": language,
            "vat_preset": preset.vat_preset,
            "created_by": str(user.id),
            "source": "setup",
        },
    )

    await _send_verification_email(user, locale=language)

    return await _start_session(request, response, db, user, clinic.id)


@router.post("/login", response_model=TokenResponse)
@limiter.limit(lambda: settings.LOGIN_RATE_LIMIT)
async def login(
    request: Request,
    response: Response,
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> TokenResponse:
    """Login and get access tokens."""
    # Find user by email
    result = await db.execute(
        select(User)
        .options(selectinload(User.memberships))
        .where(func.lower(User.email) == form_data.username.strip().lower())
        # Rows written before addresses were lowercased can differ only by
        # case; the exact spelling wins, then the oldest account.
        .order_by((User.email == form_data.username.strip()).desc(), User.created_at)
        .limit(1)
    )
    user = result.scalar_one_or_none()

    if not user or not verify_password(form_data.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive",
        )

    # Get first clinic ID if user has any membership
    clinic_id = None
    if user.memberships:
        clinic_id = user.memberships[0].clinic_id

    return await _start_session(request, response, db, user, clinic_id)


def _client_ip(request: Request) -> str | None:
    """The peer as uvicorn resolved it — never the raw header (#623).

    This used to read ``X-Forwarded-For`` itself and take the leftmost
    entry, which is the one the client writes, so the ``client_ip``
    stored on a refresh family could be set to anything the caller
    liked. ``request.client.host`` is what uvicorn's proxy-headers
    middleware already settled using FORWARDED_ALLOW_IPS, and it is the
    same value the login rate limit keys on (``get_remote_address``), so
    the audit trail and the limiter can no longer disagree.
    """
    return request.client.host if request.client else None


async def _start_session(
    request: Request, response: Response, db: AsyncSession, user: User, clinic_id
) -> TokenResponse:
    """Issue a tracked refresh family + access token and set the session
    cookies (ADR 0023). The body still carries the pair for one release so
    bearer clients and the e2e API context keep working unchanged."""
    refresh_token, family_id = await issue_refresh_token(
        db, user, user_agent=request.headers.get("user-agent"), client_ip=_client_ip(request)
    )
    access_token = create_access_token(
        user.id, clinic_id=clinic_id, token_version=user.token_version, family_id=family_id
    )
    await db.commit()
    set_session_cookies(
        response,
        access_token=access_token,
        refresh_token=refresh_token,
        csrf_token=new_csrf_token(),
        request=request,
    )
    return TokenResponse(access_token=access_token, refresh_token=refresh_token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit("30/minute")
async def logout(
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    """End the session: revoke the refresh family, clear the cookies.

    Best-effort and always 204 — an already-expired access token must
    still clear the cookies so the browser lands cleanly on /login. The
    family comes from the access token's ``fam`` claim or the refresh
    cookie; a bearer client may also pass ``{"refresh_token": …}`` in
    the body.
    """
    candidates: list[str] = []
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        candidates.append(auth_header[7:])
    # Both session cookies carry ``fam``; the refresh one still does once
    # the browser has dropped the expired access cookie (max-age).
    for name in (ACCESS_COOKIE, REFRESH_COOKIE):
        if request.cookies.get(name):
            candidates.append(request.cookies[name])
    try:
        body = await request.json()
        if isinstance(body, dict) and body.get("refresh_token"):
            candidates.append(str(body["refresh_token"]))
    except Exception:  # noqa: BLE001 — no/invalid body is fine here
        pass

    for token in candidates:
        try:
            payload = decode_token(token)
        except JWTError:
            continue
        fam = payload.get("fam")
        if fam:
            await revoke_family(db, UUID(fam))
    await db.commit()
    clear_session_cookies(response)
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers=response.headers)


@router.post("/refresh", response_model=AuthResponse)
@limiter.limit("10/minute", key_func=_refresh_rate_key)
async def refresh_token(
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
    data: TokenRefresh | None = None,
) -> AuthResponse:
    """Rotate the refresh token and mint a new access token (ADR 0023).

    The refresh token comes from the JSON body (bearer clients) or the
    ``dp_refresh`` cookie (browser). The presented token is
    revoked and replaced; presenting a revoked one burns its family.
    """
    presented = (data.refresh_token if data else None) or request.cookies.get(REFRESH_COOKIE)
    if not presented:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token"
        )
    try:
        user, new_refresh_token, family_id = await rotate_refresh_token(
            db,
            presented,
            user_agent=request.headers.get("user-agent"),
            client_ip=_client_ip(request),
        )
    except RefreshTokenError as exc:
        await db.commit()  # persist a reuse-detection family revoke
        clear_session_cookies(response)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc))

    # Fetch memberships with clinics for response
    memberships_result = await db.execute(
        select(ClinicMembership)
        .options(selectinload(ClinicMembership.clinic))
        .where(ClinicMembership.user_id == user.id)
    )
    memberships = memberships_result.scalars().all()

    clinics = [
        ClinicResponse(
            id=m.clinic.id,
            name=m.clinic.name,
            role=m.role,
        )
        for m in memberships
    ]

    # Get first clinic ID for token
    clinic_id = None
    if memberships:
        clinic_id = memberships[0].clinic_id

    # New access token bound to the same family; cookies re-set.
    access_token = create_access_token(
        user.id,
        clinic_id=clinic_id,
        token_version=user.token_version,
        family_id=family_id,
    )
    await db.commit()
    # The CSRF token is per family, not per access token: keep the one the
    # browser already holds so tabs that captured it before this refresh
    # (or browsers without the CookieStore API) keep passing the gate.
    set_session_cookies(
        response,
        access_token=access_token,
        refresh_token=new_refresh_token,
        csrf_token=request.cookies.get(CSRF_COOKIE) or new_csrf_token(),
        request=request,
    )

    return AuthResponse(
        access_token=access_token,
        refresh_token=new_refresh_token,
        user=UserResponse.model_validate(user),
        clinics=clinics,
    )


@router.get("/me", response_model=ApiResponse[MeResponse])
async def get_me(
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[MeResponse]:
    """Get current user info, clinics, and permissions."""
    # Fetch memberships with clinics (+ each clinic's organization, for
    # the resolved display preferences below — effective_timezone is
    # sync and needs it already loaded).
    result = await db.execute(
        select(ClinicMembership)
        .options(selectinload(ClinicMembership.clinic).selectinload(Clinic.organization))
        .where(ClinicMembership.user_id == current_user.id)
    )
    memberships = result.scalars().all()

    clinics = [
        ClinicResponse(
            id=m.clinic.id,
            name=m.clinic.name,
            role=m.role,
        )
        for m in memberships
    ]

    # Compute effective permissions (use first clinic's role for MVP).
    # granted_permissions_for is flag-aware (DB when RBAC_FROM_DB is on,
    # static merged map otherwise) — one call covers both.
    permissions: list[str] = []
    timezone = "UTC"
    date_format = "DD/MM/YYYY"
    time_format = "12h"
    if memberships:
        role = memberships[0].role
        clinic = memberships[0].clinic
        all_perms = module_registry.get_all_permissions() + CORE_PERMISSIONS
        role_perms = await granted_permissions_for(db, clinic.id, role)
        permissions = expand_permissions(role_perms, all_perms)
        timezone = effective_timezone(clinic)
        if clinic.organization is not None:
            date_format = clinic.organization.date_format
            time_format = clinic.organization.time_format

    return ApiResponse(
        data=MeResponse(
            user=UserResponse.model_validate(current_user),
            clinics=clinics,
            permissions=permissions,
            timezone=timezone,
            date_format=date_format,
            time_format=time_format,
        )
    )


@router.get("/users", response_model=PaginatedApiResponse[UserWithRoleResponse])
async def list_users(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("admin.users.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PaginatedApiResponse[UserWithRoleResponse]:
    """List all users in the current clinic (admin only)."""
    # Fetch all memberships for this clinic with user data
    result = await db.execute(
        select(ClinicMembership)
        .options(selectinload(ClinicMembership.user))
        .where(ClinicMembership.clinic_id == ctx.clinic_id)
    )
    memberships = result.scalars().all()

    users = [
        UserWithRoleResponse(
            id=m.user.id,
            email=m.user.email,
            first_name=m.user.first_name,
            last_name=m.user.last_name,
            is_active=m.user.is_active,
            role=m.role,
            is_professional=m.is_professional,
            created_at=m.user.created_at.isoformat(),
            department_id=m.department_id,
            email_verified_at=m.user.email_verified_at,
        )
        for m in memberships
    ]

    return PaginatedApiResponse(
        data=users,
        total=len(users),
        page=1,
        page_size=len(users),
    )


@router.post(
    "/users", response_model=ApiResponse[UserResponse], status_code=status.HTTP_201_CREATED
)
async def create_user(
    data: UserCreate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("admin.users.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[UserResponse]:
    """Create a new user (admin only)."""
    # Resolve the target clinic. A caller may only create a membership in
    # a clinic they administer themselves — otherwise an admin of clinic A
    # could mint an admin membership in clinic B by passing its id.
    clinic_id = data.clinic_id if data.clinic_id else ctx.clinic_id
    if clinic_id != ctx.clinic_id:
        caller_is_admin = await db.execute(
            select(ClinicMembership.id)
            .where(
                ClinicMembership.user_id == ctx.user_id,
                ClinicMembership.clinic_id == clinic_id,
                ClinicMembership.role == "admin",
            )
            .limit(1)
        )
        if caller_is_admin.scalar_one_or_none() is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not administer the target clinic",
            )

    # Validate role (system role or a custom role owned by the target clinic).
    if not await _role_is_valid_for_clinic(db, clinic_id, data.role):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid role. Must be a system role ({', '.join(ROLES)}) or a custom role in this clinic.",
        )
    # The initial role assignment on a brand-new account is an
    # independent escalation route from update_user's — the target
    # doesn't exist yet, so there's no "cannot change your own role"
    # guard to route around (E5-dep.role_grant_confinement). The
    # caller's effective role is "admin" when targeting a clinic other
    # than ctx.clinic_id (proven by the membership check just above),
    # else ctx.role.
    caller_role_at_target = "admin" if clinic_id != ctx.clinic_id else ctx.role
    await _refuse_role_assignment_beyond_caller(db, clinic_id, caller_role_at_target, data.role)
    # Phase 4 Batch 6 (ADR 0046): UserCreate has no department_id field
    # (a pre-existing, documented gap — see the ADR), so a new membership
    # always starts with department_id=None. A department-scoped role can
    # therefore never be assigned at creation time; reject loudly here
    # rather than silently creating a membership whose role doesn't match
    # its (absent) department. The two-step path (create, then
    # update_user with both role and department_id) is the accepted way.
    await _refuse_department_scoped_role_outside_department(db, clinic_id, data.role, None)

    # Validate password strength (when given). Without a password the
    # account gets an unusable random hash until an invite link is consumed.
    if data.password is not None:
        is_valid, error_msg = validate_password_strength(data.password)
        if not is_valid:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=error_msg,
            )

    # Check if email already exists
    result = await db.execute(select(User.id).where(func.lower(User.email) == data.email).limit(1))
    if result.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )

    # Create user
    user = User(
        email=data.email,
        password_hash=hash_password(data.password or secrets.token_urlsafe(32)),
        first_name=data.first_name,
        last_name=data.last_name,
    )
    db.add(user)
    await db.flush()

    # Create clinic membership. Professional-ness defaults from the
    # role but is an independent axis — an admin can also practise.
    membership = ClinicMembership(
        user_id=user.id,
        clinic_id=clinic_id,
        role=data.role,
        role_id=await resolve_role_id(db, clinic_id, data.role),
        is_professional=(
            data.is_professional
            if data.is_professional is not None
            else data.role in PROFESSIONAL_ROLES
        ),
    )
    db.add(membership)
    await db.commit()

    await _send_verification_email(user)

    return ApiResponse(data=UserResponse.model_validate(user))


@router.post("/users/{user_id}/invite-link", response_model=ApiResponse[InviteLinkResponse])
async def create_user_invite_link(
    user_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("admin.users.write"))],
    __: Annotated[None, Depends(block_in_demo)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[InviteLinkResponse]:
    """Mint a one-time set-password token for a member of this clinic.

    Works for brand-new accounts (created without a password) and as an
    admin-driven password reset for existing ones. The link is a bearer
    secret: the client shows it once for the admin to copy / share.
    """
    result = await db.execute(
        select(User)
        .join(ClinicMembership, ClinicMembership.user_id == User.id)
        .where(User.id == user_id, ClinicMembership.clinic_id == ctx.clinic_id)
    )
    user = result.scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="User is inactive")

    token, expires_at = create_invite_token(user.id, token_version=user.token_version)
    return ApiResponse(data=InviteLinkResponse(token=token, expires_at=expires_at))


@router.post("/set-password", response_model=TokenResponse)
@limiter.limit("10/hour")
async def set_password_from_invite(
    request: Request,
    response: Response,
    data: SetPasswordRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> TokenResponse:
    """Consume an invite token: set the password and log the user in.

    Single use — bumping ``token_version`` invalidates the token (and any
    older session). Public endpoint, rate limited.
    """
    try:
        payload = decode_token(data.token)
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired link"
        ) from None
    if payload.get("type") != "invite" or not payload.get("sub"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid link")

    # Lock the row and re-read it: two requests carrying the same token would
    # otherwise both read version N, both pass and both commit N+1. The one
    # that waits sees the bumped version and gets the "used link" answer.
    result = await db.execute(
        select(User)
        .options(selectinload(User.memberships))
        .where(User.id == UUID(payload["sub"]))
        .with_for_update(of=User)
        .execution_options(populate_existing=True)
    )
    user = result.scalar_one_or_none()
    if user is None or not user.is_active or payload.get("token_version", 0) != user.token_version:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or used link")

    is_valid, error_msg = validate_password_strength(data.password)
    if not is_valid:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=error_msg)

    user.password_hash = hash_password(data.password)
    user.token_version += 1
    await db.commit()

    clinic_id = user.memberships[0].clinic_id if user.memberships else None
    return await _start_session(request, response, db, user, clinic_id)


# --- Self-service password recovery -------------------------------------

_FORGOT_PASSWORD_ACCEPTED_MESSAGE = "If that email is registered, a reset link has been sent to it."


def _is_migration_disabled(user: User) -> bool:
    """Accounts imported without a real password (comment in service.py)."""
    return user.password_hash.startswith("!migration_disabled:")


@router.post(
    "/forgot-password", response_model=ApiResponse[None], status_code=status.HTTP_202_ACCEPTED
)
@limiter.limit("5/hour")
async def forgot_password(
    request: Request,
    data: ForgotPasswordRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[None]:
    """Request a password-reset email. Public, unauthenticated.

    Every branch — unknown email, inactive account, migration-disabled
    account, email-delivery failure, success — answers the exact same
    202 with the exact same body. No branch may return a different
    status code or message; that would let a caller enumerate accounts.
    """
    result = await db.execute(
        select(User)
        .where(func.lower(User.email) == data.email.strip().lower())
        .order_by((User.email == data.email.strip()).desc(), User.created_at)
        .limit(1)
    )
    user = result.scalar_one_or_none()

    eligible = user is not None and user.is_active and not _is_migration_disabled(user)
    logger.info("Password reset requested (eligible=%s)", eligible)

    if eligible and user is not None:
        token, _expires_at = create_reset_token(user.id, token_version=user.token_version)
        origins = settings.allowed_origins_list
        base = origins[0].rstrip("/") if origins else ""
        reset_url = f"{base}/reset-password?token={token}"
        locale = data.locale if data.locale in RESET_EMAIL_LOCALES else "en"

        from app.core.email.service import email_service

        try:
            await email_service.send_templated(
                to_email=user.email,
                template_key="password_reset",
                context={"user_name": user.full_name, "reset_url": reset_url},
                subject=RESET_SUBJECT_BY_LOCALE[locale].format(
                    product=settings.DENTISFLOW_PRODUCT_NAME
                ),
                locale=locale,
                to_name=user.full_name,
            )
        except Exception:  # noqa: BLE001 — a send failure must never leak out
            logger.warning("Password reset email failed to send", exc_info=True)

    return ApiResponse(data=None, message=_FORGOT_PASSWORD_ACCEPTED_MESSAGE)


@router.post("/reset-password", response_model=ApiResponse[None])
@limiter.limit("10/hour")
async def reset_password(
    request: Request,
    data: ResetPasswordRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[None]:
    """Consume a reset token: set a new password. No auto-login.

    Single use — bumping ``token_version`` invalidates the token, every
    other outstanding access/refresh session, and any second outstanding
    reset token for the same account (they share the pre-bump version).
    Public endpoint, rate limited.
    """
    try:
        payload = decode_token(data.token)
    except JWTError:
        logger.warning("Password reset: invalid or expired token presented")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired link"
        ) from None
    if payload.get("type") != "reset" or not payload.get("sub"):
        logger.warning("Password reset: wrong-purpose or malformed token presented")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid link")

    # Lock the row and re-read it — mirrors /set-password's race guard
    # (test_set_password_race.py): two requests on the same token must not
    # both read version N and both commit N+1.
    result = await db.execute(
        select(User)
        .where(User.id == UUID(payload["sub"]))
        .with_for_update(of=User)
        .execution_options(populate_existing=True)
    )
    user = result.scalar_one_or_none()
    if user is None or not user.is_active or payload.get("token_version", 0) != user.token_version:
        logger.warning("Password reset: used, expired-by-version, or inactive-account token")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or used link")

    is_valid, error_msg = validate_password_strength(data.password)
    if not is_valid:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=error_msg)

    user.password_hash = hash_password(data.password)
    user.token_version += 1
    await revoke_all_for_user(db, user.id)
    await db.commit()
    logger.info("Password reset completed for user %s", user.id)

    return ApiResponse(data=None, message="Your password has been changed. Please sign in again.")


# --- Email verification (SUB-B) -------------------------------------------


@router.post("/verify-email", response_model=ApiResponse[None])
@limiter.limit("10/hour")
async def verify_email(
    request: Request,
    data: VerifyEmailRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[None]:
    """Consume an email-verification token. Public, rate limited.

    Idempotent: verifying an already-verified address just returns
    success. The token's ``email`` claim must match the account's
    *current* email — a link sent to an address the user has since
    changed away from must not verify the new one.
    """
    try:
        payload = decode_token(data.token)
    except JWTError:
        logger.warning("Email verification: invalid or expired token presented")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired link"
        ) from None
    if payload.get("type") != "verify_email" or not payload.get("sub"):
        logger.warning("Email verification: wrong-purpose or malformed token presented")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid link")

    user = (
        await db.execute(select(User).where(User.id == UUID(payload["sub"])))
    ).scalar_one_or_none()
    if (
        user is None
        or not user.is_active
        or payload.get("token_version", 0) != user.token_version
        or payload.get("email") != user.email
    ):
        logger.warning("Email verification: stale, revoked, or email-mismatched token presented")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or used link")

    if user.email_verified_at is None:
        user.email_verified_at = datetime.now(UTC)
        await db.commit()
        logger.info("Email verified for user %s", user.id)

    return ApiResponse(data=None, message="Email address confirmed.")


@router.post("/resend-verification-email", response_model=ApiResponse[None])
@limiter.limit("3/hour")
async def resend_verification_email(
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
) -> ApiResponse[None]:
    """Re-send the verification link for the caller's own account."""
    if current_user.email_verified_at is not None:
        return ApiResponse(data=None, message="This email address is already confirmed.")

    await _send_verification_email(current_user)
    return ApiResponse(data=None, message="Verification email sent.")


async def _refuse_if_last_admin(db: AsyncSession, clinic_id: UUID, user_id: UUID) -> None:
    """400 when ``user_id`` is the clinic's only active admin.

    Called before demoting, deactivating or removing an admin. An admin can't
    target themselves, so this matters for a custom role holding
    ``admin.users.write`` (#556). An inactive admin can't log in, so they don't
    count as remaining.

    E5-dep.admin_lockout_race: this was a check-then-act TOCTOU race — a
    plain unlocked count, with the actual role/active-flag mutation
    committed later in the same request. Two different admins demoted
    concurrently could each see "the other is still active", both pass,
    and leave the clinic with zero admins. ``FOR UPDATE`` (not
    ``SKIP LOCKED`` — this is a mutual-exclusion gate, not a claim queue;
    the loser must block then recheck, not skip) locks the clinic's
    admin membership rows so the second caller blocks until the first
    commits, then re-reads the post-commit state: under Postgres READ
    COMMITTED, a blocked ``FOR UPDATE`` re-evaluates the row's WHERE
    match once the lock clears, so a just-demoted admin's row correctly
    drops out of the result instead of still counting as remaining.
    Verified with two real concurrent connections in
    ``test_admin_lockout_concurrency.py``, not asserted by inspection.

    Locks **both** joined tables, deliberately not scoped to
    ``of=ClinicMembership`` alone: caught by that same test suite under
    real full-regression load (narrow race window, passed by luck in
    isolation) — deactivation mutates ``User.is_active``, a different
    table than the role-change/deletion paths, which mutate
    ``ClinicMembership`` itself. A lock on ``ClinicMembership`` only
    does nothing to serialize a concurrent ``User.is_active`` write; the
    two deactivating transactions never actually blocked each other.
    Locking every table the ``WHERE`` clause reads is what makes the
    guard correct for every mutation it protects, not just some of
    them.
    """
    rows = (
        (
            await db.execute(
                select(ClinicMembership.user_id)
                .join(User, User.id == ClinicMembership.user_id)
                .where(
                    ClinicMembership.clinic_id == clinic_id,
                    ClinicMembership.role == "admin",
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
            detail="This is the clinic's last admin: they can't be demoted, deactivated or removed",
        )


async def _refuse_if_deactivation_would_orphan_any_clinic(db: AsyncSession, user_id: UUID) -> None:
    """400 when globally deactivating ``user_id`` would leave ANY clinic
    they administer without an active admin — not just the acting
    clinic (E5-dep.admin_lockout_cross_clinic). ``User.is_active`` is a
    single global column; a multi-clinic admin's deactivation from one
    clinic's panel must not silently orphan a different clinic the
    acting admin has no visibility into. Ordered by ``clinic_id`` for a
    consistent lock-acquisition order across concurrent calls that
    might share clinics — avoids a deadlock between two such checks
    walking the same clinic pair in opposite order.
    """
    admin_clinics = (
        (
            await db.execute(
                select(ClinicMembership.clinic_id)
                .where(ClinicMembership.user_id == user_id, ClinicMembership.role == "admin")
                .order_by(ClinicMembership.clinic_id)
            )
        )
        .scalars()
        .all()
    )
    for clinic_id in admin_clinics:
        await _refuse_if_last_admin(db, clinic_id, user_id)


async def _refuse_department_scoped_role_outside_department(
    db: AsyncSession, clinic_id: UUID, role_name: str, target_department_id: UUID | None
) -> None:
    """422 when ``role_name`` is department-scoped (ADR 0046) and
    ``target_department_id`` doesn't match the role's own department.

    A department-scoped custom role can never be assigned to a
    membership outside that department — this is the confinement half
    of ADR 0046 (the other half, role creation/update, lives in
    ``router_roles.py``). System roles (``clinic_id IS NULL``) are
    never department-scoped (DB `CHECK`), so this is a no-op for them.
    """
    role = (
        (await db.execute(select(Role).where(Role.clinic_id == clinic_id, Role.name == role_name)))
        .scalars()
        .first()
    )
    if role is None or role.department_id is None:
        return
    if role.department_id != target_department_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Role '{role_name}' is scoped to a specific department; "
            "the member's own department must match",
        )


async def _refuse_role_assignment_beyond_caller(
    db: AsyncSession, clinic_id: UUID, caller_role: str, role_name: str
) -> None:
    """400 when assigning ``role_name`` would hand the target more than
    the acting caller's own effective grants, *in* ``clinic_id`` —
    the confinement principle applied at the actual delegation point
    (E5-dep.role_grant_confinement). Same resolver/matcher as
    ``router_roles.py``'s own confinement check; a real admin's own
    grants include ``"*"``, so legitimate full-admin delegation is
    unaffected.

    Takes ``clinic_id``/``caller_role`` explicitly rather than a
    ``ClinicContext`` — ``create_user`` can target a *different*
    clinic than ``ctx.clinic_id`` (one the caller also administers),
    where the caller's effective role is not ``ctx.role``.
    """
    target_grants = await granted_permissions_for(db, clinic_id, role_name)
    caller_grants = await granted_permissions_for(db, clinic_id, caller_role)
    uncovered = [
        g for g in target_grants if not any(permission_matches(g, c) for c in caller_grants)
    ]
    if uncovered:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot assign a role granting permission(s) you do not hold: {', '.join(sorted(uncovered))}",
        )


@router.put("/users/{user_id}", response_model=ApiResponse[UserWithRoleResponse])
async def update_user(
    user_id: UUID,
    data: UserUpdate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("admin.users.write"))],
    __: Annotated[None, Depends(block_in_demo)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[UserWithRoleResponse]:
    """Update a user in the current clinic (admin only)."""
    # Verify user belongs to this clinic
    result = await db.execute(
        select(ClinicMembership)
        .options(selectinload(ClinicMembership.user))
        .where(ClinicMembership.user_id == user_id)
        .where(ClinicMembership.clinic_id == ctx.clinic_id)
    )
    membership = result.scalar_one_or_none()

    if not membership:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found in this clinic",
        )

    user = membership.user

    # Prevent admin from deactivating themselves
    if data.is_active is False and user.id == ctx.user_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot deactivate your own account",
        )

    # Validate role if provided (system role or a custom role in this clinic)
    if data.role is not None and not await _role_is_valid_for_clinic(db, ctx.clinic_id, data.role):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid role. Must be a system role ({', '.join(ROLES)}) or a custom role in this clinic.",
        )

    # Check email uniqueness if changing email
    email_changed = data.email is not None and data.email != user.email
    if email_changed:
        email_check = await db.execute(
            select(User.id).where(func.lower(User.email) == data.email, User.id != user.id).limit(1)
        )
        if email_check.scalar_one_or_none():
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Email already registered",
            )
        user.email = data.email
        # SUB-B: a verified claim on the old address says nothing about the
        # new one — reset and re-send, same as any "confirm your new email"
        # flow.
        user.email_verified_at = None

    # Update user fields
    if data.first_name is not None:
        user.first_name = data.first_name
    if data.last_name is not None:
        user.last_name = data.last_name
    if data.is_active is not None:
        if data.is_active is False and user.is_active and membership.role == "admin":
            # Global flag, not clinic-scoped — check every clinic this
            # user administers, not just ctx.clinic_id (E5-dep.admin_lockout_cross_clinic).
            await _refuse_if_deactivation_would_orphan_any_clinic(db, user.id)
        user.is_active = data.is_active
        # Increment token version to invalidate existing tokens when deactivating
        if not data.is_active:
            user.token_version += 1

    # Phase 4 Batch 4: staff assignment to a department. "omitted" vs
    # "explicit null" both decode to None on the field itself, so the
    # field-presence check is what distinguishes "leave unchanged" from
    # "unassign" — same shape patients.update_patient's own docstring
    # describes for its own nullable fields. Resolved before the role
    # block below (Phase 4 Batch 6, ADR 0046): a department-scoped
    # role's assignment check must see this request's *final* department
    # — including a department change made in the very same call — not
    # the membership's pre-update value.
    if "department_id" in data.model_fields_set:
        if data.department_id is not None:
            dept = await db.get(Department, data.department_id)
            if dept is None or dept.clinic_id != ctx.clinic_id:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Department not found in this clinic",
                )
        effective_department_id = data.department_id
    else:
        effective_department_id = membership.department_id

    # Update role in membership
    if data.role is not None and data.role != membership.role:
        # Prevent admins from demoting themselves out of the role.
        if user.id == ctx.user_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot change your own role",
            )
        if membership.role == "admin":
            await _refuse_if_last_admin(db, ctx.clinic_id, user.id)
        await _refuse_role_assignment_beyond_caller(db, ctx.clinic_id, ctx.role, data.role)
        membership.role = data.role
        membership.role_id = await resolve_role_id(db, membership.clinic_id, data.role)

    # Phase 4 Batch 6 (ADR 0046): re-check department-scope compatibility
    # whenever *either* the role or the department changed this request
    # — covers both directions: assigning a department-scoped role to a
    # mismatched department (data.role changed), and moving an existing
    # department-scoped-role holder to a different department without
    # touching their role at all (only department_id changed).
    if data.role is not None or "department_id" in data.model_fields_set:
        await _refuse_department_scoped_role_outside_department(
            db, ctx.clinic_id, membership.role, effective_department_id
        )

    # Explicit flag wins; a role-only change re-derives it so switching
    # someone to dentist keeps them schedulable without a second click.
    if data.is_professional is not None:
        membership.is_professional = data.is_professional
    elif data.role is not None:
        membership.is_professional = data.role in PROFESSIONAL_ROLES

    if "department_id" in data.model_fields_set:
        membership.department_id = data.department_id

    await db.commit()
    await db.refresh(user)
    await db.refresh(membership)

    if email_changed:
        await _send_verification_email(user)

    return ApiResponse(
        data=UserWithRoleResponse(
            id=user.id,
            email=user.email,
            first_name=user.first_name,
            last_name=user.last_name,
            is_active=user.is_active,
            role=membership.role,
            is_professional=membership.is_professional,
            created_at=user.created_at.isoformat(),
            department_id=membership.department_id,
            email_verified_at=user.email_verified_at,
        )
    )


@router.get("/professionals", response_model=PaginatedApiResponse[ProfessionalResponse])
async def list_professionals(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("agenda.appointments.read"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PaginatedApiResponse[ProfessionalResponse]:
    """List professionals (members with ``is_professional``) in the current clinic."""
    # Professional-ness is a membership flag, not a role — an admin who
    # also practises shows up here too (defaults to true for
    # dentist/hygienist).
    result = await db.execute(
        select(ClinicMembership)
        .options(selectinload(ClinicMembership.user))
        .where(
            ClinicMembership.clinic_id == ctx.clinic_id,
            ClinicMembership.is_professional.is_(True),
        )
    )
    memberships = result.scalars().all()

    professionals = [
        ProfessionalResponse(
            id=m.user.id,
            email=m.user.email,
            first_name=m.user.first_name,
            last_name=m.user.last_name,
            role=m.role,
        )
        for m in memberships
        if m.user.is_active
    ]

    return PaginatedApiResponse(
        data=professionals,
        total=len(professionals),
        page=1,
        page_size=len(professionals),
    )


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    user_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("admin.users.write"))],
    __: Annotated[None, Depends(block_in_demo)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    """Remove a user from the current clinic (admin only).

    This removes the clinic membership but does not delete the user account.
    """
    # Prevent admin from removing themselves
    if user_id == ctx.user_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot remove yourself from the clinic",
        )

    # Verify user belongs to this clinic
    result = await db.execute(
        select(ClinicMembership)
        .where(ClinicMembership.user_id == user_id)
        .where(ClinicMembership.clinic_id == ctx.clinic_id)
    )
    membership = result.scalar_one_or_none()

    if not membership:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found in this clinic",
        )

    if membership.role == "admin":
        await _refuse_if_last_admin(db, ctx.clinic_id, user_id)

    await db.delete(membership)
    await db.commit()


# --- Clinic metadata (B.5: moved from clinical module) ------------------


@router.get("/clinics", response_model=PaginatedApiResponse[ClinicMetadataResponse])
async def list_user_clinics(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
) -> PaginatedApiResponse[ClinicMetadataResponse]:
    """List the caller's active clinic with full metadata + cabinets."""
    clinics = [ClinicMetadataResponse.model_validate(ctx.clinic)]
    return PaginatedApiResponse(
        data=clinics,
        total=len(clinics),
        page=1,
        page_size=len(clinics),
    )


@router.get("/clinics/search", response_model=ApiResponse[list[ClinicSearchResult]])
async def search_clinics(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("patients.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
    q: str = Query(min_length=2, max_length=100),
) -> ApiResponse[list[ClinicSearchResult]]:
    """Find a clinic by (partial, case-insensitive) name — the picker
    behind Phase 4 Batch 3's cross-location access grant, which needs to
    name a target clinic that is deliberately **not** restricted to the
    caller's own organization (`test_a_grant_for_one_clinic_does_not_grant
    _access_at_another`'s own docstring: "regardless of organization
    boundaries"). Gated on `patients.write` — the same permission the
    grant endpoint itself requires, since this search has no purpose
    other than feeding that picker. Returns id + name only (`ClinicSearchResult`)
    — never tax_id/address/phone, so this can't double as a way to look
    up another business's details. The caller's own clinic is excluded
    (you don't need to search for yourself to grant cross-location access
    to yourself).

    Registered before `/clinics/{clinic_id}` deliberately — a static
    path must come before a parameterized one with the same prefix, or
    Starlette tries to parse "search" as a UUID path parameter and 422s.
    """
    result = await db.execute(
        select(Clinic)
        .where(Clinic.id != ctx.clinic_id, func.lower(Clinic.name).contains(q.lower()))
        .order_by(Clinic.name)
        .limit(20)
    )
    clinics = result.scalars().all()
    return ApiResponse(data=[ClinicSearchResult.model_validate(c) for c in clinics])


@router.get("/clinics/{clinic_id}", response_model=ApiResponse[ClinicMetadataResponse])
async def get_clinic_metadata(
    clinic_id: UUID,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
) -> ApiResponse[ClinicMetadataResponse]:
    """Get clinic details."""
    if ctx.clinic_id != clinic_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied to this clinic",
        )
    return ApiResponse(data=ClinicMetadataResponse.model_validate(ctx.clinic))


@router.put("/clinics", response_model=ApiResponse[ClinicMetadataResponse])
async def update_clinic_metadata(
    data: ClinicMetadataUpdate,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("admin.clinic.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[ClinicMetadataResponse]:
    """Update clinic info (admin only)."""
    clinic = ctx.clinic

    if data.name is not None:
        clinic.name = data.name
    if data.tax_id is not None:
        clinic.tax_id = data.tax_id
    if data.legal_name is not None:
        clinic.legal_name = data.legal_name or None
    if data.phone is not None:
        clinic.phone = data.phone
    if data.email is not None:
        clinic.email = data.email
    if data.logo is not None:
        clinic.logo = data.logo or None
    if data.brand_color is not None:
        clinic.brand_color = data.brand_color or None
    if data.address is not None:
        existing_address = clinic.address or {}
        new_address = data.address.model_dump(exclude_unset=True)
        clinic.address = {**existing_address, **new_address}
        # ``settings.country`` (ISO2) is what billing hooks / verifactu read;
        # keep it in sync with the address country when it is a valid code.
        country = (new_address.get("country") or "").upper()
        if len(country) == 2 and country.isalpha():
            clinic.settings = {**(clinic.settings or {}), "country": country}
    if data.timezone is not None:
        # Empty string clears the override, reverting this clinic to
        # inheriting Organization.timezone (2026-12-08) — same
        # clear-the-field convention as legal_name/brand_color/logo above.
        clinic.timezone = data.timezone or None
    if data.currency is not None:
        new_currency = data.currency or None
        # §11: an organization has exactly one base + one optional
        # secondary currency, by design — no unsupported third currency.
        # A clinic override that names neither would silently relabel
        # every amount this clinic's staff sees without ever being a
        # real accounting currency for the organization, so it's
        # rejected outright rather than accepted and resolved later.
        # Clearing the override (``None``) is always allowed; a clinic
        # with no organization has nothing to validate against.
        if new_currency is not None and clinic.organization_id is not None:
            org_currencies_row = (
                await db.execute(
                    select(Organization.base_currency, Organization.secondary_currency).where(
                        Organization.id == clinic.organization_id
                    )
                )
            ).first()
            if org_currencies_row is not None:
                base_currency, secondary_currency = org_currencies_row
                if new_currency not in (base_currency, secondary_currency):
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail=(
                            f"currency must be this clinic's organization's base "
                            f"currency ({base_currency}) or secondary currency "
                            f"({secondary_currency or 'not configured'}) — a clinic "
                            "cannot override to a currency its organization doesn't "
                            "actually use"
                        ),
                    )
        # Empty string clears the override, reverting this clinic to
        # inheriting Organization.base_currency (financial architecture
        # program F2) — same clear-the-field convention as timezone above.
        clinic.currency = new_currency

    await db.commit()
    # Re-query with cabinets + organization eagerly loaded so
    # ClinicMetadataResponse serialization doesn't trigger an async lazy
    # load (organization: needed to resolve the effective timezone when
    # this clinic has no override of its own). The response always
    # returns the full metadata shape including cabinets.
    result = await db.execute(
        select(Clinic)
        .where(Clinic.id == clinic.id)
        .options(selectinload(Clinic.cabinets), selectinload(Clinic.organization))
    )
    clinic = result.scalar_one()

    return ApiResponse(data=ClinicMetadataResponse.model_validate(clinic))


# ---------------------------------------------------------------------------
# Per-clinic settings (JSONB ``clinic.settings``).
#
# Module-specific settings live under namespaced keys so each module
# can read its own subset without colliding. The settings PATCH
# endpoint lives in core because ``Clinic`` is a core entity, but the
# accepted keys are validated against per-module schemas.
# ---------------------------------------------------------------------------


from pydantic import BaseModel, Field  # noqa: E402


class _BudgetSettingsPatch(BaseModel):
    """Subset of clinic.settings keys owned by the budget module."""

    budget_expiry_days: int | None = Field(default=None, ge=7, le=180)
    plan_auto_close_days_after_expiry: int | None = Field(default=None, ge=7, le=180)
    budget_reminders_enabled: bool | None = None
    budget_public_auth_disabled: bool | None = None


class _BudgetSettingsResponse(BaseModel):
    budget_expiry_days: int = 30
    plan_auto_close_days_after_expiry: int = 30
    budget_reminders_enabled: bool = False
    budget_public_auth_disabled: bool = False


def _read_budget_settings(raw: dict | None) -> _BudgetSettingsResponse:
    raw = raw or {}
    expiry_days = raw.get("budget_expiry_days")
    auto_close_days = raw.get("plan_auto_close_days_after_expiry")
    return _BudgetSettingsResponse(
        # A stored explicit `null` (GitHub #383/#384: PATCH previously let a
        # client write one straight through despite the field's ge=7/le=180
        # constraint, since Pydantic never applies int validators to the
        # None branch of `int | None`) must fall back to the same default
        # as a genuinely missing key - int(None) raises TypeError, not a
        # validation error, so this can't be left to `.get(key, 30)` alone.
        budget_expiry_days=30 if expiry_days is None else int(expiry_days),
        plan_auto_close_days_after_expiry=30 if auto_close_days is None else int(auto_close_days),
        budget_reminders_enabled=bool(raw.get("budget_reminders_enabled", False)),
        budget_public_auth_disabled=bool(raw.get("budget_public_auth_disabled", False)),
    )


@router.get(
    "/clinic/settings/budget",
    response_model=ApiResponse[_BudgetSettingsResponse],
)
async def get_budget_settings(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("admin.clinic.read"))],
) -> ApiResponse[_BudgetSettingsResponse]:
    """Read the budget-related toggles from the clinic settings."""
    return ApiResponse(data=_read_budget_settings(ctx.clinic.settings))


@router.patch(
    "/clinic/settings/budget",
    response_model=ApiResponse[_BudgetSettingsResponse],
)
async def update_budget_settings(
    data: _BudgetSettingsPatch,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("admin.clinic.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[_BudgetSettingsResponse]:
    """Update budget-related clinic settings (admin only)."""
    clinic = ctx.clinic
    current = dict(clinic.settings or {})
    # exclude_unset only drops keys the client never sent; an explicit
    # `null` for a constrained Optional field (e.g. budget_expiry_days)
    # still comes through here and would persist past its own ge=7/le=180
    # bound - treat "explicitly null" the same as "omitted" (#383/#384).
    payload = {k: v for k, v in data.model_dump(exclude_unset=True).items() if v is not None}
    current.update(payload)
    clinic.settings = current
    await db.commit()
    await db.refresh(clinic)
    return ApiResponse(data=_read_budget_settings(clinic.settings))


# ---------------------------------------------------------------------------
# Communications settings (clinic-wide). Drives the language used for
# patient-facing pages (public budget link), email templates, and
# future SMS / WhatsApp messages.
# ---------------------------------------------------------------------------


class _CommunicationsSettingsPatch(BaseModel):
    language: str | None = Field(
        default=None, pattern="^(es|en|fr|pt|pt-BR|ta|te|hi|de|hu|pl|it|ar)$"
    )


class _CommunicationsSettingsResponse(BaseModel):
    language: str = "es"


def _read_communications_settings(raw: dict | None) -> _CommunicationsSettingsResponse:
    raw = raw or {}
    return _CommunicationsSettingsResponse(
        language=str(raw.get("communication_language", "es")),
    )


@router.get(
    "/clinic/settings/communications",
    response_model=ApiResponse[_CommunicationsSettingsResponse],
)
async def get_communications_settings(
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("admin.clinic.read"))],
) -> ApiResponse[_CommunicationsSettingsResponse]:
    """Read the clinic-wide communications language."""
    return ApiResponse(data=_read_communications_settings(ctx.clinic.settings))


@router.patch(
    "/clinic/settings/communications",
    response_model=ApiResponse[_CommunicationsSettingsResponse],
)
async def update_communications_settings(
    data: _CommunicationsSettingsPatch,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("admin.clinic.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[_CommunicationsSettingsResponse]:
    """Update the clinic-wide communications language.

    Persists under ``clinic.settings.communication_language``.
    """
    clinic = ctx.clinic
    current = dict(clinic.settings or {})
    if data.language is not None:
        current["communication_language"] = data.language
    clinic.settings = current
    await db.commit()
    await db.refresh(clinic)
    return ApiResponse(data=_read_communications_settings(clinic.settings))


# ---------------------------------------------------------------------------
# Onboarding state (clinic-wide). Step completion is *derived* client-side
# from real data (getting-started rules); only skip / dismiss / completion
# markers are stored, under ``clinic.settings.onboarding``.
# ---------------------------------------------------------------------------


class _OnboardingPatch(BaseModel):
    dismissed: bool | None = None
    completed: bool | None = None
    skip: list[str] | None = Field(default=None, max_length=50)
    unskip: list[str] | None = Field(default=None, max_length=50)
    reset: bool = False


class _OnboardingState(BaseModel):
    dismissed_at: datetime | None = None
    completed_at: datetime | None = None
    skipped: dict[str, datetime] = Field(default_factory=dict)


def _read_onboarding(raw: dict | None) -> _OnboardingState:
    return _OnboardingState.model_validate((raw or {}).get("onboarding") or {})


@router.patch("/clinic/settings/onboarding", response_model=ApiResponse[_OnboardingState])
async def update_onboarding_state(
    data: _OnboardingPatch,
    ctx: Annotated[ClinicContext, Depends(get_clinic_context)],
    _: Annotated[None, Depends(require_permission("admin.clinic.write"))],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ApiResponse[_OnboardingState]:
    """Merge skip / dismiss / completion markers into ``settings.onboarding``."""
    clinic = ctx.clinic
    current = dict(clinic.settings or {})
    state = {} if data.reset else dict(current.get("onboarding") or {})
    now = datetime.now(UTC).isoformat()
    if data.dismissed is not None:
        state["dismissed_at"] = now if data.dismissed else None
    if data.completed is not None:
        state["completed_at"] = now if data.completed else None
    skipped = dict(state.get("skipped") or {})
    for rule_id in data.skip or []:
        skipped[rule_id] = now
    for rule_id in data.unskip or []:
        skipped.pop(rule_id, None)
    state["skipped"] = skipped
    current["onboarding"] = state
    clinic.settings = current
    await db.commit()
    await db.refresh(clinic)
    return ApiResponse(data=_read_onboarding(clinic.settings))
