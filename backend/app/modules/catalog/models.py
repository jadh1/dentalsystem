"""Catalog module database models."""

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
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

# Supported pricing strategies. See app.modules.catalog.pricing for the computation.
PRICING_STRATEGIES = ("flat", "per_tooth", "per_surface", "per_role")

if TYPE_CHECKING:
    from app.core.auth.models import Clinic


class VatType(Base, TimestampMixin):
    """VAT type configuration for treatments.

    Centralizes VAT definitions so treatments reference a VAT type by ID
    instead of storing type/rate separately. Prevents inconsistent combinations.
    """

    __tablename__ = "vat_types"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)

    # Localized names (JSONB for multi-language support)
    names: Mapped[dict] = mapped_column(JSONB, default=dict)  # {"es": "Exento", "en": "Exempt"}

    # VAT rate percentage (0-100). Numeric, not Float (FIN-14): a double
    # column round-trips VAT rates like 7.7%/5.5% through binary
    # floating-point before every computation downstream, which can drift
    # at the 3rd decimal under repeated arithmetic — Numeric(6, 3) stores
    # the exact decimal value instead. Widened from Numeric(5, 3) to
    # Numeric(6, 3) (GitHub #9, DF-08 FIN-14 follow-up): 5 digits/3
    # decimals only fits up to 99.999, so the documented upper boundary
    # of exactly 100 couldn't be stored.
    rate: Mapped[Decimal] = mapped_column(Numeric(6, 3), default=Decimal("0"))

    # Statutory clause invoices must print when a line uses this VAT type
    # (e.g. the Spanish exemption "art. 20.Uno.5º LIVA" for dental care).
    # Plain text in the country's legal language — statute wording is not
    # localized. Seeded by the country preset (#204).
    legal_note: Mapped[str | None] = mapped_column(String(300), default=None)

    # Default flag - only one per clinic should be default
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)

    # Status
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)  # System-seeded, cannot delete

    # Relationships
    clinic: Mapped["Clinic"] = relationship()
    catalog_items: Mapped[list["TreatmentCatalogItem"]] = relationship(
        back_populates="vat_type_rel"
    )

    __table_args__ = (
        Index("idx_vat_types_clinic", "clinic_id"),
        Index("idx_vat_types_default", "clinic_id", "is_default"),
    )


class TreatmentCategory(Base, TimestampMixin):
    """Hierarchical category for organizing treatments.

    Categories form a tree structure for grouping related treatments.
    Examples: Diagnóstico, Restauradora, Cirugía, Endodoncia, Ortodoncia
    """

    __tablename__ = "treatment_categories"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)

    # Hierarchy
    parent_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("treatment_categories.id"), index=True, default=None
    )

    # Identification
    key: Mapped[str] = mapped_column(String(50))  # e.g., "diagnostico", "restauradora"

    # Localized content (JSONB for multi-language support)
    names: Mapped[dict] = mapped_column(
        JSONB, default=dict
    )  # {"es": "Diagnóstico", "en": "Diagnostic"}
    descriptions: Mapped[dict | None] = mapped_column(JSONB, default=dict)

    # Display
    display_order: Mapped[int] = mapped_column(Integer, default=0)
    icon: Mapped[str | None] = mapped_column(String(50))  # Icon name/class

    # Status
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)  # System-seeded, cannot delete

    # Relationships
    clinic: Mapped["Clinic"] = relationship()
    parent: Mapped["TreatmentCategory | None"] = relationship(
        remote_side="TreatmentCategory.id", foreign_keys=[parent_id]
    )
    items: Mapped[list["TreatmentCatalogItem"]] = relationship(
        back_populates="category", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("clinic_id", "key", name="uq_category_clinic_key"),
        Index("idx_treatment_categories_clinic", "clinic_id"),
        Index("idx_treatment_categories_parent", "parent_id"),
    )


