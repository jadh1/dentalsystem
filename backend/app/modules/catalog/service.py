"""Catalog module service layer - business logic."""

from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from .models import (
    CatalogItemSession,
    TreatmentBundle,
    TreatmentBundleMember,
    TreatmentCatalogItem,
    TreatmentCategory,
    TreatmentOdontogramMapping,
    VatType,
)

# Rounding tolerance when comparing session sum vs. item total.
SESSION_SUM_TOLERANCE = Decimal("0.01")


class SessionTemplateError(ValueError):
    """Raised when a session template fails validation (sum mismatch, etc.)."""


# Nullable item columns a client can clear by sending ``null``.
_CLEARABLE_ITEM_FIELDS = frozenset(
    {"default_price", "cost_price", "default_duration_minutes", "code_system_version"}
)


def validate_session_template(
    item_total: Decimal | None,
    sessions: list[dict] | None,
) -> None:
    """Validate that session amounts sum to the item's total.

    ``sessions`` is a list of dicts with at least a ``default_price`` (or
    ``amount``) key. When the list is empty or None this is a no-op
    (single-session item). When ``item_total`` is None and sessions are
    provided we raise — sessions require a known total to validate
    against.
    """

    if not sessions:
        return
    if item_total is None:
        raise SessionTemplateError("Cannot define sessions when the item has no default_price")
    key = "default_price" if "default_price" in sessions[0] else "amount"
    total = sum((Decimal(str(s[key])) for s in sessions), Decimal("0"))
    if abs(total - Decimal(str(item_total))) > SESSION_SUM_TOLERANCE:
        raise SessionTemplateError(
            f"Sum of session prices ({total}) must equal item total ({item_total})"
        )


# Default VAT types to seed for new clinics
DEFAULT_VAT_TYPES = [
    {
        "names": {
            "es": "Exento",
            "en": "Exempt",
            "fr": "Exonéré",
            "ta": "வரி விலக்கு",
            "te": "పన్ను మినహాయింపు",
            "hi": "कर-मुक्त",
        },
        "rate": 0.0,
        "is_default": True,
        "is_system": True,
    },
    {
        "names": {
            "es": "Reducido (10%)",
            "en": "Reduced (10%)",
            "fr": "Réduit (10%)",
            "ta": "குறைக்கப்பட்ட விகிதம் (10%)",
            "te": "తగ్గించిన రేటు (10%)",
            "hi": "घटी हुई दर (10%)",
        },
        "rate": 10.0,
        "is_default": False,
        "is_system": True,
    },
    {
        "names": {
            "es": "General (21%)",
            "en": "Standard (21%)",
            "fr": "Général (21%)",
            "ta": "பொதுவான விகிதம் (21%)",
            "te": "సాధారణ రేటు (21%)",
            "hi": "सामान्य दर (21%)",
        },
        "rate": 21.0,
        "is_default": False,
        "is_system": True,
    },
]


