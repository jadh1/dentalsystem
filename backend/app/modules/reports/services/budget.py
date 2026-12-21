"""Budget report service."""

from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import User
from app.modules.budget.models import Budget, BudgetItem
from app.modules.catalog.models import TreatmentCatalogItem


class BudgetReportService:
    """Service for budget reports."""

    @staticmethod
    async def get_summary(
        db: AsyncSession,
        clinic_id: UUID,
        date_from: date,
        date_to: date,
    ) -> dict[str, Any]:
        """Get budget summary for a period.

        Returns:
            - total_created: Number of budgets created
            - total_amount: Sum of all budget totals
            - accepted_count: Number of accepted budgets
            - accepted_amount: Sum of accepted budget totals
            - rejected_count: Number of rejected budgets
            - pending_count: Number of estimates awaiting a decision —
              ``draft`` (not yet sent) + ``sent`` (sent, no response yet)
            - draft_count / sent_count: the two ``pending_count`` states,
              split out individually
            - acceptance_rate: accepted / (accepted + rejected) — i.e.
              the share of *decided* estimates that were accepted. Same
              formula and denominator ``get_by_professional`` uses for
              its own ``acceptance_rate`` (GitHub #163) — previously
              this function used accepted/(accepted+rejected) while the
              per-professional breakdown used accepted/total_created
              under the identical field name, so the same cohort (one
              creator, 1 accepted + 1 rejected + 8 sent) read 50% here
              and 10% there.
            - conversion_rate: accepted / total_created — the
              created-to-accepted conversion ``get_by_professional`` used
              to mislabel as ``acceptance_rate``; kept as its own,
              separately-named metric instead of being folded into (or
              confused with) the decided-rate above.
            - average_value: Average budget total

        GitHub #163: budgets in ``sent`` (a real, distinct state in
        ``budget.workflow.VALID_TRANSITIONS`` — sent, awaiting the
        patient's decision) used to count in neither ``pending_count``
        nor any other bucket here, i.e. disappear from the summary
        entirely the moment an estimate was sent. They now count in
        ``pending_count`` (and its own ``sent_count`` breakdown).
        """
        # Get counts and totals by status
        result = await db.execute(
            select(
                func.count(Budget.id).label("total_created"),
                func.coalesce(func.sum(Budget.total), Decimal("0")).label("total_amount"),
                func.coalesce(func.sum(case((Budget.status == "accepted", 1), else_=0)), 0).label(
                    "accepted_count"
                ),
                func.coalesce(
                    func.sum(case((Budget.status == "accepted", Budget.total), else_=0)),
                    Decimal("0"),
                ).label("accepted_amount"),
                func.coalesce(func.sum(case((Budget.status == "rejected", 1), else_=0)), 0).label(
                    "rejected_count"
                ),
                func.coalesce(func.sum(case((Budget.status == "draft", 1), else_=0)), 0).label(
                    "draft_count"
                ),
                func.coalesce(func.sum(case((Budget.status == "sent", 1), else_=0)), 0).label(
                    "sent_count"
                ),
                func.coalesce(func.sum(case((Budget.status == "completed", 1), else_=0)), 0).label(
                    "completed_count"
                ),
                func.coalesce(
                    func.sum(case((Budget.status == "completed", Budget.total), else_=0)),
                    Decimal("0"),
                ).label("completed_amount"),
            ).where(
                Budget.clinic_id == clinic_id,
                Budget.created_at >= date_from,
                Budget.created_at < date_to + __import__("datetime").timedelta(days=1),
                Budget.deleted_at.is_(None),
            )
        )
        totals = result.one()
        pending_count = totals.draft_count + totals.sent_count

        # Decided acceptance rate — same denominator as get_by_professional.
        decided = totals.accepted_count + totals.rejected_count
        acceptance_rate = (totals.accepted_count / decided * 100) if decided > 0 else 0.0

        # Created-to-accepted conversion — kept distinct from the above.
        conversion_rate = (
            (totals.accepted_count / totals.total_created * 100)
            if totals.total_created > 0
            else 0.0
        )

        # Calculate average value
        average_value = (
            totals.total_amount / totals.total_created if totals.total_created > 0 else Decimal("0")
        )

        return {
            "period_start": date_from,
            "period_end": date_to,
            "total_created": totals.total_created,
            "total_amount": totals.total_amount,
            "accepted_count": totals.accepted_count,
            "accepted_amount": totals.accepted_amount,
            "rejected_count": totals.rejected_count,
            "pending_count": pending_count,
            "draft_count": totals.draft_count,
            "sent_count": totals.sent_count,
            "completed_count": totals.completed_count,
            "completed_amount": totals.completed_amount,
            "acceptance_rate": round(acceptance_rate, 1),
            "conversion_rate": round(conversion_rate, 1),
            "average_value": average_value,
        }

    @staticmethod
    async def get_by_professional(
        db: AsyncSession,
        clinic_id: UUID,
        date_from: date,
        date_to: date,
    ) -> list[dict[str, Any]]:
        """Get budget breakdown by professional.

        GitHub #163 (attribution): grouped by the actual treating
        professional (``Budget.assigned_professional_id``) when one is
        linked, falling back to the creator (``Budget.created_by``) only
        when no professional was ever assigned — a receptionist creating
        an estimate for a dentist used to attribute it to the
        receptionist under a field literally named ``professional_id``.

        GitHub #163 (rate): ``acceptance_rate`` here now uses the same
        decided-only denominator (accepted / (accepted + rejected)) as
        ``get_summary``'s own ``acceptance_rate`` — it previously divided
        by every budget ever created for this professional (including
        ones still pending, which can never have been "accepted or not"
        yet), reading as a different percentage than the summary card
        for the identical cohort. ``conversion_rate`` (accepted / total
        created) is this breakdown's equivalent of the old formula,
        kept as its own, separately-named metric.
        """
        professional_col = func.coalesce(Budget.assigned_professional_id, Budget.created_by)
        result = await db.execute(
            select(
                professional_col.label("professional_id"),
                func.count(Budget.id).label("budget_count"),
                func.coalesce(func.sum(Budget.total), Decimal("0")).label("total_amount"),
                func.coalesce(func.sum(case((Budget.status == "accepted", 1), else_=0)), 0).label(
                    "accepted_count"
                ),
                func.coalesce(func.sum(case((Budget.status == "rejected", 1), else_=0)), 0).label(
                    "rejected_count"
                ),
            )
            .where(
                Budget.clinic_id == clinic_id,
                Budget.created_at >= date_from,
                Budget.created_at < date_to + __import__("datetime").timedelta(days=1),
                Budget.deleted_at.is_(None),
            )
            .group_by(professional_col)
        )
        rows = result.all()

        # Get user names
        user_ids = [r.professional_id for r in rows if r.professional_id]
        user_names: dict[UUID, str] = {}
        if user_ids:
            result = await db.execute(select(User).where(User.id.in_(user_ids)))
            for user in result.scalars():
                user_names[user.id] = f"{user.first_name} {user.last_name}"

        return [
            {
                "professional_id": row.professional_id,
                "professional_name": user_names.get(row.professional_id, "-"),
                "budget_count": row.budget_count,
                "total_amount": row.total_amount,
                "accepted_count": row.accepted_count,
                "acceptance_rate": round(
                    (
                        row.accepted_count / (row.accepted_count + row.rejected_count) * 100
                        if (row.accepted_count + row.rejected_count) > 0
                        else 0
                    ),
                    1,
                ),
                "conversion_rate": round(
                    (row.accepted_count / row.budget_count * 100) if row.budget_count > 0 else 0,
                    1,
                ),
            }
            for row in rows
        ]

    @staticmethod
    async def get_by_treatment(
        db: AsyncSession,
        clinic_id: UUID,
        date_from: date,
        date_to: date,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Get most common treatments in budgets."""
        result = await db.execute(
            select(
                BudgetItem.catalog_item_id,
                func.count(BudgetItem.id).label("occurrence_count"),
                func.coalesce(func.sum(BudgetItem.quantity), 0).label("total_quantity"),
                func.coalesce(func.sum(BudgetItem.line_total), Decimal("0")).label("total_amount"),
            )
            .join(Budget, BudgetItem.budget_id == Budget.id)
            .where(
                Budget.clinic_id == clinic_id,
                Budget.created_at >= date_from,
                Budget.created_at < date_to + __import__("datetime").timedelta(days=1),
                Budget.deleted_at.is_(None),
                BudgetItem.catalog_item_id.isnot(None),
            )
            .group_by(BudgetItem.catalog_item_id)
            .order_by(func.count(BudgetItem.id).desc())
            .limit(limit)
        )
        rows = result.all()

        # Get treatment names
        catalog_ids = [r.catalog_item_id for r in rows if r.catalog_item_id]
        treatment_names: dict[UUID, str] = {}
        if catalog_ids:
            result = await db.execute(
                select(TreatmentCatalogItem).where(TreatmentCatalogItem.id.in_(catalog_ids))
            )
            for item in result.scalars():
                treatment_names[item.id] = item.names.get("es", item.internal_code)

        return [
            {
                "catalog_item_id": row.catalog_item_id,
                "treatment_name": treatment_names.get(row.catalog_item_id, "-"),
                "occurrence_count": row.occurrence_count,
                "total_quantity": row.total_quantity,
                "total_amount": row.total_amount,
            }
            for row in rows
        ]

    @staticmethod
    async def get_by_status(
        db: AsyncSession,
        clinic_id: UUID,
        date_from: date,
        date_to: date,
    ) -> list[dict[str, Any]]:
        """Get budget breakdown by status."""
        result = await db.execute(
            select(
                Budget.status,
                func.count(Budget.id).label("count"),
                func.coalesce(func.sum(Budget.total), Decimal("0")).label("total_amount"),
            )
            .where(
                Budget.clinic_id == clinic_id,
                Budget.created_at >= date_from,
                Budget.created_at < date_to + __import__("datetime").timedelta(days=1),
                Budget.deleted_at.is_(None),
            )
            .group_by(Budget.status)
        )

        return [
            {
                "status": row.status,
                "count": row.count,
                "total_amount": row.total_amount,
            }
            for row in result.all()
        ]