class TreatmentCatalogItem(Base, TimestampMixin):
    """Core treatment definition in the catalog.

    Represents a single treatment type that can be:
    - Applied to teeth in the odontogram
    - Added to budgets/invoices
    - Associated with appointments

    MVP includes single default price. Phase 2 adds multiple price lists.
    """

    __tablename__ = "treatment_catalog_items"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)
    category_id: Mapped[UUID] = mapped_column(ForeignKey("treatment_categories.id"), index=True)

    # Identification
    internal_code: Mapped[str] = mapped_column(String(50))  # e.g., "CORONA-01", "ENDO-01"
    # GitHub #49 (DF-48 · B9): which nomenclature internal_code belongs
    # to. "internal" (default) is the clinic's own ad hoc code
    # namespace — every pre-existing row means exactly that, unchanged.
    # A real code system (e.g. "CCAM", "CDT") lets the same literal code
    # string be reused across systems without colliding — see the
    # unique index below.
    code_system: Mapped[str] = mapped_column(String(20), default="internal")
    # Version/edition of that code system (e.g. "2026"). Not meaningful
    # for "internal" — nullable.
    code_system_version: Mapped[str | None] = mapped_column(String(20), default=None)

    # Localized content
    names: Mapped[dict] = mapped_column(JSONB, default=dict)  # {"es": "Corona", "en": "Crown"}
    descriptions: Mapped[dict | None] = mapped_column(JSONB, default=dict)

    # Pricing (MVP: single default price)
    default_price: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    cost_price: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))  # For margin calculation

    # Scheduling
    default_duration_minutes: Mapped[int | None] = mapped_column(Integer)
    requires_appointment: Mapped[bool] = mapped_column(Boolean, default=True)

    # Tax configuration - references VatType
    vat_type_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("vat_types.id"), index=True, default=None
    )

    # Pricing strategy (how to compute a Treatment's price_snapshot from this item).
    # flat: default_price as-is.
    # per_tooth: default_price * teeth.length.
    # per_surface: tiered lookup in surface_prices by surface count, else default_price
    #              * sum(surfaces.length across teeth) (legacy linear fallback).
    # per_role: pricing_config[role] per tooth (for bridges: pillar vs pontic).
    pricing_strategy: Mapped[str] = mapped_column(String(20), default="flat")
    # Extra pricing parameters. For per_role: {"pillar": 500, "pontic": 400}.
    pricing_config: Mapped[dict | None] = mapped_column(JSONB, default=None)
    # Tiered prices by surface count for per_surface strategy. Keys: "1".."5" as
    # strings (JSONB requires string keys); values: price in default currency.
    # Missing tier resolves to the highest populated tier <= n, or default_price.
    surface_prices: Mapped[dict | None] = mapped_column(JSONB, default=None)

    # Treatment characteristics.
    # treatment_scope aligns with Treatment.scope enum:
    #   tooth / multi_tooth / global_mouth / global_arch
    treatment_scope: Mapped[str] = mapped_column(String(20), default="tooth")
    is_diagnostic: Mapped[bool] = mapped_column(Boolean, default=False)
    requires_surfaces: Mapped[bool] = mapped_column(Boolean, default=False)

    # Billing configuration
    billing_mode: Mapped[str] = mapped_column(
        String(20), default="on_completion"
    )  # on_completion, on_acceptance, manual

    # Material reference (placeholder for future inventory module)
    material_notes: Mapped[str | None] = mapped_column(Text)

    # Status
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)  # System-seeded item
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    # Relationships
    clinic: Mapped["Clinic"] = relationship()
    category: Mapped["TreatmentCategory"] = relationship(back_populates="items")
    vat_type_rel: Mapped["VatType | None"] = relationship(back_populates="catalog_items")
    odontogram_mapping: Mapped["TreatmentOdontogramMapping | None"] = relationship(
        back_populates="catalog_item", uselist=False, cascade="all, delete-orphan"
    )
    sessions: Mapped[list["CatalogItemSession"]] = relationship(
        back_populates="catalog_item",
        cascade="all, delete-orphan",
        order_by="CatalogItemSession.sequence",
    )

    __table_args__ = (
        # Partial: a deleted item frees its code. delete_item is a soft delete
        # with no restore, and get_item_by_code (the 409 pre-check) skips
        # deleted rows — a full constraint made a re-used code 500 (#736).
        # Scoped by code_system too (GitHub #49, DF-48): the same literal
        # code string is legitimately reused across different nomenclatures.
        Index(
            "uq_catalog_item_clinic_system_code",
            "clinic_id",
            "code_system",
            "internal_code",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("idx_catalog_items_clinic", "clinic_id"),
        Index("idx_catalog_items_category", "category_id"),
        Index("idx_catalog_items_active", "clinic_id", "is_active"),
        Index("idx_catalog_items_vat_type", "vat_type_id"),
    )


class CatalogItemSession(Base, TimestampMixin):
    """Session template for catalog items billed in stages.

    Defines the named steps of a multi-session treatment (e.g. Crown:
    "Toma de medidas" 200€ + "Colocación" 600€). When a catalog item
    is added to a treatment plan, the template is snapshotted into
    ``PlannedTreatmentItemSession`` rows owned by the plan; the
    template can evolve without affecting past instances.
    """

    __tablename__ = "catalog_item_sessions"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    catalog_item_id: Mapped[UUID] = mapped_column(
        ForeignKey("treatment_catalog_items.id", ondelete="CASCADE"), index=True
    )

    sequence: Mapped[int] = mapped_column(Integer)
    # Localized session label: {"es": "Toma de medidas", "en": "Impressions"}
    labels: Mapped[dict] = mapped_column(JSONB, default=dict)
    default_price: Mapped[Decimal] = mapped_column(Numeric(10, 2))

    # Relationships
    catalog_item: Mapped["TreatmentCatalogItem"] = relationship(back_populates="sessions")

    __table_args__ = (
        UniqueConstraint("catalog_item_id", "sequence", name="uq_catalog_session_item_sequence"),
        Index("idx_catalog_sessions_item", "catalog_item_id"),
    )


class TreatmentBundle(Base, TimestampMixin):
    """A priced package of catalog items (GitHub #50, DF-49 · B10).

    Stores only ``bundle_price`` — never a discount field. The discount
    a bundle implies is always *derived* at consumption time as
    ``max(0, members_subtotal_now - bundle_price)``, computed fresh from
    each member's *current* ``default_price``. This is what makes a
    catalog price change retroactively visible on the bundle's own
    display (no second, possibly-stale copy of the discount to keep in
    sync) — see ``budget.pricing.allocate_bundle_discount``, the
    consumer of that derived value.
    """

    __tablename__ = "treatment_bundles"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)

    names: Mapped[dict] = mapped_column(JSONB, default=dict)  # {"en": "Smile Package"}
    descriptions: Mapped[dict | None] = mapped_column(JSONB, default=dict)

    # The flat price the clinic charges for the whole package. Validated
    # at create/update time against the live sum of member prices (see
    # TreatmentBundleService) — never allowed to exceed it.
    bundle_price: Mapped[Decimal] = mapped_column(Numeric(10, 2))

    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    clinic: Mapped["Clinic"] = relationship()
    members: Mapped[list["TreatmentBundleMember"]] = relationship(
        back_populates="bundle",
        cascade="all, delete-orphan",
        order_by="TreatmentBundleMember.sequence",
    )

    __table_args__ = (
        Index("idx_treatment_bundles_clinic", "clinic_id"),
        Index("idx_treatment_bundles_active", "clinic_id", "is_active"),
    )


