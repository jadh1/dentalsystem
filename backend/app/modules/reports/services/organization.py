"""Organization-level report service (Phase 4 Batch 10)."""

from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic, ClinicMembership

from .billing import BillingReportService


class OrganizationReportService:
    """Cross-clinic aggregation, scoped to clinics the caller belongs to.

    There is no separate org-level role or permission table (Phase 4
    Batch 10, minimal design — see the master reconciliation report's
    own row): the acceptance criterion ("must not expose a location the
    requesting user has no membership in") is satisfied directly by
    scoping every aggregation to the caller's own ``ClinicMembership``
    rows, never to "every clinic in the organization".
    """

    @staticmethod
    async def _member_clinics(
        db: AsyncSession, user_id: UUID, organization_id: UUID
    ) -> list[Clinic]:
        result = await db.execute(
            select(Clinic)
            .join(ClinicMembership, ClinicMembership.clinic_id == Clinic.id)
            .where(
                ClinicMembership.user_id == user_id,
                Clinic.organization_id == organization_id,
            )
            .order_by(Clinic.name)
        )
        return list(result.scalars().all())

    @staticmethod
    async def billing_summary(
        db: AsyncSession,
        user_id: UUID,
        organization_id: UUID,
        date_from: date,
        date_to: date,
    ) -> dict[str, Any]:
        """Per-clinic billing summaries + organization totals.

        Invoice axis only, same off-books boundary as the single-clinic
        ``BillingReportService.get_summary`` this reuses per clinic — no
        logic is duplicated, only aggregated.
        """
        clinics = await OrganizationReportService._member_clinics(db, user_id, organization_id)

        rows: list[dict[str, Any]] = []
        total_invoiced = Decimal("0")
        total_paid = Decimal("0")
        total_pending = Decimal("0")
        invoice_count = 0
        paid_count = 0
        overdue_count = 0

        for clinic in clinics:
            summary = await BillingReportService.get_summary(db, clinic.id, date_from, date_to)
            rows.append(
                {
                    "clinic_id": clinic.id,
                    "clinic_name": clinic.name,
                    "total_invoiced": summary["total_invoiced"],
                    "total_paid": summary["total_paid"],
                    "total_pending": summary["total_pending"],
                    "invoice_count": summary["invoice_count"],
                    "paid_count": summary["paid_count"],
                    "overdue_count": summary["overdue_count"],
                }
            )
            total_invoiced += summary["total_invoiced"]
            total_paid += summary["total_paid"]
            total_pending += summary["total_pending"]
            invoice_count += summary["invoice_count"]
            paid_count += summary["paid_count"]
            overdue_count += summary["overdue_count"]

        return {
            "organization_id": organization_id,
            "period_start": date_from,
            "period_end": date_to,
            "clinics": rows,
            "total_invoiced": total_invoiced,
            "total_paid": total_paid,
            "total_pending": total_pending,
            "invoice_count": invoice_count,
            "paid_count": paid_count,
            "overdue_count": overdue_count,
        }