class VatTypeService:
    """Service for VAT type operations."""

    @staticmethod
    async def list_vat_types(
        db: AsyncSession,
        clinic_id: UUID,
        include_inactive: bool = False,
    ) -> list[VatType]:
        """List all VAT types for a clinic."""
        query = select(VatType).where(VatType.clinic_id == clinic_id)

        if not include_inactive:
            query = query.where(VatType.is_active.is_(True))

        query = query.order_by(VatType.rate, VatType.created_at)
        result = await db.execute(query)
        return list(result.scalars().all())

    @staticmethod
    async def get_vat_type(
        db: AsyncSession,
        clinic_id: UUID,
        vat_type_id: UUID,
    ) -> VatType | None:
        """Get a VAT type by ID."""
        result = await db.execute(
            select(VatType).where(
                VatType.id == vat_type_id,
                VatType.clinic_id == clinic_id,
            )
        )
        return result.scalar_one_or_none()

    @staticmethod
    async def get_default_vat_type(
        db: AsyncSession,
        clinic_id: UUID,
    ) -> VatType | None:
        """Get the default VAT type for a clinic."""
        result = await db.execute(
            select(VatType).where(
                VatType.clinic_id == clinic_id,
                VatType.is_default.is_(True),
                VatType.is_active.is_(True),
            )
        )
        return result.scalar_one_or_none()

    @staticmethod
    async def create_vat_type(
        db: AsyncSession,
        clinic_id: UUID,
        data: dict,
    ) -> VatType:
        """Create a new VAT type."""
        # If setting as default, unset existing default
        if data.get("is_default"):
            await VatTypeService._unset_default(db, clinic_id)

        vat_type = VatType(clinic_id=clinic_id, **data)
        db.add(vat_type)
        await db.flush()
        return vat_type

    @staticmethod
    async def update_vat_type(
        db: AsyncSession,
        clinic_id: UUID,
        vat_type: VatType,
        data: dict,
    ) -> VatType:
        """Update a VAT type."""
        # If setting as default, unset existing default first
        if data.get("is_default") and not vat_type.is_default:
            await VatTypeService._unset_default(db, clinic_id)

        for key, value in data.items():
            if value is not None:
                setattr(vat_type, key, value)

        await db.flush()
        return vat_type

    @staticmethod
    async def delete_vat_type(
        db: AsyncSession,
        vat_type: VatType,
    ) -> None:
        """Soft-delete a VAT type (set inactive)."""
        vat_type.is_active = False
        await db.flush()

    @staticmethod
    async def ensure_default_vat_types(
        db: AsyncSession,
        clinic_id: UUID,
    ) -> list[VatType]:
        """Ensure default VAT types exist for a clinic. Creates them if missing."""
        existing = await VatTypeService.list_vat_types(db, clinic_id, include_inactive=True)

        if existing:
            return existing

        # Create default VAT types
        created = []
        for vat_config in DEFAULT_VAT_TYPES:
            vat_type = VatType(clinic_id=clinic_id, **vat_config)
            db.add(vat_type)
            created.append(vat_type)

        await db.flush()
        return created

    @staticmethod
    async def _unset_default(
        db: AsyncSession,
        clinic_id: UUID,
    ) -> None:
        """Unset the current default VAT type for a clinic."""
        result = await db.execute(
            select(VatType).where(
                VatType.clinic_id == clinic_id,
                VatType.is_default.is_(True),
            )
        )
        current_default = result.scalar_one_or_none()
        if current_default:
            current_default.is_default = False


class CategoryService:
    """Service for treatment category operations."""

    @staticmethod
    async def list_categories(
        db: AsyncSession,
        clinic_id: UUID,
        include_inactive: bool = False,
    ) -> list[TreatmentCategory]:
        """List all categories for a clinic."""
        query = select(TreatmentCategory).where(TreatmentCategory.clinic_id == clinic_id)

        if not include_inactive:
            query = query.where(TreatmentCategory.is_active.is_(True))

        query = query.order_by(TreatmentCategory.display_order, TreatmentCategory.key)
        result = await db.execute(query)
        return list(result.scalars().all())

    @staticmethod
    async def get_category_tree(
        db: AsyncSession,
        clinic_id: UUID,
    ) -> list[TreatmentCategory]:
        """Get categories as a tree structure (top-level categories only).

        Children are loaded via relationship.
        """
        query = (
            select(TreatmentCategory)
            .where(
                TreatmentCategory.clinic_id == clinic_id,
                TreatmentCategory.parent_id.is_(None),
                TreatmentCategory.is_active.is_(True),
            )
            .order_by(TreatmentCategory.display_order)
        )
        result = await db.execute(query)
        return list(result.scalars().all())

    @staticmethod
    async def get_category(
        db: AsyncSession,
        clinic_id: UUID,
        category_id: UUID,
        include_inactive: bool = False,
    ) -> TreatmentCategory | None:
        """Get a category by ID."""
        query = select(TreatmentCategory).where(
            TreatmentCategory.id == category_id,
            TreatmentCategory.clinic_id == clinic_id,
        )
        if not include_inactive:
            query = query.where(TreatmentCategory.is_active.is_(True))
        result = await db.execute(query)
        return result.scalar_one_or_none()

    @staticmethod
    async def get_category_by_key(
        db: AsyncSession,
        clinic_id: UUID,
        key: str,
    ) -> TreatmentCategory | None:
        """Get a category by its key."""
        result = await db.execute(
            select(TreatmentCategory).where(
                TreatmentCategory.clinic_id == clinic_id,
                TreatmentCategory.key == key,
            )
        )
        return result.scalar_one_or_none()

    @staticmethod
    async def create_category(
        db: AsyncSession,
        clinic_id: UUID,
        data: dict,
    ) -> TreatmentCategory:
        """Create a new category."""
        category = TreatmentCategory(clinic_id=clinic_id, **data)
        db.add(category)
        await db.flush()
        return category

    @staticmethod
    async def update_category(
        db: AsyncSession,
        category: TreatmentCategory,
        data: dict,
    ) -> TreatmentCategory:
        """Update a category."""
        for key, value in data.items():
            if value is not None:
                setattr(category, key, value)
        await db.flush()
        return category

    @staticmethod
    async def delete_category(
        db: AsyncSession,
        category: TreatmentCategory,
        soft: bool = True,
    ) -> None:
        """Delete a category (soft delete by default)."""
        if soft:
            category.is_active = False
            await db.flush()
        else:
            await db.delete(category)
            await db.flush()