class TreatmentBundleMember(Base, TimestampMixin):
    """One catalog item inside a :class:`TreatmentBundle`, with a quantity."""

    __tablename__ = "treatment_bundle_members"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    bundle_id: Mapped[UUID] = mapped_column(
        ForeignKey("treatment_bundles.id", ondelete="CASCADE"), index=True
    )
    catalog_item_id: Mapped[UUID] = mapped_column(
        ForeignKey("treatment_catalog_items.id"), index=True
    )

    quantity: Mapped[int] = mapped_column(Integer, default=1)
    sequence: Mapped[int] = mapped_column(Integer, default=0)

    bundle: Mapped["TreatmentBundle"] = relationship(back_populates="members")
    catalog_item: Mapped["TreatmentCatalogItem"] = relationship()

    __table_args__ = (
        UniqueConstraint("bundle_id", "catalog_item_id", name="uq_bundle_member_bundle_item"),
        Index("idx_bundle_members_bundle", "bundle_id"),
        Index("idx_bundle_members_catalog_item", "catalog_item_id"),
    )


class CatalogImportLog(Base, TimestampMixin):
    """Audit trail for a committed catalog CSV/XLSX import (GitHub #51, DF-50 · B11).

    One row per non-dry-run commit, written in the same transaction as
    the created/updated items (mirrors ``patients.PatientImportLog``).
    Never written on a dry run.
    """

    __tablename__ = "catalog_import_logs"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)

    source: Mapped[str] = mapped_column(String(10))  # "csv" | "xlsx"
    total_rows: Mapped[int] = mapped_column(Integer, default=0)
    created_count: Mapped[int] = mapped_column(Integer, default=0)
    updated_count: Mapped[int] = mapped_column(Integer, default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, default=0)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    performed_by_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))

    clinic: Mapped["Clinic"] = relationship()

    __table_args__ = (Index("idx_catalog_import_logs_clinic", "clinic_id", "created_at"),)


