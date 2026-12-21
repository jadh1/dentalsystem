"""Report schemas for all report types."""

from datetime import date
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field

# ============================================================================
# Common
# ============================================================================


class DateRangeParams(BaseModel):
    """Common date range parameters for reports."""

    date_from: date
    date_to: date


# ============================================================================
# Billing Reports
# ============================================================================


class VatSummaryItem(BaseModel):
    """VAT breakdown item."""

    vat_type_id: UUID | None
    vat_rate: Decimal
    vat_name: str
    base_amount: Decimal
    tax_amount: Decimal
    total_amount: Decimal


class BillingCurrencyBucket(BaseModel):
    """GitHub #161: one currency's own slice of a billing summary.

    ``Invoice.currency`` is the document's immutable issuing currency
    (CUR-08) — a clinic that has ever issued in more than one currency
    needs its own bucket per currency; blending them into one number
    is never valid without a documented historical FX basis, which
    these reports don't have.
    """

    currency: str
    invoice_count: int
    total_invoiced: Decimal
    total_paid: Decimal
    total_pending: Decimal


class BillingSummary(BaseModel):
    """Billing summary for a period.

    ``total_invoiced``/``total_paid``/``total_pending`` mirror
    ``by_currency``'s first (and, for the overwhelming common case of a
    single-currency clinic, only) bucket — never a blended sum across
    more than one currency (GitHub #161). Read ``by_currency`` directly
    once more than one bucket is present.
    """

    period_start: date
    period_end: date

    total_invoiced: Decimal
    total_paid: Decimal
    total_pending: Decimal

    invoice_count: int
    paid_count: int
    overdue_count: int

    vat_breakdown: list[VatSummaryItem]
    by_currency: list[BillingCurrencyBucket] = Field(default_factory=list)


class PaymentMethodSummary(BaseModel):
    """Payment breakdown by method."""

    payment_method: str
    total_amount: Decimal
    payment_count: int


class ProfessionalBillingSummary(BaseModel):
    """Billing breakdown by professional."""

    professional_id: UUID
    professional_name: str
    total_invoiced: Decimal
    invoice_count: int


class OverdueInvoice(BaseModel):
    """Overdue invoice item."""

    id: UUID
    invoice_number: str
    patient_name: str
    issue_date: date
    due_date: date
    days_overdue: int
    balance_due: Decimal


class AgingBucket(BaseModel):
    """One outstanding-age bucket (invoice axis only)."""

    label: str
    total: Decimal
    count: int
    patient_count: int


class AgingReport(BaseModel):
    """Aging buckets snapshot, same shape the dashboard card renders."""

    currency: str
    buckets: list[AgingBucket]


class TrendPoint(BaseModel):
    """Issued invoice totals for one YYYY-MM point."""

    month: str
    total: Decimal
    count: int


class IssuedTrend(BaseModel):
    """Issued trend over a window (invoice axis only)."""

    currency: str
    points: list[TrendPoint]


class NumberingGap(BaseModel):
    """Invoice numbering gap."""

    series_prefix: str
    year: int
    missing_numbers: list[int]


class PatientBillingSummary(BaseModel):
    """Patient billing summary (budgets + invoices)."""

    patient_id: UUID

    # Budget metrics
    total_budgeted: Decimal
    work_in_progress: Decimal
    work_completed: Decimal

    # Invoice metrics
    total_invoiced: Decimal
    total_paid: Decimal
    balance_pending: Decimal


# ============================================================================
# Budget Reports
# ============================================================================


class BudgetSummary(BaseModel):
    """Budget summary for a period."""

    period_start: date
    period_end: date

    total_created: int
    total_amount: Decimal

    accepted_count: int
    accepted_amount: Decimal

    rejected_count: int
    # GitHub #163: pending_count = draft_count + sent_count — a "sent"
    # estimate (awaiting the patient's decision) used to disappear from
    # every bucket here. draft_count/sent_count are the same total split
    # out individually.
    pending_count: int
    draft_count: int = 0
    sent_count: int = 0
    completed_count: int
    completed_amount: Decimal

    # GitHub #163: accepted / (accepted + rejected) — the *decided*
    # acceptance rate, same denominator ``BudgetByProfessional`` uses for
    # its own ``acceptance_rate`` field of the same name.
    acceptance_rate: float = Field(description="Percentage 0-100, decided only")
    # accepted / total_created — kept as its own, separately-named
    # metric instead of being confused with acceptance_rate above.
    conversion_rate: float = Field(default=0.0, description="Percentage 0-100, accepted/created")
    average_value: Decimal


class BudgetByProfessional(BaseModel):
    """Budget breakdown by professional.

    GitHub #163: ``professional_id``/``professional_name`` are the
    actual treating professional (``Budget.assigned_professional_id``)
    when one is linked, falling back to the creator only when none was
    ever assigned.
    """

    professional_id: UUID | None
    professional_name: str
    budget_count: int
    total_amount: Decimal
    accepted_count: int
    # Decided-only rate — same denominator as ``BudgetSummary.acceptance_rate``.
    acceptance_rate: float
    # accepted / budget_count — this breakdown's own created-to-accepted
    # conversion, kept distinct from acceptance_rate above.
    conversion_rate: float = 0.0


class BudgetByTreatment(BaseModel):
    """Most common treatments in budgets."""

    catalog_item_id: UUID | None
    treatment_name: str
    occurrence_count: int
    total_quantity: int
    total_amount: Decimal


class BudgetByStatus(BaseModel):
    """Budget breakdown by status."""

    status: str
    count: int
    total_amount: Decimal