class CatalogService:
    """Service for catalog item operations."""

    @staticmethod
    async def list_items(
        db: AsyncSession,
        clinic_id: UUID,
        page: int = 1,
        page_size: int = 20,
        category_id: UUID | None = None,
        is_active: bool | None = True,
        treatment_scope: str | None = None,
        has_odontogram_mapping: bool | None = None,
        search_query: str | None = None,
    ) -> tuple[list[TreatmentCatalogItem], int]:
        """List catalog items with filtering and pagination."""
        page_size = min(max(page_size, 1), 100)
        offset = (page - 1) * page_size

        conditions = [
            TreatmentCatalogItem.clinic_id == clinic_id,
            TreatmentCatalogItem.deleted_at.is_(None),
        ]

        if is_active is not None:
            conditions.append(TreatmentCatalogItem.is_active == is_active)

        if category_id:
            conditions.append(TreatmentCatalogItem.category_id == category_id)

        if treatment_scope:
            conditions.append(TreatmentCatalogItem.treatment_scope == treatment_scope)

        if has_odontogram_mapping is not None:
            if has_odontogram_mapping:
                conditions.append(TreatmentCatalogItem.odontogram_mapping.has())
            else:
                conditions.append(~TreatmentCatalogItem.odontogram_mapping.has())

        if search_query:
            # Search in internal_code and names (JSONB)
            from sqlalchemy.dialects.postgresql import TEXT

            search_pattern = f"%{search_query}%"
            conditions.append(
                or_(
                    TreatmentCatalogItem.internal_code.ilike(search_pattern),
                    # Cast JSONB to text for searching
                    func.cast(TreatmentCatalogItem.names, TEXT).ilike(search_pattern),
                )
            )

        total = (
            await db.execute(select(func.count(TreatmentCatalogItem.id)).where(*conditions))
        ).scalar() or 0

        query = (
            select(TreatmentCatalogItem)
            .where(*conditions)
            .options(
                joinedload(TreatmentCatalogItem.category),
                joinedload(TreatmentCatalogItem.odontogram_mapping),
                joinedload(TreatmentCatalogItem.vat_type_rel),
                selectinload(TreatmentCatalogItem.sessions),
            )
            .order_by(
                TreatmentCatalogItem.category_id,
                TreatmentCatalogItem.internal_code,
                TreatmentCatalogItem.id,
            )
            .offset(offset)
            .limit(page_size)
        )

        result = await db.execute(query)
        items = result.unique().scalars().all()

        return list(items), total

    @staticmethod
    async def list_items_for_export(
        db: AsyncSession,
        clinic_id: UUID,
    ) -> list[TreatmentCatalogItem]:
        """All active, non-deleted items for CSV/XLSX export (GitHub #51,
        DF-50 · B11) — unbounded, unlike ``list_items``'s page-size-100
        clamp."""
        result = await db.execute(
            select(TreatmentCatalogItem)
            .where(
                TreatmentCatalogItem.clinic_id == clinic_id,
                TreatmentCatalogItem.deleted_at.is_(None),
            )
            .options(joinedload(TreatmentCatalogItem.category))
            .order_by(TreatmentCatalogItem.internal_code, TreatmentCatalogItem.id)
        )
        return list(result.unique().scalars().all())

    @staticmethod
    async def get_item(
        db: AsyncSession,
        clinic_id: UUID,
        item_id: UUID,
    ) -> TreatmentCatalogItem | None:
        """Get a catalog item by ID with related data."""
        result = await db.execute(
            select(TreatmentCatalogItem)
            .where(
                TreatmentCatalogItem.id == item_id,
                TreatmentCatalogItem.clinic_id == clinic_id,
                TreatmentCatalogItem.deleted_at.is_(None),
            )
            .options(
                joinedload(TreatmentCatalogItem.category),
                joinedload(TreatmentCatalogItem.odontogram_mapping),
                joinedload(TreatmentCatalogItem.vat_type_rel),
                selectinload(TreatmentCatalogItem.sessions),
            )
        )
        return result.unique().scalar_one_or_none()

    @staticmethod
    async def get_item_by_code(
        db: AsyncSession,
        clinic_id: UUID,
        internal_code: str,
        code_system: str = "internal",
    ) -> TreatmentCatalogItem | None:
        """Get a catalog item by its (code_system, internal_code) pair.

        GitHub #49 (DF-48): the same literal code can exist once per
        system — a lookup scoped only by ``internal_code`` would treat
        a CCAM code and an unrelated CDT code sharing that string as
        the same item.
        """
        result = await db.execute(
            select(TreatmentCatalogItem)
            .where(
                TreatmentCatalogItem.clinic_id == clinic_id,
                TreatmentCatalogItem.code_system == code_system,
                TreatmentCatalogItem.internal_code == internal_code,
                TreatmentCatalogItem.deleted_at.is_(None),
            )
            .options(
                joinedload(TreatmentCatalogItem.category),
                joinedload(TreatmentCatalogItem.odontogram_mapping),
                joinedload(TreatmentCatalogItem.vat_type_rel),
                selectinload(TreatmentCatalogItem.sessions),
            )
        )
        return result.unique().scalar_one_or_none()

    @staticmethod
    async def create_item(
        db: AsyncSession,
        clinic_id: UUID,
        data: dict,
    ) -> TreatmentCatalogItem:
        """Create a new catalog item."""
        # Extract relations to handle separately
        odontogram_data = data.pop("odontogram_mapping", None)
        sessions_data = data.pop("sessions", None)

        # Validate session template against the item total
        validate_session_template(data.get("default_price"), sessions_data)

        # If no vat_type_id provided, use clinic default
        if not data.get("vat_type_id"):
            default_vat = await VatTypeService.get_default_vat_type(db, clinic_id)
            if default_vat:
                data["vat_type_id"] = default_vat.id

        item = TreatmentCatalogItem(clinic_id=clinic_id, **data)
        db.add(item)
        await db.flush()

        if odontogram_data:
            mapping = TreatmentOdontogramMapping(
                clinic_id=clinic_id,
                catalog_item_id=item.id,
                **odontogram_data,
            )
            db.add(mapping)

        if sessions_data:
            for idx, session_data in enumerate(sessions_data, start=1):
                db.add(
                    CatalogItemSession(
                        catalog_item_id=item.id,
                        sequence=session_data.get("sequence") or idx,
                        labels=session_data.get("labels") or {},
                        default_price=Decimal(str(session_data["default_price"])),
                    )
                )

        await db.flush()
        return item

    @staticmethod
    async def update_item(
        db: AsyncSession,
        clinic_id: UUID,
        item: TreatmentCatalogItem,
        data: dict,
    ) -> TreatmentCatalogItem:
        """Update a catalog item.

        ``sessions`` semantics: omitted key = leave template untouched;
        present key (list or empty list) = replace template atomically.
        """
        odontogram_data = data.pop("odontogram_mapping", None)
        sessions_data = data.pop("sessions", "__not_provided__")

        # Determine effective total for sessions validation
        effective_total = data["default_price"] if "default_price" in data else item.default_price
        if sessions_data != "__not_provided__":
            validate_session_template(effective_total, sessions_data)

        for key, value in data.items():
            # None means "not sent" for every field but the nullable price
            # and duration, where an explicit None clears the stored value.
            if value is not None or key in _CLEARABLE_ITEM_FIELDS:
                setattr(item, key, value)

        if odontogram_data:
            if item.odontogram_mapping:
                for key, value in odontogram_data.items():
                    setattr(item.odontogram_mapping, key, value)
            else:
                mapping = TreatmentOdontogramMapping(
                    clinic_id=clinic_id,
                    catalog_item_id=item.id,
                    **odontogram_data,
                )
                db.add(mapping)

        if sessions_data != "__not_provided__":
            # Clear via relationship so `delete-orphan` cascade removes
            # the old rows during flush; raw DELETE would leave the
            # ORM session's collection cache stale.
            item.sessions.clear()
            await db.flush()
            for idx, session_data in enumerate(sessions_data or [], start=1):
                item.sessions.append(
                    CatalogItemSession(
                        sequence=session_data.get("sequence") or idx,
                        labels=session_data.get("labels") or {},
                        default_price=Decimal(str(session_data["default_price"])),
                    )
                )

        await db.flush()
        return item

    @staticmethod
    async def delete_item(
        db: AsyncSession,
        item: TreatmentCatalogItem,
        hard: bool = False,
    ) -> None:
        """Delete a catalog item (soft delete by default)."""
        if hard:
            await db.delete(item)
        else:
            from datetime import UTC, datetime

            item.deleted_at = datetime.now(UTC)
            item.is_active = False

        await db.flush()

    @staticmethod
    async def search_items(
        db: AsyncSession,
        clinic_id: UUID,
        query: str,
        limit: int = 20,
    ) -> list[TreatmentCatalogItem]:
        """Search catalog items by name or code."""
        from sqlalchemy.dialects.postgresql import TEXT

        search_pattern = f"%{query}%"

        result = await db.execute(
            select(TreatmentCatalogItem)
            .where(
                TreatmentCatalogItem.clinic_id == clinic_id,
                TreatmentCatalogItem.is_active.is_(True),
                TreatmentCatalogItem.deleted_at.is_(None),
                or_(
                    TreatmentCatalogItem.internal_code.ilike(search_pattern),
                    # Cast JSONB to text for searching
                    func.cast(TreatmentCatalogItem.names, TEXT).ilike(search_pattern),
                ),
            )
            .options(
                joinedload(TreatmentCatalogItem.category),
                joinedload(TreatmentCatalogItem.vat_type_rel),
            )
            .limit(limit)
        )
        return list(result.unique().scalars().all())

    @staticmethod
    async def get_popular_items(
        db: AsyncSession,
        clinic_id: UUID,
        limit: int = 8,
    ) -> list[TreatmentCatalogItem]:
        """Get popular catalog items by usage count in budgets and invoices.

        Usage counts come from sibling modules (``budget_items``,
        ``invoice_items``) that depend on catalog — not the other way
        round. To avoid pulling their ORM models into the foundational
        catalog module (which would invert the DAG and block uninstall
        of billing/budget) we read their tables through a raw
        ``UNION ALL`` SQL fragment. Table names are the only contract;
        a rename in either module must be coordinated here (same
        coupling as the previous import, now expressed as a SQL
        string and free of cross-module Python imports).
        """
        usage_rows = (
            await db.execute(
                text(
                    """
                    SELECT catalog_item_id, COUNT(*) AS n
                    FROM (
                        SELECT catalog_item_id FROM budget_items
                        WHERE clinic_id = :clinic_id
                          AND catalog_item_id IS NOT NULL
                        UNION ALL
                        SELECT catalog_item_id FROM invoice_items
                        WHERE clinic_id = :clinic_id
                          AND catalog_item_id IS NOT NULL
                    ) AS usage
                    GROUP BY catalog_item_id
                    ORDER BY n DESC
                    LIMIT :limit
                    """
                ),
                {"clinic_id": clinic_id, "limit": limit},
            )
        ).all()

        ranked_ids: list[UUID] = [row.catalog_item_id for row in usage_rows]

        if not ranked_ids:
            # Cold-start clinic with no budgets/invoices yet — fall
            # back to the most recently created active items so the UI
            # still has something to render.
            result = await db.execute(
                select(TreatmentCatalogItem)
                .where(
                    TreatmentCatalogItem.clinic_id == clinic_id,
                    TreatmentCatalogItem.is_active.is_(True),
                    TreatmentCatalogItem.deleted_at.is_(None),
                )
                .options(
                    joinedload(TreatmentCatalogItem.category),
                    joinedload(TreatmentCatalogItem.vat_type_rel),
                )
                .order_by(TreatmentCatalogItem.created_at.desc())
                .limit(limit)
            )
            return list(result.unique().scalars().all())

        result = await db.execute(
            select(TreatmentCatalogItem)
            .where(
                TreatmentCatalogItem.clinic_id == clinic_id,
                TreatmentCatalogItem.id.in_(ranked_ids),
                TreatmentCatalogItem.is_active.is_(True),
                TreatmentCatalogItem.deleted_at.is_(None),
            )
            .options(
                joinedload(TreatmentCatalogItem.category),
                joinedload(TreatmentCatalogItem.vat_type_rel),
            )
        )
        items_by_id = {item.id: item for item in result.unique().scalars().all()}
        # Preserve the count-ordered ranking from the raw query.
        return [items_by_id[i] for i in ranked_ids if i in items_by_id]


