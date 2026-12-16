"""Pydantic schemas for authentication."""

import re
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)

# A staff login address. `EmailStr` lowercases only the domain, and the local
# part is case-insensitive at every provider a clinic uses, so it is stored and
# compared lowercased: login and the uniqueness checks match on `lower(email)`.
StaffEmail = Annotated[EmailStr, AfterValidator(str.lower)]


def _validate_iana_timezone(value: str | None) -> str | None:
    """Reject anything that isn't a valid IANA timezone id.

    An empty string passes through as-is (not coerced to ``None`` here)
    so the router's own ``data.timezone or None`` clear-the-field
    convention — same one ``legal_name``/``brand_color``/``logo`` use —
    can still distinguish "not sent" from "explicitly cleared": relevant
    since 2026-12-08, where clearing a ``Clinic.timezone`` override
    reverts that clinic to inheriting ``Organization.timezone``.
    """
    if value is None or value == "":
        return value
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        ZoneInfo(value)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(
            f"Invalid timezone '{value}'. Must be an IANA id "
            "(e.g. 'Europe/Madrid', 'America/New_York')."
        ) from exc
    return value


class UserLogin(BaseModel):
    """Schema for user login."""

    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    """Schema for token response."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class TokenRefresh(BaseModel):
    """Schema for token refresh request."""

    refresh_token: str


class UserResponse(BaseModel):
    """Schema for user response."""

    id: UUID
    email: str
    first_name: str
    last_name: str
    professional_id: str | None = None
    is_active: bool
    # SUB-B: surfaced so the frontend can show an "unverified" banner.
    # None, not a derived bool — the UI doesn't need the timestamp today,
    # but passing the raw ORM value needs no computed-field plumbing.
    email_verified_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)


class ClinicResponse(BaseModel):
    """Schema for clinic response."""

    id: UUID
    name: str
    role: str  # User's role in this clinic

    model_config = ConfigDict(from_attributes=True)


# --- Clinic metadata admin (moved from clinical module in B.5) ---------


class ClinicAddressUpdate(BaseModel):
    """Schema for address fields on a clinic."""

    street: str | None = Field(default=None, max_length=200)
    city: str | None = Field(default=None, max_length=100)
    postal_code: str | None = Field(default=None, max_length=20)
    country: str | None = Field(default=None, max_length=100)


class ClinicMetadataUpdate(BaseModel):
    """Schema for updating clinic info (admin only)."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    tax_id: str | None = Field(default=None, max_length=20)
    legal_name: str | None = Field(default=None, max_length=200)
    address: ClinicAddressUpdate | None = None
    phone: str | None = Field(default=None, max_length=20)
    email: EmailStr | None = None
    timezone: str | None = Field(default=None, max_length=64)
    # ISO 4217, or "" to clear the override (reverting to inheriting
    # Organization.base_currency — financial architecture program F2,
    # same clear-the-field convention as timezone below).
    currency: str | None = Field(default=None, pattern="^([A-Z]{3})?$")
    # Base64 data URL, or "" to clear. Same convention as the documents
    # module's per-document letterhead `logo` field.
    logo: str | None = None
    # Hex color ("#rrggbb"), or "" to clear. B18 centralized branding.
    brand_color: str | None = Field(default=None, max_length=7)

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str | None) -> str | None:
        return _validate_iana_timezone(value)

    @field_validator("brand_color")
    @classmethod
    def validate_brand_color(cls, value: str | None) -> str | None:
        if not value:
            return value
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            raise ValueError('brand_color must be a hex color like "#2563eb"')
        return value.lower()


class _ClinicCabinetBrief(BaseModel):
    """Minimal cabinet projection for the clinic metadata endpoint.

    Agenda owns the full cabinet schema; this is a core-layer view so
    core doesn't need to import from modules.
    """

    id: UUID
    name: str
    color: str
    display_order: int = 0
    is_active: bool = True

    model_config = ConfigDict(from_attributes=True)


