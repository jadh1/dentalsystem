"""Core authentication and authorization models."""

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base, TimestampMixin

from .permissions import PROFESSIONAL_ROLES

if TYPE_CHECKING:
    from app.modules.agenda.models import Appointment, Cabinet
    from app.modules.patients.models import Patient


class Organization(Base, TimestampMixin):
    """Phase 2: the authoritative commercial and administrative tenant.

    Sits above ``Clinic`` (a physical operational location). Deliberately
    minimal here — commercial/billing/entitlement fields are Section 9's
    (licensing foundation) scope, not this one; this table is the
    hierarchy itself, nothing else. A single-location signup gets one
    ``Organization`` auto-created alongside its one ``Clinic`` (see
    ``core/auth/router.py: setup()``) — never a separate, visible setup
    step, per the requirement that a single-location organization must
    work without unnecessary configuration.

    2026-12-08 (date/time architecture program, product decision — Option
    1): the authoritative source for regional display configuration.
    ``timezone`` is the one place "what timezone is this organization in"
    is stored; ``Clinic.timezone`` (below) is now an *optional* override,
    never a second independent authoritative value — see
    ``core/utils/dates.py``'s ``effective_timezone``/
    ``effective_clinic_timezone`` for the one resolver every consumer
    must go through. ``date_format``/``time_format`` have no per-clinic
    override today (not requested) — every clinic in an organization
    shares its display format.
    """

    __tablename__ = "organizations"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(200))
    # IANA timezone id. Authoritative — Clinic.timezone is the optional
    # override, never a competing authoritative value. Default matches
    # the pre-existing Lebanon signup preset (country_presets.py), now
    # promoted to the organization-level default for every new org.
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, server_default="Asia/Beirut")
    # "DD/MM/YYYY" | "MM/DD/YYYY" | "YYYY-MM-DD" — validated at the schema
    # layer (schemas.py), not by a DB constraint (same convention as
    # Clinic.timezone, which also relies on application-level IANA
    # validation rather than a CHECK).
    date_format: Mapped[str] = mapped_column(
        String(10), nullable=False, server_default="DD/MM/YYYY"
    )
    # "12h" | "24h".
    time_format: Mapped[str] = mapped_column(String(3), nullable=False, server_default="12h")
    # ISO 4217. Authoritative — Clinic.currency (below) is the optional
    # override, never a competing authoritative value, mirroring the
    # timezone precedent above (2026-12-08 program, migration 0018).
    # Default is USD, not EUR — this product's actual default market is
    # Lebanon (country_presets.py defaults "LB" to USD, not the locally
    # unstable LBP); never assume EUR as the generic fallback. The
    # migration's backfill still preserves every *existing* clinic's
    # actual resolved currency exactly — this default only applies to a
    # brand-new organization or one whose clinics never agreed on a
    # currency to begin with.
    base_currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default="USD")
    # Optional (financial architecture program F2, CUR-01). NULL means
    # single-currency organization — the overwhelming common case.
    # Populated only when the organization actually operates in two
    # currencies (e.g. Lebanon: USD base, LBP secondary for patient
    # cash handling) — see OrganizationExchangeRateHistory for the rate
    # between the two.
    secondary_currency: Mapped[str | None] = mapped_column(String(3), default=None)

    locations: Mapped[list["Clinic"]] = relationship(back_populates="organization")


class OrganizationFinancialSettings(Base, TimestampMixin):
    """Organization-level financial policy (financial architecture
    program F2, §10's ``taxation_enabled`` flag).

    ``organization_id`` is the primary key — one row per organization,
    lazily created on first write (no row is the default/unconfigured
    state), same convention as ``OrganizationEmailSettings``
    (notifications module) and ``WhatsappOrganizationQuota``.

    ``taxation_enabled`` defaults ``False`` (corrected 2026-12-17 — see
    migration ``0023_taxation_default_off``): taxation is opt-in for a
    brand-new organization, which should never start silently charging
    VAT it never configured. Every organization that already existed
    when that migration ran was explicitly backfilled with a
    ``taxation_enabled=true`` row first, so this default-flip changes
    nothing about any organization's existing behavior — it only
    applies to an organization lazily creating its *first* row after
    the migration, which can only be a genuinely new organization
    (every pre-existing one now has its own explicit row). When
    ``False``, the *effective* VAT rate used in every tax calculation
    is forced to zero, unconditionally — see
    ``catalog/pricing.py``/``billing/service.py`` for the enforcement.
    The stored classification (``vat_type_id``, ``VatType.rate``) is
    never mutated by this flag; only the calculation's output is
    overridden for as long as it is ``False``.

    ``currency_display_mode`` (added 2026-12-17, migration
    ``0024_currency_display_mode``) is a persistent display preference —
    ``"single"`` (base currency only) or ``"dual"`` (base + secondary
    equivalent shown together) — completely independent of which
    currencies a clinic actually *accepts* at checkout (CUR-04/§11).
    Defaults ``"single"``: dual display is an opt-in enhancement, never
    a surprise default. This is the foundation column only; F7 is where
    every money-rendering surface in the app is made to actually read
    and apply it.
    """

    __tablename__ = "organization_financial_settings"
    __table_args__ = (
        CheckConstraint(
            "currency_display_mode IN ('single', 'dual')",
            name="ck_currency_display_mode_valid",
        ),
    )

    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"), primary_key=True)
    taxation_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    currency_display_mode: Mapped[str] = mapped_column(
        String(10), nullable=False, default="single", server_default=text("'single'")
    )