class BundlePriceError(ValueError):
    """Raised when a bundle's price exceeds the live sum of its members (GitHub #50, DF-49)."""


class BundleMemberError(ValueError):
    """Raised when a bundle member references a missing/cross-clinic catalog item."""


async def _resolve_bundle_members_subtotal(
    db: AsyncSession,
    clinic_id: UUID,
    members_data: list[dict],
) -> Decimal:
    """Resolve every member's catalog item (same-clinic, not soft-deleted) and
    return the live sum of ``default_price * quantity``.

    A catalog item with no ``default_price`` contributes 0 — it never makes
    a bundle_price validation impossible, it just can't itself be discounted
    away from.
    """
    if not members_data:
        raise BundleMemberError("A bundle must have at least one member")

    item_ids = {member["catalog_item_id"] for member in members_data}
    result = await db.execute(
        select(TreatmentCatalogItem).where(
            TreatmentCatalogItem.id.in_(item_ids),
            TreatmentCatalogItem.clinic_id == clinic_id,
            TreatmentCatalogItem.deleted_at.is_(None),
        )
    )
    items_by_id = {item.id: item for item in result.scalars().all()}

    subtotal = Decimal("0")
    for member in members_data:
        item = items_by_id.get(member["catalog_item_id"])
        if item is None:
            raise BundleMemberError(
                f"Catalog item {member['catalog_item_id']} not found in this clinic"
            )
        if item.default_price is not None:
            subtotal += Decimal(str(item.default_price)) * member.get("quantity", 1)
    return subtotal