class ClinicMetadataResponse(BaseModel):
    """Schema for clinic metadata detail response."""

    id: UUID
    name: str
    tax_id: str
    legal_name: str | None = None
    address: dict | None
    phone: str | None
    email: str | None
    logo: str | None = None
    brand_color: str | None = None
    timezone: str
    # 2026-12-08 (date/time architecture program): the raw per-clinic
    # override (None when inheriting) and an explicit inheritance flag,
    # alongside `timezone` (above), which always carries the *effective*
    # resolved value — a client can show "inherited from organization"
    # vs. "explicit override" without separately resolving the org itself.
    timezone_override: str | None = None
    timezone_inherited: bool = True
    currency: str
    # Financial architecture program F2 (2026-12-16): ``Clinic.currency``
    # is an optional override too now (NULL means "inherit the
    # organization's base_currency"), same shape as timezone above —
    # `currency` always carries the *effective* resolved value.
    currency_override: str | None = None
    currency_inherited: bool = True
    settings: dict
    cabinets: list[_ClinicCabinetBrief]

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="before")
    @classmethod
    def _resolve_effective_timezone_and_currency(cls, data: Any) -> Any:
        """``Clinic.timezone``/``Clinic.currency`` are optional overrides
        (NULL means "inherit the organization's setting") — but this API
        response always returns real, usable values, same contract as
        before either became optional. Runs before Pydantic's own
        ``from_attributes`` extraction, so it must build the dict itself
        rather than mutate the ORM instance; a dict input (already
        resolved by the caller, or a second validation pass) passes
        through untouched.
        """
        if isinstance(data, dict):
            return data
        from app.core.utils.currency import effective_currency
        from app.core.utils.dates import effective_timezone

        derived = {
            "timezone_override",
            "timezone_inherited",
            "currency_override",
            "currency_inherited",
        }
        return {
            field: getattr(data, field) for field in cls.model_fields if field not in derived
        } | {
            "timezone": effective_timezone(data),
            "timezone_override": data.timezone,
            "timezone_inherited": data.timezone is None,
            "currency": effective_currency(data),
            "currency_override": data.currency,
            "currency_inherited": data.currency is None,
        }


class ClinicSearchResult(BaseModel):
    """Minimal clinic identity for cross-clinic pickers (Phase 4 Batch 3's
    location-access grant UI). Deliberately id + name only — no tax_id,
    address, phone, or any other clinic metadata; searching clinics by
    name must not double as a way to harvest another business's details."""

    id: UUID
    name: str

    model_config = ConfigDict(from_attributes=True)


class MeResponse(BaseModel):
    """Schema for /me endpoint response."""

    user: UserResponse
    clinics: list[ClinicResponse]
    permissions: list[str]
    # Resolved display preferences for the user's current clinic (SA-1:
    # every authenticated user needs these to format dates/times, but
    # `/organizations/regional-settings` requires `admin.organizations.read`
    # — most roles don't hold it. `timezone` is the clinic's own override
    # if set, else its organization's; `date_format`/`time_format` have
    # no per-clinic override (see `Organization` model), so they always
    # come straight from the organization.
    timezone: str
    date_format: str
    time_format: str