class TreatmentOdontogramMapping(Base, TimestampMixin):
    """Bridge between catalog items and odontogram visualization.

    Maps a catalog item to an existing odontogram treatment type,
    preserving the visualization rules from the constants file.
    """

    __tablename__ = "treatment_odontogram_mappings"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    clinic_id: Mapped[UUID] = mapped_column(ForeignKey("clinics.id"), index=True)
    catalog_item_id: Mapped[UUID] = mapped_column(
        ForeignKey("treatment_catalog_items.id", ondelete="CASCADE"), unique=True
    )

    # Odontogram integration: the clinical type that drives visualization.
    # Maps to Treatment.clinical_type (bridge, crown, filling_composite, ...).
    odontogram_treatment_type: Mapped[str] = mapped_column(String(30))

    # Visualization layers. Each entry renders on top of the previous.
    # Example:
    # [
    #   {"layer": "cenital_pattern", "pattern": "diagonal_stripes", "color": "#F59E0B"},
    #   {"layer": "lateral_icon",    "icon": "implant",            "color": "#10B981"}
    # ]
    # Supported layers:
    #   - pulp_fill:      {"color": str, "extent"?: "partial_1_2"|"partial_2_3"|"full"|"overfill"}
    #   - occlusal_surface: {"color": str, "kind"?: "solid_fill"|"dot"|"outline"}
    #   - lateral_icon:    {"icon": str, "color"?: str}
    #   - cenital_pattern: {"pattern": str, "color": str}
    visualization_rules: Mapped[list] = mapped_column(JSONB, default=list)
    # Free-form extras (rarely needed; layer-level config lives inside visualization_rules).
    visualization_config: Mapped[dict] = mapped_column(JSONB, default=dict)

    # Clinical category for TreatmentBar grouping
    clinical_category: Mapped[str] = mapped_column(
        String(20)
    )  # diagnostico, restauradora, cirugia, endodoncia, ortodoncia

    # Relationships
    clinic: Mapped["Clinic"] = relationship()
    catalog_item: Mapped["TreatmentCatalogItem"] = relationship(back_populates="odontogram_mapping")

    __table_args__ = (
        Index("idx_odontogram_mapping_clinic", "clinic_id"),
        Index("idx_odontogram_mapping_type", "odontogram_treatment_type"),
    )