class TreatmentBundleService:
    """Service for treatment-bundle operations (GitHub #50, DF-49 · B10).

    A bundle stores only ``bundle_price`` — never a discount. The price is
    validated against the *live* sum of its members' current
    ``default_price * quantity`` on every create/update, so it can never be
    set (or silently left) above what the members themselves are worth.
    """

    @staticmethod
    async def list_bundles(
        db: AsyncSession,
        clinic_id: UUID,
        include_inactive: bool = False,
    ) -> list[TreatmentBundle]:
        """List bundles for a clinic."""
        query = select(TreatmentBundle).where(
            TreatmentBundle.clinic_id == clinic_id,
            TreatmentBundle.deleted_at.is_(None),
        )
        if not include_inactive:
            query = query.where(TreatmentBundle.is_active.is_(True))
        query = query.options(
            selectinload(TreatmentBundle.members).joinedload(TreatmentBundleMember.catalog_item)
        ).order_by(TreatmentBundle.created_at)
        result = await db.execute(query)
        return list(result.unique().scalars().all())

    @staticmethod
    async def get_bundle(
        db: AsyncSession,
        clinic_id: UUID,
        bundle_id: UUID,
    ) -> TreatmentBundle | None:
        """Get a bundle by ID with its members eager-loaded."""
        result = await db.execute(
            select(TreatmentBundle)
            .where(
                TreatmentBundle.id == bundle_id,
                TreatmentBundle.clinic_id == clinic_id,
                TreatmentBundle.deleted_at.is_(None),
            )
            .options(
                selectinload(TreatmentBundle.members).joinedload(TreatmentBundleMember.catalog_item)
            )
        )
        return result.unique().scalar_one_or_none()

    @staticmethod
    async def create_bundle(
        db: AsyncSession,
        clinic_id: UUID,
        data: dict,
    ) -> TreatmentBundle:
        """Create a bundle. Raises ``BundlePriceError``/``BundleMemberError``."""
        members_data = data.pop("members")
        subtotal = await _resolve_bundle_members_subtotal(db, clinic_id, members_data)
        if data["bundle_price"] > subtotal:
            raise BundlePriceError(
                f"Bundle price ({data['bundle_price']}) cannot exceed the sum of its "
                f"members' prices ({subtotal})"
            )

        bundle = TreatmentBundle(clinic_id=clinic_id, **data)
        db.add(bundle)
        await db.flush()

        for idx, member in enumerate(members_data):
            db.add(
                TreatmentBundleMember(
                    bundle_id=bundle.id,
                    catalog_item_id=member["catalog_item_id"],
                    quantity=member.get("quantity", 1),
                    sequence=member.get("sequence", idx),
                )
            )
        await db.flush()
        return bundle

    @staticmethod
    async def update_bundle(
        db: AsyncSession,
        clinic_id: UUID,
        bundle: TreatmentBundle,
        data: dict,
    ) -> TreatmentBundle:
        """Update a bundle. ``members`` semantics mirror catalog items'
        ``sessions``: omitted key = leave membership untouched; present key
        (list, even empty — though an empty list fails member validation) =
        replace membership atomically. The price is re-validated against
        whichever member set is effective after this call, using each
        member's *current* catalog price, not a stale snapshot.
        """
        members_data = data.pop("members", "__not_provided__")
        effective_members = (
            members_data
            if members_data != "__not_provided__"
            else [
                {"catalog_item_id": m.catalog_item_id, "quantity": m.quantity}
                for m in bundle.members
            ]
        )
        effective_price = data.get("bundle_price", bundle.bundle_price)

        subtotal = await _resolve_bundle_members_subtotal(db, clinic_id, effective_members)
        if effective_price > subtotal:
            raise BundlePriceError(
                f"Bundle price ({effective_price}) cannot exceed the sum of its "
                f"members' prices ({subtotal})"
            )

        for key, value in data.items():
            if value is not None:
                setattr(bundle, key, value)

        if members_data != "__not_provided__":
            bundle.members.clear()
            await db.flush()
            for idx, member in enumerate(members_data):
                bundle.members.append(
                    TreatmentBundleMember(
                        catalog_item_id=member["catalog_item_id"],
                        quantity=member.get("quantity", 1),
                        sequence=member.get("sequence", idx),
                    )
                )

        await db.flush()
        return bundle

    @staticmethod
    async def delete_bundle(db: AsyncSession, bundle: TreatmentBundle) -> None:
        """Soft-delete a bundle."""
        from datetime import UTC, datetime

        bundle.deleted_at = datetime.now(UTC)
        bundle.is_active = False
        await db.flush()

    @staticmethod
    async def catalog_item_is_in_active_bundle(
        db: AsyncSession,
        clinic_id: UUID,
        catalog_item_id: UUID,
    ) -> bool:
        """True if ``catalog_item_id`` is a member of any non-deleted bundle.

        The first FK-style delete guard this module has had (GitHub #50,
        DF-49): soft-deleting a catalog item has never previously needed to
        check for references, since the row simply stays and ``deleted_at``
        is a marker nothing else depended on breaking cleanly around. A
        bundle does depend on it — its price validation reads the member's
        *live* price, so a deleted member would silently drop out of that
        sum. Called from the item-delete endpoint, not from
        ``CatalogService.delete_item`` itself (that method is reused by
        other, bundle-unaware callers).
        """
        result = await db.execute(
            select(TreatmentBundleMember.id)
            .join(TreatmentBundle, TreatmentBundleMember.bundle_id == TreatmentBundle.id)
            .where(
                TreatmentBundleMember.catalog_item_id == catalog_item_id,
                TreatmentBundle.clinic_id == clinic_id,
                TreatmentBundle.deleted_at.is_(None),
            )
            .limit(1)
        )
        return result.scalar_one_or_none() is not None