# ============================================================================
# Scheduling Reports
# ============================================================================


class SchedulingSummary(BaseModel):
    """Scheduling summary for a period."""

    period_start: date
    period_end: date
    total_appointments: int
    completed: int
    cancelled: int
    no_show: int
    scheduled: int
    confirmed: int
    checked_in: int
    in_treatment: int
    completion_rate: float = Field(description="Percentage 0-100")
    cancellation_rate: float = Field(description="Percentage 0-100")
    no_show_rate: float = Field(description="Percentage 0-100")


# ---- Appointment lifecycle analytics (issue #49) -------------------------


class AnalyticsBucket(BaseModel):
    """A single bar in a distribution chart."""

    label: str
    count: int


class WaitingTimeStats(BaseModel):
    """Time between ``checked_in`` and ``in_treatment``."""

    period_start: date
    period_end: date
    sample_size: int
    avg_minutes: float | None
    median_minutes: float | None
    p90_minutes: float | None
    distribution: list[AnalyticsBucket]


class PunctualityStats(BaseModel):
    """Delta between scheduled ``start_time`` and ``checked_in`` timestamp.

    Negative = early, positive = late. ``on_time_pct`` is the share of
    check-ins with ``|delta| <= 5`` minutes.
    """

    period_start: date
    period_end: date
    sample_size: int
    avg_delta_minutes: float | None
    median_delta_minutes: float | None
    on_time_pct: float | None
    distribution: list[AnalyticsBucket]


class DurationVarianceStats(BaseModel):
    """Planned vs actual treatment duration."""

    period_start: date
    period_end: date
    sample_size: int
    avg_overrun_pct: float | None
    avg_delta_minutes: float | None
    overrun_count: int
    under_count: int


class AppointmentFunnel(BaseModel):
    """Counts per current status + completion/no-show/cancellation rates."""

    period_start: date
    period_end: date
    total: int
    counts_by_status: dict[str, int]
    completion_rate: float | None
    no_show_rate: float | None
    cancellation_rate: float | None


class FirstVisitsSummary(BaseModel):
    """New patients per period."""

    period_start: date
    period_end: date
    new_patients: int
    total_appointments: int
    first_visit_rate: float = Field(description="Percentage 0-100")


class HoursByProfessional(BaseModel):
    """Hours worked by professional."""

    professional_id: UUID | None
    professional_name: str
    appointment_count: int
    completed_count: int
    cancelled_count: int
    no_show_count: int
    total_minutes: int
    total_hours: float


class CabinetUtilization(BaseModel):
    """Cabinet/chair utilization."""

    cabinet: str
    appointment_count: int
    completed_count: int
    total_minutes: int
    total_hours: float


class DayOfWeekStats(BaseModel):
    """Appointment distribution by day of week."""

    day_of_week: int = Field(description="0=Sunday, 1=Monday, ..., 6=Saturday")
    day_name: str
    appointment_count: int
    completed_count: int
    cancelled_count: int
    no_show_count: int


# ============================================================================
# Patient-stats + operational families (v0.2.0)
# ============================================================================


class AgeBand(BaseModel):
    band: str
    count: int


class GenderSplit(BaseModel):
    gender: str
    count: int


class AreaSplit(BaseModel):
    area: str
    count: int


class Demographics(BaseModel):
    """As-of-now patient snapshot. Unknown buckets are explicit."""

    total_patients: int
    age_bands: list[AgeBand]
    genders: list[GenderSplit]
    areas: list[AreaSplit]


class VisitFrequency(BaseModel):
    """New-vs-returning + visits per patient in a window."""

    new_patients: int
    returning_patients: int
    total_visits: int
    visits_per_patient: float


class ProductivityProfessional(BaseModel):
    professional_id: UUID
    professional_name: str
    completed: int


class ProductivityCabinet(BaseModel):
    cabinet: str
    completed: int


class PlanPipelineItem(BaseModel):
    status: str
    count: int


class Productivity(BaseModel):
    """Completed-appointment productivity + plan pipeline snapshot."""

    completed_total: int
    by_professional: list[ProductivityProfessional]
    by_cabinet: list[ProductivityCabinet]
    plan_pipeline: list[PlanPipelineItem]


# ============================================================================
# Organization reports (Phase 4 Batch 10)
# ============================================================================


class OrganizationClinicBillingSummary(BaseModel):
    """One clinic's billing summary within an organization-level report."""

    clinic_id: UUID
    clinic_name: str
    # GitHub #161: the currency ``total_invoiced``/``total_paid``/
    # ``total_pending`` below are actually denominated in — this
    # clinic's own primary (first, alphabetically) currency bucket.
    currency: str | None = None

    total_invoiced: Decimal
    total_paid: Decimal
    total_pending: Decimal

    invoice_count: int
    paid_count: int
    overdue_count: int


class OrganizationBillingSummary(BaseModel):
    """Cross-clinic billing summary for every clinic in the caller's
    organization the caller holds a membership in."""

    organization_id: UUID
    period_start: date
    period_end: date

    clinics: list[OrganizationClinicBillingSummary]

    total_invoiced: Decimal
    total_paid: Decimal
    total_pending: Decimal

    invoice_count: int
    paid_count: int
    overdue_count: int
    # GitHub #161: cross-clinic currency breakdown — never sum
    # ``total_invoiced``/``total_paid``/``total_pending`` across clinics
    # that issue in different currencies; read this instead the moment
    # more than one bucket is present.
    by_currency: list[BillingCurrencyBucket] = Field(default_factory=list)