class OrganizationExchangeRateHistory(Base, TimestampMixin):
    """Append-only exchange-rate history between an organization's base
    and secondary currency (financial architecture program F2, CUR-06).

    Every row is self-contained — it records which currency pair the
    rate applied to, not just the number, so a later change to the
    organization's configured pair never makes an old history row
    ambiguous. Rows are never updated or deleted once created (append-
    only by convention, enforced at the service layer, not the schema)
    — a correction is a new row with a later ``effective_from``, same
    as every other immutable-history table in this codebase.
    """

    __tablename__ = "organization_exchange_rate_history"
    __table_args__ = (
        CheckConstraint("rate > 0", name="ck_exchange_rate_history_rate_positive"),
        CheckConstraint(
            "base_currency <> secondary_currency",
            name="ck_exchange_rate_history_distinct_currencies",
        ),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id"), index=True, nullable=False
    )
    base_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    secondary_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    rate: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    set_by_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), default=None)


class Department(Base, TimestampMixin):
    """Phase 2: optional, location-scoped grouping of staff.

    Belongs to exactly one ``Clinic`` (location), never to an
    ``Organization`` directly — departments are a within-location
    concept (per the approved direction: "optional, configurable
    departments" under "staff assignments across multiple authorized
    locations and departments"). A ``ClinicMembership`` may optionally
    reference one. Never an authorization boundary on its own: a
    department is a scheduling/reporting grouping convenience a
    permission check *may* additionally narrow by, never one that widens
    access beyond what the membership's own ``clinic_id`` already
    grants — the authorization boundary stays the location.
    """

    __tablename__ = "departments"
    __table_args__ = (UniqueConstraint("clinic_id", "name", name="uq_departments_clinic_name"),)

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(
        ForeignKey("clinics.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(100))

    clinic: Mapped["Clinic"] = relationship(foreign_keys=[clinic_id])


class Clinic(Base, TimestampMixin):
    """Clinic entity - the main organizational unit (Phase 2: a physical
    *location* within an ``Organization`` — kept as ``Clinic`` rather than
    renamed, per the approved direction not to unnecessarily re-plumb
    existing relationships; every one of the 58 existing ``clinic_id``-
    scoped tables keeps meaning exactly what it means today)."""

    __tablename__ = "clinics"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    # Phase 2: NOT NULL at the real database (migration 0011 enforces it
    # after backfilling one Organization per existing Clinic) — every
    # Clinic belongs to exactly one Organization, including a solo
    # dentist's single-location signup, which gets one auto-created
    # transparently (see core/auth/router.py: setup()). Kept nullable
    # here in the ORM model, deliberately: the test suite's db_session
    # fixture builds its schema via Base.metadata.create_all() (not the
    # real migration chain), and a large number of pre-existing test
    # fixtures construct Clinic(...) without organization_id — making
    # this column's Python type non-nullable would make create_all()
    # enforce NOT NULL too and break every one of them for a column
    # those tests have no reason to care about. The real migration is
    # the actual, enforced contract; this is an explicit, disclosed gap
    # between it and the test schema, not an oversight.
    organization_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), index=True, default=None
    )
    name: Mapped[str] = mapped_column(String(200))
    tax_id: Mapped[str] = mapped_column(String(20))  # CIF/NIF
    legal_name: Mapped[str | None] = mapped_column(String(200), default=None)
    address: Mapped[dict | None] = mapped_column(JSONB, default=dict)
    phone: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(255))
    # Base64 data URL (e.g. "data:image/png;base64,..."), same convention
    # as the documents module's per-document letterhead override — no
    # bytes ever touch disk/S3 for this.
    logo: Mapped[str | None] = mapped_column(Text, default=None)
    # Hex color (e.g. "#2563eb"), validated at the schema layer. Phase 7
    # B18 "centralized branding config" — the one source of truth any
    # module can read for an accent color, instead of each email
    # template/PDF generator hardcoding its own blue.
    brand_color: Mapped[str | None] = mapped_column(String(7), default=None)
    # IANA timezone id. 2026-12-08: now an OPTIONAL override of the
    # organization's authoritative ``Organization.timezone`` (Option 1),
    # not a second independent authoritative value — NULL means "inherit
    # the organization's setting", not "unset/invalid". Exists for
    # organizations operating across different geographical timezones.
    # Never read directly — every consumer must go through
    # ``core/utils/dates.py``'s ``effective_timezone``/
    # ``effective_clinic_timezone`` resolver, which falls back to the
    # organization's value when this is NULL.
    timezone: Mapped[str | None] = mapped_column(String(64), nullable=True, default=None)
    # ISO 4217 currency code. Financial architecture program F2: now an
    # OPTIONAL override of the organization's authoritative
    # ``Organization.base_currency`` (same shape as ``timezone`` above)
    # — NULL means "inherit the organization's setting," not "unset."
    # Never read directly by a new consumer; go through
    # ``core/utils/currency.py``'s ``effective_currency``/
    # ``effective_clinic_currency`` resolver. Existing direct readers
    # are unaffected by this migration — the backfill guarantees every
    # one of them still resolves to the exact same value it did before.
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True, default=None)
    settings: Mapped[dict] = mapped_column(JSONB, default=dict)

    # Relationships
    organization: Mapped["Organization | None"] = relationship(back_populates="locations")
    memberships: Mapped[list["ClinicMembership"]] = relationship(
        back_populates="clinic", cascade="all, delete-orphan"
    )
    patients: Mapped[list["Patient"]] = relationship(back_populates="clinic")
    appointments: Mapped[list["Appointment"]] = relationship(back_populates="clinic")
    cabinets: Mapped[list["Cabinet"]] = relationship(
        back_populates="clinic",
        cascade="all, delete-orphan",
        order_by="Cabinet.display_order",
    )