class OdontogramCatalogService:
    """Service for odontogram-catalog integration."""

    @staticmethod
    async def get_odontogram_treatments(
        db: AsyncSession,
        clinic_id: UUID,
    ) -> list[dict]:
        """Get catalog items with odontogram mappings for the TreatmentBar.

        Returns a list of treatments grouped by clinical category.
        """
        result = await db.execute(
            select(TreatmentCatalogItem)
            .where(
                TreatmentCatalogItem.clinic_id == clinic_id,
                TreatmentCatalogItem.is_active.is_(True),
                TreatmentCatalogItem.deleted_at.is_(None),
            )
            .options(
                joinedload(TreatmentCatalogItem.category),
                joinedload(TreatmentCatalogItem.odontogram_mapping),
            )
        )

        items = result.unique().scalars().all()

        # Keep mapped items (paintable on the chart) plus unmapped global-scope
        # items (no per-tooth visualization needed — offered in the plan UI).
        # Unmapped tooth/multi_tooth items stay excluded: they can be neither
        # visualized nor applied.
        treatments = []
        for item in items:
            mapping = item.odontogram_mapping
            if not mapping and item.treatment_scope not in ("global_mouth", "global_arch"):
                continue
            treatments.append(
                {
                    "id": str(item.id),
                    "internal_code": item.internal_code,
                    "names": item.names,
                    "default_price": float(item.default_price) if item.default_price else None,
                    "treatment_scope": item.treatment_scope,
                    "requires_surfaces": item.requires_surfaces,
                    "is_diagnostic": item.is_diagnostic,
                    "pricing_strategy": item.pricing_strategy or "flat",
                    "pricing_config": item.pricing_config,
                    "surface_prices": item.surface_prices,
                    "odontogram_treatment_type": (
                        mapping.odontogram_treatment_type if mapping else None
                    ),
                    "visualization_rules": mapping.visualization_rules if mapping else [],
                    "visualization_config": mapping.visualization_config if mapping else {},
                    "clinical_category": mapping.clinical_category if mapping else None,
                    "category_key": item.category.key if item.category else None,
                    "category_names": item.category.names if item.category else {},
                }
            )

        return treatments

    @staticmethod
    async def get_treatments_by_category(
        db: AsyncSession,
        clinic_id: UUID,
    ) -> dict[str, list[dict]]:
        """Get odontogram treatments grouped by clinical category."""
        treatments = await OdontogramCatalogService.get_odontogram_treatments(db, clinic_id)

        # Group by clinical category (unmapped global items have none — skip them
        # so this endpoint's contract is unchanged)
        grouped: dict[str, list[dict]] = {}
        for treatment in treatments:
            category = treatment["clinical_category"]
            if category is None:
                continue
            if category not in grouped:
                grouped[category] = []
            grouped[category].append(treatment)

        return grouped