class AuthResponse(BaseModel):
    """Schema for auth response with user info (login/refresh)."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user: UserResponse
    clinics: list[ClinicResponse]


class UserCreate(BaseModel):
    """Schema for admin creating a new user."""

    email: StaffEmail
    # Optional: without a password the account is created locked and the
    # admin hands out an invite link (``POST /users/{id}/invite-link``).
    password: str | None = Field(default=None, min_length=12)
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    role: str = Field(description="Role: admin, dentist, hygienist, assistant, receptionist")
    clinic_id: UUID | None = Field(
        default=None, description="Clinic ID. If not provided, uses admin's current clinic"
    )
    is_professional: bool | None = Field(
        default=None,
        description="Appears in the agenda / can be assigned treatments. "
        "Defaults to true for dentist/hygienist, false otherwise.",
    )


class InviteLinkResponse(BaseModel):
    """One-time set-password token for a user (the client builds the URL)."""

    token: str
    expires_at: datetime


class SetPasswordRequest(BaseModel):
    """Consume an invite token and set the account password."""

    token: str
    password: str = Field(min_length=12)


# --- Self-service password recovery -------------------------------------

# The reset email ships in these locales only (see the password-recovery
# design doc); anything else falls back to English via the email
# service's own template fallback chain.
RESET_EMAIL_LOCALES = ("en", "fr", "ar")

# The body already localizes per RESET_EMAIL_LOCALES — the subject must
# match it instead of always being English (#audit-defect-6, Dec 2 2026).
# `{product}` is filled in with settings.DENTISFLOW_PRODUCT_NAME at send
# time, never baked in here, matching the body's own branding source.
RESET_SUBJECT_BY_LOCALE: dict[str, str] = {
    "en": "Reset your {product} password",
    "fr": "Réinitialisez votre mot de passe {product}",
    "ar": "إعادة تعيين كلمة مرور {product}",
}


class ForgotPasswordRequest(BaseModel):
    """Request a password-reset email. Public, unauthenticated."""

    email: EmailStr
    # UI locale the request was made in, so the email matches it. Not a
    # trust boundary — an unsupported value just falls back to English.
    locale: str | None = None


class ResetPasswordRequest(BaseModel):
    """Consume a reset token and set a new account password."""

    token: str
    password: str = Field(min_length=12)


# --- Email verification (SUB-B) -----------------------------------------

# Same en/ar/fr-only policy as RESET_EMAIL_LOCALES — anything else falls
# back to English via the email service's own template fallback chain.
VERIFY_EMAIL_LOCALES = ("en", "fr", "ar")

VERIFY_EMAIL_SUBJECT_BY_LOCALE: dict[str, str] = {
    "en": "Confirm your {product} email address",
    "fr": "Confirmez votre adresse e-mail {product}",
    "ar": "تأكيد عنوان بريدك الإلكتروني في {product}",
}


class VerifyEmailRequest(BaseModel):
    """Consume an email-verification token. Public, unauthenticated."""

    token: str


class UserWithRoleResponse(BaseModel):
    """Schema for user with their clinic role."""

    id: UUID
    email: str
    first_name: str
    last_name: str
    is_active: bool
    role: str
    is_professional: bool = False
    created_at: str
    department_id: UUID | None = None
    email_verified_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True)


class UserUpdate(BaseModel):
    """Schema for updating a user."""

    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    last_name: str | None = Field(default=None, min_length=1, max_length=100)
    email: StaffEmail | None = None
    role: str | None = Field(
        default=None, description="Role: admin, dentist, hygienist, assistant, receptionist"
    )
    is_active: bool | None = None
    is_professional: bool | None = Field(
        default=None,
        description="Appears in the agenda / can be assigned treatments. "
        "When only `role` changes, the flag is re-derived from the new role.",
    )
    department_id: UUID | None = Field(
        default=None,
        description="Phase 4 Batch 4: optional department assignment within "
        "the clinic. Omit the field to leave unchanged; send explicit "
        "`null` to unassign — distinguished via model_fields_set, not by "
        "the value alone (both 'omitted' and 'clear' decode to None).",
    )


class ProfessionalResponse(BaseModel):
    """Schema for professional response (dentists and hygienists)."""

    id: UUID
    email: str
    first_name: str
    last_name: str
    role: str

    model_config = ConfigDict(from_attributes=True)


# --- First-time setup (issue #85) --------------------------------------


class SetupStatusResponse(BaseModel):
    """Whether the system has already been initialized (has any user)."""

    initialized: bool


class SystemSetup(BaseModel):
    """First-run payload: create the first admin account + its clinic."""

    admin_first_name: str = Field(min_length=1, max_length=100)
    admin_last_name: str = Field(min_length=1, max_length=100)
    admin_email: StaffEmail
    admin_password: str = Field(min_length=12)
    # Whether the admin also attends patients (solo practice) — flips
    # `is_professional` on the admin membership so the team onboarding
    # step resolves without a second user.
    admin_is_professional: bool = False
    clinic_name: str = Field(min_length=1, max_length=200)
    # Only countries with a real tax-id format (see country_presets.py,
    # currently just Spain) still require this — tax_id_matches() passes
    # any value, blank included, when the preset has no pattern.
    clinic_tax_id: str = Field(default="", max_length=20)
    # Optional address, same keys as ClinicAddressUpdate — filling street
    # here completes the "clinic info" onboarding step from the wizard.
    clinic_street: str | None = Field(default=None, max_length=200)
    clinic_city: str | None = Field(default=None, max_length=100)
    clinic_postal_code: str | None = Field(default=None, max_length=20)
    # Base64 data URL. Same convention as the documents module's
    # per-document letterhead `logo` field — no bytes touch disk/S3.
    clinic_logo: str | None = None
    timezone: str | None = Field(default=None, max_length=64)
    currency: str | None = Field(default=None, pattern="^[A-Z]{3}$")
    # ISO-3166 alpha-2. Drives the country preset (tz/currency defaults,
    # tax-id format, VAT preset seeded by catalog). None defaults to "LB"
    # (Lebanon) in the /setup handler — not the historical Europe/Madrid
    # + EUR fallback.
    country: str | None = Field(default=None, pattern="^[A-Za-z]{2}$")
    # Communication language for the clinic (patient-facing). Defaults from
    # the country preset.
    language: str | None = Field(
        default=None, pattern="^(es|en|fr|pt|pt-BR|ta|te|hi|de|hu|pl|it|ar)$"
    )

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str | None) -> str | None:
        return _validate_iana_timezone(value)

    @field_validator("country")
    @classmethod
    def upper_country(cls, value: str | None) -> str | None:
        return value.upper() if value else value


class CountryPresetResponse(BaseModel):
    code: str
    currency: str
    timezone: str
    language: str
    vat_preset: str
    tax_id_label: str
    tax_id_pattern: str | None
    tax_id_example: str | None
    suggested_modules: list[str]


class SetupPresetsResponse(BaseModel):
    """Country presets the first-run wizard offers (public, pre-auth)."""

    countries: list[CountryPresetResponse]
    fallback: CountryPresetResponse