class User(Base, TimestampMixin):
    """User account for authentication."""

    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    first_name: Mapped[str] = mapped_column(String(100))
    last_name: Mapped[str] = mapped_column(String(100))
    professional_id: Mapped[str | None] = mapped_column(String(50))  # Colegiado number
    is_active: Mapped[bool] = mapped_column(default=True)
    token_version: Mapped[int] = mapped_column(default=0)  # For token revocation
    # SUB-B: NULL until the user clicks a verification link for their
    # *current* email — reset to NULL whenever the email changes (an
    # admin-driven edit or the setup wizard's self-typed address are the
    # only two places it's ever set). Not an access gate by itself —
    # existing sessions/logins are unaffected; this is a trust signal
    # for notification-sending callers, not an auth requirement.
    email_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )

    # Relationships
    memberships: Mapped[list["ClinicMembership"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"


class Role(Base, TimestampMixin):
    """A role a clinic member — or, as of ADR 0048, an organization member
    — can hold.

    ``clinic_id IS NULL`` marks a **system** role (the standard five:
    admin / dentist / hygienist / assistant / receptionist), shared by all
    clinics. A non-null ``clinic_id`` is a clinic-created custom role, which
    can be granted permissions directly (issue #46).

    ``department_id`` (Phase 4 Batch 6, ADR 0046) optionally narrows a
    *custom* role's scope to one department within its own clinic —
    ``NULL`` (every role today) means clinic-wide. The permission
    resolver (``rbac.py``) is deliberately unaffected: this marks *who*
    may be granted/assigned the role, not *which* permission codes it
    grants. ``ON DELETE RESTRICT`` on the FK (not ``SET NULL``, unlike
    ``ClinicMembership.department_id``) is intentional — silently
    promoting a department-scoped role to clinic-wide on department
    deletion would violate the "narrows, never widens" rule the
    ``Department`` docstring already states; deleting or reassigning the
    role first is the explicit, visible path.

    ``scope``/``organization_id`` (Phase 4 Batch 10, ADR 0048) add
    **organization** as a second, orthogonal role scope alongside
    clinic — never a second authorization engine. ``scope='clinic'``
    (every row before this release, and the default) is the existing
    clinic/system-role shape above, entirely unaffected. ``scope=
    'organization'`` roles are resolved by the sibling organization
    functions in ``rbac.py`` and must have ``clinic_id``/``department_id``
    both ``NULL`` (enforced by ``ck_roles_org_scope_excludes_clinic``/
    ``ck_roles_org_scope_excludes_department``) — the two scopes never
    mix on one row. ``organization_id IS NULL`` on an organization-scoped
    row marks the two seeded organization-system roles (``org_admin``,
    ``org_reporting_viewer``), the same "system row, shared, matched with
    a per-org fallback" shape ``clinic_id IS NULL`` already has for the
    five clinic-system roles — see ``rbac.py``'s ``_load_org_role``.
    ``ON DELETE RESTRICT`` on ``organization_id`` mirrors
    ``department_id``'s own rationale.

    ``scope='platform'`` (platform administration foundation, 2026-12-10)
    adds a **third**, equally orthogonal scope — never a fourth
    authorization engine, same template ADR 0048 already established for
    organization. Resolved by the sibling platform functions in
    ``rbac.py`` (``_load_platform_role``/``has_permission_for_platform``);
    always ``clinic_id``/``department_id``/``organization_id`` all
    ``NULL`` (enforced by the three ``ck_roles_platform_scope_excludes_*``
    constraints below) — there is exactly one platform, so a
    platform-scoped role is never namespaced under any tenant. Only two
    rows ever exist (``platform_owner``, ``platform_admin``), seeded
    directly by migration ``0019`` the same way migration ``0014`` seeded
    the two organization-system roles.
    """

    __tablename__ = "roles"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("clinics.id"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(50))
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    description: Mapped[str | None] = mapped_column(Text)
    department_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("departments.id", ondelete="RESTRICT"), nullable=True, index=True, default=None
    )
    scope: Mapped[str] = mapped_column(
        String(20), default="clinic", server_default=text("'clinic'")
    )
    organization_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
        default=None,
    )

    __table_args__ = (
        # System roles are unique by name within their scope (clinic_id/
        # organization_id NULL); custom roles are unique per clinic.
        UniqueConstraint(
            "scope", "clinic_id", "organization_id", "name", name="uq_roles_scope_name"
        ),
        # A department-scoped role must be a custom role — a system role
        # (clinic_id NULL) can never be department-scoped.
        CheckConstraint(
            "department_id IS NULL OR clinic_id IS NOT NULL",
            name="ck_roles_department_requires_custom",
        ),
        CheckConstraint(
            "scope IN ('clinic', 'organization', 'platform')",
            name="ck_roles_scope_valid",
        ),
        # The two scopes never mix on one row (ADR 0048 §1).
        CheckConstraint(
            "scope != 'organization' OR clinic_id IS NULL",
            name="ck_roles_org_scope_excludes_clinic",
        ),
        CheckConstraint(
            "scope != 'organization' OR department_id IS NULL",
            name="ck_roles_org_scope_excludes_department",
        ),
        CheckConstraint(
            "scope = 'organization' OR organization_id IS NULL",
            name="ck_roles_clinic_scope_excludes_organization",
        ),
        # Platform scope never mixes with clinic/department/organization
        # either (platform administration foundation, 2026-12-10) — same
        # shape as the three constraints above, one more scope.
        CheckConstraint(
            "scope != 'platform' OR clinic_id IS NULL",
            name="ck_roles_platform_scope_excludes_clinic",
        ),
        CheckConstraint(
            "scope != 'platform' OR department_id IS NULL",
            name="ck_roles_platform_scope_excludes_department",
        ),
        CheckConstraint(
            "scope != 'platform' OR organization_id IS NULL",
            name="ck_roles_platform_scope_excludes_organization",
        ),
    )


