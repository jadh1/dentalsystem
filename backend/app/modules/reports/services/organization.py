"""Organization-level report service (Phase 4 Batch 10)."""

from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic

from .billing import BillingReportService


class OrganizationReportService:
    """Cross-clinic aggregation, scoped to every clinic in the organization.

    ADR 0048 (Phase 4 Batch 10, Model B): the acceptance criterion ("must
    not expose a location the requesting user has no membership in") is
    now satisfied by the org-level permission check in
    ``require_org_permission`` (the router dependency, checked *before*
    this service runs at all) — not by additionally filtering to the
    caller's own ``ClinicMembership`` rows, which was only ever a proxy
    for that check and which would wrongly exclude clinics from an
    org-only member (zero ``ClinicMembership`` rows anywhere), the actual
    case this ADR exists to unlock.
    """

    @staticmethod
    async def _organization_clinics(db: AsyncSession, organization_id: UUID) -> list[Clinic]:
        result = await db.execute(
            select(Clinic).where(Clinic.organization_id == organization_id).order_by(Clinic.name)
        )
        return list(result.scalars().all())

    @staticmethod
    async def billing_summary(
        db: AsyncSession,
        organization_id: UUID,
        date_from: date,
        date_to: date,
    ) -> dict[str, Any]:
        """Per-clinic billing summaries + organization totals.

        Invoice axis only, same off-books boundary as the single-clinic
        ``BillingReportService.get_summary`` this reuses per clinic — no
        logic is duplicated, only aggregated.

        GitHub #161: each clinic's own ``total_invoiced``/``total_paid``/
        ``total_pending`` are already just its primary-currency bucket
        (``get_summary``'s own fix) — summing those blindly across
        clinics repeats the same mistake one level up the moment two
        clinics in the organization issue in different currencies.
        ``by_currency`` merges every clinic's own per-currency buckets
        instead; the headline totals mirror its primary bucket, exactly
        like the single-clinic report.
        """
        clinics = await OrganizationReportService._organization_clinics(db, organization_id)

        rows: list[dict[str, Any]] = []
        invoice_count = 0
        paid_count = 0
        overdue_count = 0
        org_by_currency: dict[str, dict[str, Any]] = {}

        for clinic in clinics:
            summary = await BillingReportService.get_summary(db, clinic.id, date_from, date_to)
            clinic_buckets = summary["by_currency"]
            primary_currency = clinic_buckets[0]["currency"] if clinic_buckets else None
            rows.append(
                {
                    "clinic_id": clinic.id,
                    "clinic_name": clinic.name,
                    "currency": primary_currency,
                    "total_invoiced": summary["total_invoiced"],
                    "total_paid": summary["total_paid"],
                    "total_pending": summary["total_pending"],
                    "invoice_count": summary["invoice_count"],
                    "paid_count": summary["paid_count"],
                    "overdue_count": summary["overdue_count"],
                }
            )
            invoice_count += summary["invoice_count"]
            paid_count += summary["paid_count"]
            overdue_count += summary["overdue_count"]

            for bucket in clinic_buckets:
                agg = org_by_currency.setdefault(
                    bucket["currency"],
                    {
                        "currency": bucket["currency"],
                        "invoice_count": 0,
                        "total_invoiced": Decimal("0"),
                        "total_paid": Decimal("0"),
                        "total_pending": Decimal("0"),
                    },
                )
                agg["invoice_count"] += bucket["invoice_count"]
                agg["total_invoiced"] += bucket["total_invoiced"]
                agg["total_paid"] += bucket["total_paid"]
                agg["total_pending"] += bucket["total_pending"]

        by_currency = [org_by_currency[c] for c in sorted(org_by_currency)]
        primary = by_currency[0] if by_currency else None

        return {
            "organization_id": organization_id,
            "period_start": date_from,
            "period_end": date_to,
            "clinics": rows,
            "total_invoiced": primary["total_invoiced"] if primary else Decimal("0"),
            "total_paid": primary["total_paid"] if primary else Decimal("0"),
            "total_pending": primary["total_pending"] if primary else Decimal("0"),
            "invoice_count": invoice_count,
            "paid_count": paid_count,
            "overdue_count": overdue_count,
            "by_currency": by_currency,
        }