class OrganizationMembership(Base, TimestampMixin):
    """Association between a user and an organization, with an
    organization-scoped role (Phase 4 Batch 10, ADR 0048).

    Deliberately independent of ``ClinicMembership``: a user may hold an
    ``OrganizationMembership`` with zero ``ClinicMembership`` rows
    anywhere — the actual motivating case the Batch 10 minimal cut
    couldn't satisfy (org-level access without first being an individual
    clinic member). Mirrors ``ClinicMembership``'s shape deliberately —
    same conventions, same mixin — but is a wholly separate table; no
    existing clinic-tenant-isolation invariant is touched.
    """

    __tablename__ = "organization_memberships"
    __table_args__ = (
        UniqueConstraint("organization_id", "user_id", name="uq_org_memberships_org_user"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    role_id: Mapped[UUID] = mapped_column(ForeignKey("roles.id"), index=True)

    user: Mapped["User"] = relationship(foreign_keys=[user_id])
    organization: Mapped["Organization"] = relationship(foreign_keys=[organization_id])
    role_ref: Mapped["Role"] = relationship(foreign_keys=[role_id])


class PlatformMembership(Base, TimestampMixin):
    """One row per platform administrator (platform administration
    foundation, 2026-12-10) — the third scope's membership table,
    structurally a sibling of :class:`OrganizationMembership` but
    deliberately *not* multiplicity-matched to it: there is exactly one
    platform, so a membership has no tenant FK at all, and ``user_id`` is
    unique (a user either administers the platform or doesn't — never
    two platform roles at once). Resolved only by
    ``rbac.py``'s ``_load_platform_role``/``has_permission_for_platform``
    via the sibling :class:`Role` rows with ``scope='platform'`` — never
    falls back to, or is fallen back to by, :class:`ClinicMembership` or
    :class:`OrganizationMembership` (see ADR 0049's explicit non-goal)."""

    __tablename__ = "platform_memberships"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), unique=True, index=True)
    role_id: Mapped[UUID] = mapped_column(ForeignKey("roles.id"), index=True)

    user: Mapped["User"] = relationship(foreign_keys=[user_id])
    role_ref: Mapped["Role"] = relationship(foreign_keys=[role_id])


class PlatformAuditLog(Base, TimestampMixin):
    """Immutable record of every platform-administrative action
    (platform administration foundation, 2026-12-10). Mirrors
    ``AgentAuditLog``/``gdpr.ErasureAuditLog``'s shape: append-only,
    actor + action + target + before/after details, no update path —
    ``router_platform.py`` is the only writer, inside the same
    transaction as the action it's recording, never a best-effort
    after-the-fact log."""

    __tablename__ = "platform_audit_logs"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    actor_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    action: Mapped[str] = mapped_column(String(100), index=True)
    target_organization_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("organizations.id"), nullable=True, index=True, default=None
    )
    details: Mapped[dict] = mapped_column(JSONB, default=dict)

    actor: Mapped["User"] = relationship(foreign_keys=[actor_user_id])


class PlatformSetting(Base, TimestampMixin):
    """Generic platform-wide key/value configuration, runtime-editable
    (platform administration foundation, 2026-12-10). Deliberately a
    plain key/value table, not a per-feature column on some settings
    row — the shape (key, value, updated_by) is identical for any future
    global default (the WhatsApp monthly-quota default this increment
    seeds, and whatever Stage C/E item needs one next), and a key/value
    row costs nothing extra to make reusable, unlike a bespoke table
    would. Read fresh on every check — no caching — so a platform
    admin's edit is live on the very next request, with no restart, the
    same "unconditionally DB-backed" posture ``rbac.py`` already
    committed to post Q.25.4/Q.27."""

    __tablename__ = "platform_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[dict] = mapped_column(JSONB)
    updated_by_user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id"), nullable=True, default=None
    )


class Permission(Base, TimestampMixin):
    """Catalog of every permission a module (or core) declares."""

    __tablename__ = "permissions"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    module: Mapped[str] = mapped_column(String(100))  # core OR the module name
    code: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    description: Mapped[str | None] = mapped_column(Text)


class RolePermission(Base, TimestampMixin):
    """Which permissions a role has."""

    __tablename__ = "role_permissions"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    role_id: Mapped[UUID] = mapped_column(ForeignKey("roles.id", ondelete="CASCADE"), index=True)
    permission_id: Mapped[UUID] = mapped_column(
        ForeignKey("permissions.id", ondelete="CASCADE"), index=True
    )

    __table_args__ = (UniqueConstraint("role_id", "permission_id", name="uq_role_permission"),)


class ModuleDefaultRolePermission(Base, TimestampMixin):
    """Idempotent record of a module's ``manifest.role_permissions``.

    Lets the seeder reconcile a module's declared defaults against the DB
    without storing the mapping back in code (the module still declares it in
    its manifest; this table is the persisted snapshot used at runtime).
    """

    __tablename__ = "module_default_role_permissions"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    module: Mapped[str] = mapped_column(String(100))
    role: Mapped[str] = mapped_column(String(50))  # standard role name
    permission_id: Mapped[UUID] = mapped_column(
        ForeignKey("permissions.id", ondelete="CASCADE"), index=True
    )

    __table_args__ = (
        UniqueConstraint("module", "role", "permission_id", name="uq_module_role_permission"),
    )


class ClinicRoleOverride(Base, TimestampMixin):
    """Per-clinic deviation from a system role's default grant set.

    ``granted`` toggles whether the permission is present in that clinic (a
    clinic can add or revoke a specific permission for a standard role without
    affecting other clinics). Custom (per-clinic) roles express their grants
    directly via ``role_permissions``; overrides exist for the shared system
    roles.
    """

    __tablename__ = "clinic_role_overrides"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(
        ForeignKey("clinics.id", ondelete="CASCADE"), index=True
    )
    role_id: Mapped[UUID] = mapped_column(ForeignKey("roles.id", ondelete="CASCADE"), index=True)
    permission_id: Mapped[UUID] = mapped_column(
        ForeignKey("permissions.id", ondelete="CASCADE"), index=True
    )
    granted: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))

    __table_args__ = (
        UniqueConstraint("clinic_id", "role_id", "permission_id", name="uq_clinic_role_override"),
    )


def _derive_is_professional(context) -> bool:  # noqa: ANN001 — SQLAlchemy ExecutionContext
    """Insert-time default: dentists/hygienists are professionals."""
    params = context.get_current_parameters()
    return params.get("role") in PROFESSIONAL_ROLES


class ClinicMembership(Base, TimestampMixin):
    """Association between users and clinics with role."""

    __tablename__ = "clinic_memberships"
    __table_args__ = (
        UniqueConstraint("clinic_id", "user_id", name="uq_clinic_memberships_clinic_user"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)
    # Phase 2: optional — a membership may belong to a department within
    # its own clinic, never required. Never an authorization boundary by
    # itself (see Department's own docstring): NULL means "no department
    # assigned", not "no access".
    department_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("departments.id", ondelete="SET NULL"), nullable=True, index=True, default=None
    )
    # DB-backed role (issue #46). The string ``role`` column is retained this
    # release as the read path and insert default; ``role_id`` is the FK to
    # ``roles`` and is the future authority. A follow-up drops ``role``.
    role_id: Mapped[UUID | None] = mapped_column(ForeignKey("roles.id"), nullable=True, index=True)
    role: Mapped[str] = mapped_column(
        String(20)
    )  # admin, dentist, hygienist, assistant, receptionist
    # Whether this member appears in the agenda, holds working hours and
    # can be assigned treatments. Decoupled from ``role`` so an admin can
    # also practise (solo clinics) — professional-ness is a fact about
    # the person, the role is about permissions. When not set explicitly,
    # it derives from the role at insert time, so plain
    # ``ClinicMembership(role="dentist")`` keeps behaving as before.
    is_professional: Mapped[bool] = mapped_column(
        default=_derive_is_professional, server_default=text("false"), nullable=False
    )

    # Relationships
    user: Mapped["User"] = relationship(back_populates="memberships")
    clinic: Mapped["Clinic"] = relationship(back_populates="memberships")
    role_ref: Mapped["Role | None"] = relationship(foreign_keys=[role_id])


class RefreshToken(Base):
    """One row per issued refresh token (ADR 0023): the server-side state
    that makes rotation and per-token revocation possible.

    ``id`` is the JWT's ``jti``; ``family_id`` groups the chain a login
    started (rotation keeps the family, reuse of a revoked token burns
    the whole family). ``token_version`` on the user stays the
    log-out-everywhere hammer; this table is the scalpel.
    """

    __tablename__ = "auth_refresh_tokens"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    family_id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), index=True)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    replaced_by: Mapped[UUID | None] = mapped_column(UUID(as_uuid=True), default=None)
    user_agent_hash: Mapped[str | None] = mapped_column(String(64), default=None)
    last_ip: Mapped[str | None] = mapped_column(String(64), default=None)


class AuthRateLimitCounter(Base):
    """Cross-replica rate-limiter storage (Q.25.4/Q.27, migration 0017).

    Schema-registration only — ``rate_limit_storage.PostgresRateLimitStorage``
    reads/writes this table via raw ``psycopg`` SQL, not the ORM (slowapi
    calls ``Storage`` methods synchronously, so this can't go through the
    app's async session). This class exists purely so ``Base.metadata``
    knows about the table — both for Alembic's autogenerate diffing and
    for the test suite's ``Base.metadata.create_all()`` path, which does
    not run Alembic migrations at all.
    """

    __tablename__ = "auth_rate_limit_counters"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    count: Mapped[int] = mapped_column(Integer)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
