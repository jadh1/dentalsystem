#!/usr/bin/env python3
"""Seed script to populate Dentisflow with demo data.

Creates the full clinical narrative for a demo clinic:
    patients → treatment plans → (budgets + appointments) → invoices

- 1 clinic with full configuration
- 5 users (admin, dentist, hygienist, assistant, receptionist)
- 15 patients of varied ages
- Odontogram data (tooth records + treatments per patient)
- Treatment catalog (categories + items)
- 15 treatment plans (one per patient)
- ~10 budgets derived from plan items (some draft, accepted+signed, rejected, completed)
- ~35 appointments anchored to plan items (no random appointments)
- 2 invoice series + ~8 invoices derived from budgets, with payments

Usage:
    docker-compose exec -T backend python scripts/seed_demo.py              # English
    docker-compose exec -T backend python scripts/seed_demo.py --lang es    # Spanish
    docker-compose exec -T backend python scripts/seed_demo.py --lang ta    # Tamil, India GST demo
    docker-compose exec -T backend python scripts/seed_demo.py --lang hi    # Hindi, India GST demo (New Delhi)
    docker-compose exec -T backend python scripts/seed_demo.py --lang te    # Telugu, India GST demo
    docker-compose exec -T backend python scripts/seed_demo.py --lang en --country in
        # English UI, India GST demo (Chennai clinic, GSTIN, CGST/SGST/IGST invoices)

All users have password: demo1234
"""

import argparse
import asyncio
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from fastapi import FastAPI
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.auth.models import (
    Clinic,
    ClinicMembership,
    Organization,
    OrganizationMembership,
    Role,
    User,
)
from app.core.auth.rbac import resolve_role_id
from app.core.auth.service import hash_password
from app.core.plugins.loader import mount_modules, register_discovered
from app.core.plugins.service import ModuleService
from app.database import async_session_maker
from app.modules.agenda.models import Appointment
from app.modules.billing.models import Invoice, InvoiceItem, InvoicePayment, InvoiceSeries
from app.modules.budget.models import Budget, BudgetItem, BudgetSignature
from app.modules.catalog.models import TreatmentCatalogItem
from app.modules.catalog.seed import seed_catalog
from app.modules.clinical_notes.seed import seed_clinical_notes_demo
from app.modules.media.models import Document  # noqa: F401 - needed for relationship resolution
from app.modules.odontogram.models import ToothRecord, Treatment, TreatmentTooth
from app.modules.patient_timeline.models import (
    PatientTimeline,  # noqa: F401 - relationship resolution
)
from app.modules.patients.models import Patient
from app.modules.patients_clinical.models import (
    Allergy,
    EmergencyContact,
    LegalGuardian,
    MedicalContext,
    Medication,
    SurgicalHistory,
    SystemicDisease,
)
from app.modules.payments.models import PatientEarnedEntry, Payment, PaymentAllocation
from app.modules.treatment_plan.models import (
    AppointmentTreatment,
    PlannedTreatmentItem,
    PlannedTreatmentItemSession,
    TreatmentPlan,
)
from app.seeds.demo_data import (
    CLINIC_ID,
    USER_ADMIN_ID,
    USER_ASSISTANT_ID,
    USER_DENTIST_ID,
    USER_HYGIENIST_ID,
    USER_RECEPTIONIST_ID,
    generate_appointments_data,
    generate_budgets_data,
    generate_invoice_series_data,
    generate_invoices_data,
    generate_odontogram_data,
    generate_treatment_plans_data,
    get_clinic_data,
    get_india_gst_fixture,
    get_patients_data,
    get_users_data,
    set_country,
    set_language,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def check_existing_data(db: AsyncSession) -> bool:
    """Check if demo data already exists."""
    result = await db.execute(select(Clinic).where(Clinic.id == CLINIC_ID))
    return result.scalar_one_or_none() is not None


async def _module_is_installed(db: AsyncSession, name: str) -> bool:
    """True when ``core_module`` has the module in the ``installed`` state.

    Optional-module seeds gate themselves on this so uninstalling a
    module also silently skips its demo data on re-seed.
    """
    from app.core.plugins.service import ModuleService

    return name in await ModuleService.installed_names(db)


async def _load_catalog_map(db: AsyncSession) -> dict[str, dict]:
    """Load catalog items into a single map consumed by all journey generators.

    Each value carries everything the generators need — default_price, VAT info
    and the odontogram_treatment_type — so the map is built once per seed run.
    """
    result = await db.execute(
        select(TreatmentCatalogItem)
        .options(
            selectinload(TreatmentCatalogItem.vat_type_rel),
            selectinload(TreatmentCatalogItem.odontogram_mapping),
            selectinload(TreatmentCatalogItem.sessions),
        )
        .where(TreatmentCatalogItem.clinic_id == CLINIC_ID)
    )
    mapping: dict[str, dict] = {}
    for item in result.scalars():
        vat_rate = item.vat_type_rel.rate if item.vat_type_rel else 0.0
        odontogram_type = (
            item.odontogram_mapping.odontogram_treatment_type if item.odontogram_mapping else None
        )
        sessions = sorted(
            (
                {
                    "sequence": s.sequence,
                    "labels": dict(s.labels or {}),
                    "default_price": s.default_price,
                }
                for s in (item.sessions or [])
            ),
            key=lambda s: s["sequence"],
        )
        mapping[item.internal_code] = {
            "id": item.id,
            "treatment_scope": item.treatment_scope,
            "default_price": item.default_price,
            "vat_type_id": item.vat_type_id,
            "vat_rate": rate_or_zero(vat_rate),
            "odontogram_treatment_type": odontogram_type,
            "sessions": sessions,
        }
    return mapping


def rate_or_zero(rate) -> float:
    return float(rate) if rate is not None else 0.0


def _as_datetime(value: date | datetime) -> datetime:
    """Coerce a ``date`` (budget ``valid_from`` / invoice ``issue_date`` /
    payment ``payment_date``) or an already-aware ``datetime`` into an aware
    UTC ``datetime`` — ``activity_journal``'s seed wants a timestamp, these
    generator dicts don't all carry one natively."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    return datetime(value.year, value.month, value.day, 9, 0, tzinfo=UTC)


def _print_status_counts(header: str, rows: list[dict], status_key: str = "status") -> None:
    counts = Counter(r[status_key] for r in rows)
    print(header)
    for status, count in sorted(counts.items()):
        print(f"    - {status}: {count}")


# ---------------------------------------------------------------------------
# Entity creators (mirror the clinical workflow order)
# ---------------------------------------------------------------------------


async def seed_clinic(db: AsyncSession) -> Clinic:
    """Create the demo clinic + its cabinets."""
    from uuid import uuid4

    from app.modules.agenda.models import Cabinet

    clinic_data = get_clinic_data()
    # The organization's base_currency and the clinic's own currency
    # override must agree at creation (effective_currency() reads the
    # clinic's override first, but the payments workflow validates that
    # value against the organization's base/secondary currency pair —
    # a mismatch here 422s the very first payment on a freshly reset
    # demo). Organization() otherwise falls back to its column default
    # ("USD"), which only coincidentally matched the "en" locale variant
    # of clinic_data["currency"] — "es"/"fr" (EUR) and "ta"/"te"/"hi"
    # (INR) never did.
    organization = Organization(name=clinic_data["name"], base_currency=clinic_data["currency"])
    db.add(organization)
    await db.flush()

    clinic = Clinic(
        id=clinic_data["id"],
        organization_id=organization.id,
        name=clinic_data["name"],
        tax_id=clinic_data["tax_id"],
        address=clinic_data["address"],
        phone=clinic_data["phone"],
        email=clinic_data["email"],
        timezone=clinic_data["timezone"],
        currency=clinic_data["currency"],
        settings=clinic_data["settings"],
    )
    db.add(clinic)
    await db.flush()

    for order, cab in enumerate(clinic_data.get("cabinets") or []):
        db.add(
            Cabinet(
                id=uuid4(),
                clinic_id=clinic.id,
                name=cab["name"],
                color=cab["color"],
                display_order=order,
                is_active=True,
            )
        )
    await db.flush()

    print(f"  Created clinic: {clinic.name}")
    return clinic


async def seed_email_settings(db: AsyncSession, clinic_id) -> str | None:
    """Give the demo clinic a `ClinicSmtpSettings` row matching this
    deployment's own global email provider.

    Without this, `GET /api/v1/integrations/health`'s `email` row reports
    `not_configured` for the demo clinic regardless of a perfectly working
    global `EMAIL_PROVIDER` — `email_integration_health` only looks at the
    clinic-level override, and `EmailService._resolve_provider` falling
    through to the global default (no override row) is actually the normal,
    correct state, not a gap. This mirrors the global default explicitly so
    the demo clinic's own integration-health view — and the Stage 2
    preview/test-send manual-acceptance checklist, which depends on a real
    Mailpit delivery — isn't blocked by that display gap.

    ``resend`` has no per-clinic override shape in `ClinicSmtpSettings`
    (only smtp/console/disabled) — seeding an unrecognized value would read
    as `INVALID_CONFIG`, strictly worse than leaving no row at all, so this
    is a deliberate no-op for a resend-default deployment.
    """
    from app.config import settings as app_settings
    from app.modules.notifications.models import ClinicSmtpSettings

    provider = app_settings.EMAIL_PROVIDER
    if provider not in ("smtp", "console"):
        return None

    existing = await db.scalar(
        select(ClinicSmtpSettings).where(ClinicSmtpSettings.clinic_id == clinic_id)
    )
    if existing:
        return None

    row = ClinicSmtpSettings(
        clinic_id=clinic_id,
        provider=provider,
        is_active=True,
        is_verified=True,
        from_email=app_settings.EMAIL_FROM_ADDRESS,
        from_name=app_settings.EMAIL_FROM_NAME,
    )
    if provider == "smtp":
        from app.core.email.encryption import encrypt_password

        row.host = app_settings.EMAIL_SMTP_HOST
        row.port = app_settings.EMAIL_SMTP_PORT
        row.use_tls = app_settings.EMAIL_SMTP_TLS
        row.username = app_settings.EMAIL_SMTP_USER.get_secret_value() or None
        smtp_password = app_settings.EMAIL_SMTP_PASSWORD.get_secret_value()
        row.password_encrypted = encrypt_password(smtp_password) if smtp_password else None
    db.add(row)
    await db.flush()
    print(f"  Email settings: provider={provider} (mirrors this deployment's global default)")
    return provider


async def seed_users(db: AsyncSession, password_hash: str) -> list[User]:
    """Create demo users with their clinic memberships.

    The demo admin also gets an ``OrganizationMembership`` (``org_admin``,
    ADR 0048) alongside their ``ClinicMembership`` — without this, every
    organization-scoped endpoint (``require_org_permission``, e.g.
    `/organizations/financial-settings`, `/organizations/exchange-rates`,
    the domains/email-settings pages) 403s for the demo admin even though
    they are the clinic's own admin, because `get_organization_context` is
    deliberately resolved from `OrganizationMembership` only — never from
    `ClinicMembership`, even an admin-wildcard one (ADR 0048 §4's explicit
    non-goal). Confirmed live: a fresh demo seed had zero
    `organization_memberships` rows for `admin@demo.clinic`, so
    `OrganizationFinancialPage.vue` (and its domains/email-settings
    siblings) rendered empty — not a bug in those pages, a seed gap found
    while completing their live browser acceptance."""
    from app.core.auth.seed_rbac import seed_rbac

    await seed_rbac(db)
    clinic = await db.get(Clinic, CLINIC_ID)
    org_admin_role_id: UUID | None = None
    if clinic is not None and clinic.organization_id is not None:
        org_admin_role_id = await db.scalar(
            select(Role.id).where(
                Role.name == "org_admin",
                Role.scope == "organization",
                Role.organization_id.is_(None),
            )
        )
    users: list[User] = []
    for user_data in get_users_data():
        user = User(
            id=user_data["id"],
            email=user_data["email"],
            password_hash=password_hash,
            first_name=user_data["first_name"],
            last_name=user_data["last_name"],
            professional_id=user_data.get("professional_id"),
            is_active=True,
            token_version=0,
        )
        db.add(user)
        users.append(user)

        db.add(
            ClinicMembership(
                id=user_data["membership_id"],
                user_id=user_data["id"],
                clinic_id=CLINIC_ID,
                role=user_data["role"],
                role_id=await resolve_role_id(db, CLINIC_ID, user_data["role"]),
            )
        )

        if user_data["role"] == "admin" and org_admin_role_id is not None and clinic is not None:
            db.add(
                OrganizationMembership(
                    user_id=user_data["id"],
                    organization_id=clinic.organization_id,
                    role_id=org_admin_role_id,
                )
            )

        print(f"  Created user: {user.email} ({user_data['role']})")

    await db.flush()
    return users


async def seed_patients(db: AsyncSession) -> list[Patient]:
    """Create demo patients + their normalized clinical rows."""
    patients: list[Patient] = []
    for patient_data in get_patients_data():
        patient = Patient(
            id=patient_data["id"],
            clinic_id=CLINIC_ID,
            first_name=patient_data["first_name"],
            last_name=patient_data["last_name"],
            phone=patient_data["phone"],
            email=patient_data["email"],
            date_of_birth=patient_data["date_of_birth"],
            notes=patient_data["notes"],
            status="active",
        )
        db.add(patient)
        patients.append(patient)

        _seed_patient_clinical(db, patient_data)

    await db.flush()
    print(f"  Created {len(patients)} patients (+ normalized clinical rows)")
    return patients


_MEDICAL_CONTEXT_KEYS = (
    "is_pregnant",
    "pregnancy_week",
    "is_lactating",
    "is_on_anticoagulants",
    "anticoagulant_medication",
    "inr_value",
    "last_inr_date",
    "is_smoker",
    "smoking_frequency",
    "alcohol_consumption",
    "bruxism",
    "adverse_reactions_to_anesthesia",
    "anesthesia_reaction_details",
)


def _seed_patient_clinical(db: AsyncSession, patient_data: dict) -> None:
    """Fan out the legacy-shaped ``medical_history`` + ``emergency_contact``
    blobs into the normalized patients_clinical tables."""
    patient_id = patient_data["id"]

    ec = patient_data.get("emergency_contact")
    if ec and ec.get("name") and ec.get("phone"):
        db.add(
            EmergencyContact(
                patient_id=patient_id,
                clinic_id=CLINIC_ID,
                name=ec["name"],
                relationship=ec.get("relationship"),
                phone=ec["phone"],
                email=ec.get("email"),
                is_legal_guardian=bool(ec.get("is_legal_guardian", False)),
            )
        )

    lg = patient_data.get("legal_guardian")
    if lg and lg.get("name") and lg.get("relationship") and lg.get("phone"):
        db.add(
            LegalGuardian(
                patient_id=patient_id,
                clinic_id=CLINIC_ID,
                name=lg["name"],
                relationship=lg["relationship"],
                dni=lg.get("dni"),
                phone=lg["phone"],
                email=lg.get("email"),
                address=lg.get("address"),
                notes=lg.get("notes"),
            )
        )

    mh = patient_data.get("medical_history") or {}
    if not mh:
        return

    for allergy in mh.get("allergies") or []:
        db.add(
            Allergy(
                patient_id=patient_id,
                clinic_id=CLINIC_ID,
                name=allergy.get("name") or "Desconocida",
                type=allergy.get("type"),
                severity=allergy.get("severity") or "medium",
                reaction=allergy.get("reaction"),
                notes=allergy.get("notes"),
            )
        )

    for med in mh.get("medications") or []:
        db.add(
            Medication(
                patient_id=patient_id,
                clinic_id=CLINIC_ID,
                name=med.get("name") or "Desconocido",
                dosage=med.get("dosage"),
                frequency=med.get("frequency"),
                start_date=med.get("start_date"),
                notes=med.get("notes"),
            )
        )

    for disease in mh.get("systemic_diseases") or []:
        db.add(
            SystemicDisease(
                patient_id=patient_id,
                clinic_id=CLINIC_ID,
                name=disease.get("name") or "Desconocida",
                type=disease.get("type"),
                diagnosis_date=disease.get("diagnosis_date"),
                is_controlled=bool(disease.get("is_controlled", True)),
                is_critical=bool(disease.get("is_critical", False)),
                medications=disease.get("medications"),
                notes=disease.get("notes"),
            )
        )

    for surgery in mh.get("surgical_history") or []:
        db.add(
            SurgicalHistory(
                patient_id=patient_id,
                clinic_id=CLINIC_ID,
                procedure=surgery.get("procedure") or "Sin especificar",
                surgery_date=surgery.get("surgery_date"),
                complications=surgery.get("complications"),
                notes=surgery.get("notes"),
            )
        )

    context_data = {k: mh[k] for k in _MEDICAL_CONTEXT_KEYS if k in mh}
    if context_data:
        db.add(
            MedicalContext(
                patient_id=patient_id,
                clinic_id=CLINIC_ID,
                **context_data,
            )
        )


async def seed_odontogram(db: AsyncSession) -> dict:
    """Create demo odontogram data (tooth records + treatments + treatment_teeth)."""
    data = generate_odontogram_data()

    for record_data in data["tooth_records"]:
        db.add(ToothRecord(**record_data))
    await db.flush()

    for t_data in data["treatments"]:
        db.add(Treatment(**t_data))
    await db.flush()

    for tt in data["treatment_teeth"]:
        db.add(TreatmentTooth(**tt))
    await db.flush()

    patient_ids = {r["patient_id"] for r in data["tooth_records"]}
    performed = sum(1 for t in data["treatments"] if t["status"] == "performed")
    planned = sum(1 for t in data["treatments"] if t["status"] == "planned")

    print(f"  Created {len(data['tooth_records'])} tooth records for {len(patient_ids)} patients")
    print(f"  Created {len(data['treatments'])} treatments:")
    print(f"    - performed: {performed}")
    print(f"    - planned: {planned}")
    return {
        "tooth_records": len(data["tooth_records"]),
        "treatments": len(data["treatments"]),
        "patients": len(patient_ids),
    }


async def seed_treatment_plans(db: AsyncSession, catalog_map: dict) -> dict:
    """Create treatment plans + backing Treatments + planned items.

    Plans are inserted with budget_id=None; the link is wired by seed_budgets
    once the budgets exist.

    Also seeds the per-item ``PlannedTreatmentItemSession`` snapshot rows
    (always at least one per item) and the matching ``PatientEarnedEntry``
    rows for completed sessions so the patient "Pagos" tab shows the
    "Pendiente de cobrar" panel out of the box.
    """
    data = generate_treatment_plans_data(catalog_map)

    for plan_dict in data["plans"]:
        db.add(TreatmentPlan(**plan_dict))
    await db.flush()

    # Treatments backing each planned item must exist before PlannedTreatmentItem
    # can reference them (FK + unique constraint on treatment_id).
    for pt in data["plan_treatments"]:
        db.add(Treatment(**pt))
    await db.flush()

    for item_dict in data["items"]:
        db.add(PlannedTreatmentItem(**item_dict))
    await db.flush()

    for session_dict in data["item_sessions"]:
        db.add(PlannedTreatmentItemSession(**session_dict))
    await db.flush()

    for earned_dict in data["earned_entries"]:
        db.add(PatientEarnedEntry(**earned_dict))
    await db.flush()

    _print_status_counts(f"  Created {len(data['plans'])} treatment plans:", data["plans"])
    print(f"  Created {len(data['items'])} planned items")
    print(f"  Created {len(data['item_sessions'])} planned-item sessions")
    print(f"  Created {len(data['earned_entries'])} earned-entry rows")
    return data


async def seed_budgets(db: AsyncSession, catalog_map: dict, plans_result: dict) -> dict:
    """Create budgets + items + signatures derived from plans, then wire plan→budget FK."""
    data = generate_budgets_data(catalog_map, plans_result)

    for budget_dict in data["budgets"]:
        db.add(Budget(**budget_dict))
    await db.flush()

    for item_dict in data["items"]:
        db.add(BudgetItem(**item_dict))
    await db.flush()

    for sig_dict in data["signatures"]:
        db.add(BudgetSignature(**sig_dict))
    await db.flush()

    # Wire TreatmentPlan.budget_id now that budgets exist.
    for plan_id, budget_id in data["plan_to_budget"].items():
        await db.execute(
            update(TreatmentPlan).where(TreatmentPlan.id == plan_id).values(budget_id=budget_id)
        )
    await db.flush()

    _print_status_counts(f"  Created {len(data['budgets'])} budgets:", data["budgets"])
    print(f"  Created {len(data['items'])} budget items")
    print(f"  Created {len(data['signatures'])} signatures")
    print(f"  Linked {len(data['plan_to_budget'])} plan(s) to budget(s)")
    return data


async def seed_appointments(db: AsyncSession, plans_result: dict) -> dict:
    """Create appointments anchored to plan items + their AppointmentTreatment rows."""
    from sqlalchemy import select

    from app.modules.agenda.models import AppointmentStatusEvent, Cabinet

    data = generate_appointments_data(plans_result)

    # Resolve cabinet_id from the cabinet name for every appointment.
    result = await db.execute(select(Cabinet))
    cab_by_name = {(c.clinic_id, c.name): c.id for c in result.scalars().all()}

    for appt_dict in data["appointments"]:
        key = (appt_dict["clinic_id"], appt_dict["cabinet"])
        cab_id = cab_by_name.get(key)
        if cab_id is None:
            raise RuntimeError(f"Demo seed: cabinet {key} not found")
        appt_dict["cabinet_id"] = cab_id
        appt_dict.setdefault("current_status_since", appt_dict["start_time"])
        db.add(Appointment(**appt_dict))
    await db.flush()

    # Seed the synthetic initial status event for each appointment so
    # analytics have a complete audit trail from the start. For appointments
    # already past ``scheduled`` we also emit a second event so the timeline
    # captures *that* the transition happened, even though intermediate
    # steps are unknown for seeded rows.
    for appt_dict in data["appointments"]:
        db.add(
            AppointmentStatusEvent(
                clinic_id=appt_dict["clinic_id"],
                appointment_id=appt_dict["id"],
                from_status=None,
                to_status="scheduled",
                changed_at=appt_dict["start_time"],
                changed_by=None,
            )
        )
        if appt_dict.get("status") and appt_dict["status"] != "scheduled":
            db.add(
                AppointmentStatusEvent(
                    clinic_id=appt_dict["clinic_id"],
                    appointment_id=appt_dict["id"],
                    from_status="scheduled",
                    to_status=appt_dict["status"],
                    changed_at=appt_dict["start_time"],
                    changed_by=None,
                )
            )
    await db.flush()

    for at_dict in data["appointment_treatments"]:
        db.add(AppointmentTreatment(**at_dict))
    await db.flush()

    _print_status_counts(
        f"  Created {len(data['appointments'])} appointments:", data["appointments"]
    )
    print(f"  Linked {len(data['appointment_treatments'])} appointment treatments")
    return data


async def seed_invoice_series(db: AsyncSession) -> int:
    """Create demo invoice series."""
    series_data = generate_invoice_series_data()
    for series_dict in series_data:
        db.add(InvoiceSeries(**series_dict))
    await db.flush()
    print(f"  Created {len(series_data)} invoice series")
    return len(series_data)


async def seed_invoices(db: AsyncSession, catalog_map: dict, budgets_result: dict) -> dict:
    """Create invoices derived from budgets and update BudgetItem.invoiced_quantity."""
    data = generate_invoices_data(catalog_map, budgets_result)

    for invoice_dict in data["invoices"]:
        db.add(Invoice(**invoice_dict))
    await db.flush()

    for item_dict in data["items"]:
        db.add(InvoiceItem(**item_dict))
    await db.flush()

    for payment_dict in data["payments"]:
        db.add(Payment(**payment_dict))
    await db.flush()

    for alloc_dict in data["payment_allocations"]:
        db.add(PaymentAllocation(**alloc_dict))
    await db.flush()

    for invpay_dict in data["invoice_payments"]:
        db.add(InvoicePayment(**invpay_dict))
    await db.flush()

    for budget_item_id, qty in data["invoiced_quantity_by_budget_item"].items():
        await db.execute(
            update(BudgetItem).where(BudgetItem.id == budget_item_id).values(invoiced_quantity=qty)
        )
    await db.flush()

    _print_status_counts(f"  Created {len(data['invoices'])} invoices:", data["invoices"])
    print(f"  Created {len(data['items'])} invoice items")
    print(f"  Created {len(data['payments'])} payments")
    print(f"  Created {len(data['payment_allocations'])} payment allocations")
    print(f"  Created {len(data['invoice_payments'])} invoice payments")
    return data


async def seed_india_gst_invoice_breakdown(db: AsyncSession, invoice_ids: list) -> int:
    """Run the real India GST compliance hook against the seeded invoices.

    ``generate_invoices_data`` only pre-fills ``compliance_data['IN']
    ['place_of_supply']`` — the CGST/SGST vs IGST split, SAC snapshot, and
    GST document number are the hook's job. Reusing
    ``IndiaGstHook.on_invoice_issued`` here (the exact method billing calls
    when a real invoice is issued) means the seed never duplicates that tax
    logic. Draft invoices are excluded by the caller — the hook only ever
    runs at actual issue time.
    """
    from app.modules.billing.service import InvoiceService
    from app.modules.india_gst.hook import IndiaGstHook

    hook = IndiaGstHook()
    processed = 0
    for invoice_id in invoice_ids:
        invoice = await InvoiceService.get_invoice(db, CLINIC_ID, invoice_id)
        if invoice is None:
            continue
        await hook.on_invoice_issued(invoice, db)
        processed += 1
    return processed


async def seed_india_gst(db: AsyncSession) -> dict:
    """Create India GST settings, GST 18% VAT type, and SAC defaults.

    Only called for an India demo (``ta``/``te``, or ``--country in``) when
    the ``india_gst`` module is installed. Mirrors what a clinic admin
    would do via the settings UI:

    1. Create ``IndiaGstSettings`` with the home-state GSTIN — Tamil Nadu
       (``clinic_state="33"``), or Telangana (``"36"``) for Telugu,
       or Delhi ``07`` for Hindi.
    2. Get-or-create the ``GST 18%`` VAT type (via the service layer).
    3. Auto-configure SAC 999312 on every catalog item missing one.
    4. Re-assign all catalog items from the exempt (0%) VAT type to
       GST 18% so invoices carry 18% tax and the hook produces a
       CGST/SGST or IGST split.
    """
    from app.modules.catalog.models import TreatmentCatalogItem, VatType
    from app.modules.india_gst.service import (
        IndiaGstCatalogService,
        get_or_create_settings,
    )

    # 1 — IndiaGstSettings
    settings = await get_or_create_settings(db, CLINIC_ID)
    fixture = get_india_gst_fixture()
    settings.trade_name = fixture["trade_name"]
    settings.gstin = fixture["gstin"]
    settings.registration_type = "regular"
    settings.clinic_state = fixture["clinic_state"]
    settings.show_gstin_on_invoice = True
    settings.show_sac_on_invoice = True
    await db.flush()
    print(f"  Created India GST settings (GSTIN: {fixture['gstin']}, {fixture['label']})")

    # 2 — GST 18% VAT type
    await IndiaGstCatalogService.ensure_gst_vat_type(db, CLINIC_ID)
    gst_vat_q = await db.execute(
        select(VatType).where(
            VatType.clinic_id == CLINIC_ID,
            VatType.names.op("->>")("en") == "GST 18%",
        )
    )
    gst_vat = gst_vat_q.scalar_one()
    print(f"  Created GST 18% VAT type ({gst_vat.id})")

    # 3 — SAC defaults
    sac_count = await IndiaGstCatalogService.autoconfigure_missing_sac(db, CLINIC_ID)
    print(f"  Auto-configured SAC 999312 on {sac_count} catalog items")

    # 4 — Re-assign all catalog items to GST 18%
    items_q = await db.execute(
        select(TreatmentCatalogItem).where(
            TreatmentCatalogItem.clinic_id == CLINIC_ID,
            TreatmentCatalogItem.is_active.is_(True),
            TreatmentCatalogItem.deleted_at.is_(None),
            TreatmentCatalogItem.vat_type_id != gst_vat.id,
        )
    )
    reassigned = 0
    for item in items_q.scalars():
        item.vat_type_id = gst_vat.id
        reassigned += 1
    await db.flush()
    print(f"  Re-assigned {reassigned} catalog items to GST 18%")

    return {
        "settings_created": True,
        "vat_type_id": str(gst_vat.id),
        "sac_configured": sac_count,
        "items_reassigned": reassigned,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_args():
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(
        description="Seed Dentisflow with demo data",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python scripts/seed_demo.py                       # Default (English)
  python scripts/seed_demo.py --lang es              # Spanish
  python scripts/seed_demo.py --lang en              # English (explicit)
  python scripts/seed_demo.py --lang fr              # French
  python scripts/seed_demo.py --lang ta              # Tamil, India GST demo
  python scripts/seed_demo.py --lang te              # Telugu, India GST demo (Hyderabad)
  python scripts/seed_demo.py --lang hi              # Hindi, India GST demo (New Delhi)
  python scripts/seed_demo.py --lang en --country in # English, India GST demo
        """,
    )
    parser.add_argument(
        "--lang",
        "-l",
        choices=["en", "es", "fr", "ta", "te", "hi"],
        default="en",
        help="Language for demo data (default: en)",
    )
    parser.add_argument(
        "--country",
        choices=["generic", "in"],
        default="generic",
        help=(
            "Country variant (default: generic). 'in' seeds the India GST "
            "clinic (Chennai, GSTIN, CGST/SGST/IGST invoices) in the chosen "
            "--lang; currently only supported with --lang en (--lang ta / te / hi"
            "already imply it)."
        ),
    )
    return parser.parse_args()


async def main(lang: str = "en", country: str = "generic") -> None:
    """Seed the full demo clinical workflow."""
    # This script runs as its own process, separate from the app's lifespan,
    # so module_registry starts empty here — mount the same modules the
    # running app would (installed only, never every discovered module;
    # mounting an uninstalled one would fire event handlers against tables
    # its migrations never created) so module_registry.list_active() is
    # populated for seed_rbac()'s module-permission catalogue.
    discovered = register_discovered()
    async with async_session_maker() as session:
        installed = await ModuleService.installed_names(session)
    mount_modules(FastAPI(), [m for m in discovered if m.name in installed])

    if country == "in" and lang not in ("en", "ta", "te", "hi"):
        raise SystemExit(
            f"--country in is not supported with --lang {lang} yet — use --lang en, ta, te or hi."
        )

    set_language(lang)
    set_country(country)
    lang_names = {
        "en": "English",
        "es": "Spanish",
        "fr": "French",
        "ta": "Tamil",
        "te": "Telugu",
        "hi": "Hindi",
    }
    lang_name = lang_names.get(lang, lang)
    if country == "in" and lang not in ("ta", "te", "hi"):
        lang_name += " (India GST demo)"

    print("\n" + "=" * 60)
    print(f"Dentisflow Demo Data Seeder ({lang_name})")
    print("=" * 60 + "\n")

    async with async_session_maker() as db:
        if await check_existing_data(db):
            print("Demo data already exists!")
            print("To reset, run: ./scripts/reset-db.sh")
            print("Then run this script again.\n")
            return

        print("Creating demo data...\n")

        password_hash = hash_password("demo1234")

        try:
            print("[1/10] Creating clinic...")
            await seed_clinic(db)
            await seed_email_settings(db, CLINIC_ID)

            print("\n[2/10] Creating users...")
            await seed_users(db, password_hash)

            print("\n[3/10] Creating patients...")
            patients = await seed_patients(db)

            print("\n[4/10] Creating treatment catalog...")
            catalog_result = await seed_catalog(db, CLINIC_ID)
            print(f"  Created {catalog_result['categories']} categories")
            print(f"  Created {catalog_result['items']} catalog items")
            catalog_map = await _load_catalog_map(db)

            # India GST demo data — only when the module is installed and
            # the demo is India-flagged (Tamil/Telugu locale, or English + --country
            # in). Must run after the catalog seed so SAC defaults and VAT
            # reassignment have items to act on, and before invoices so the
            # catalog_map reflects the GST 18% VAT type.
            is_india_demo = lang in ("ta", "te", "hi") or country == "in"
            if is_india_demo and await _module_is_installed(db, "india_gst"):
                print(f"\n[opt] Creating India GST demo data (module installed, {lang_name})...")
                gst_stats = await seed_india_gst(db)
                print(
                    f"  Settings: {'created' if gst_stats['settings_created'] else 'skipped'} | "
                    f"SAC items: {gst_stats['sac_configured']} | "
                    f"Reassigned: {gst_stats['items_reassigned']}"
                )
                # Reload catalog map so invoice lines pick up GST 18%.
                catalog_map = await _load_catalog_map(db)

            print("\n[5/10] Creating odontogram data...")
            await seed_odontogram(db)

            print("\n[6/10] Creating treatment plans...")
            plans_result = await seed_treatment_plans(db, catalog_map)

            print("\n[7/10] Creating clinical notes (admin/diagnosis/plan/treatment)...")
            notes_stats = await seed_clinical_notes_demo(
                db,
                clinic_id=CLINIC_ID,
                dentist_id=USER_DENTIST_ID,
                hygienist_id=USER_HYGIENIST_ID,
            )
            print(
                f"  Administrative: {notes_stats['administrative']} | "
                f"Diagnosis: {notes_stats['diagnosis']} | "
                f"Plan: {notes_stats['treatment_plan']} | "
                f"Treatment: {notes_stats['treatment']}"
            )

            print("\n[8/10] Creating budgets (derived from plans)...")
            budgets_result = await seed_budgets(db, catalog_map, plans_result)

            print("\n[9/10] Creating appointments (anchored to plan items)...")
            appointments_result = await seed_appointments(db, plans_result)

            print("\n[10/10] Creating invoice series + invoices (derived from budgets)...")
            await seed_invoice_series(db)
            invoices_result = await seed_invoices(db, catalog_map, budgets_result)

            if is_india_demo and await _module_is_installed(db, "india_gst"):
                print("\n[opt] Computing India GST CGST/SGST/IGST breakdown on invoices...")
                gst_invoice_count = await seed_india_gst_invoice_breakdown(
                    db, invoices_result["gst_invoices_pending_hook"]
                )
                print(f"  GST breakdown applied to {gst_invoice_count} invoice(s)")

            # Optional modules — only seed when installed. Looked up by
            # name in ``core_module`` so a future ``dentisflow modules
            # uninstall schedules`` cleanly skips this step.
            if await _module_is_installed(db, "schedules"):
                print("\n[opt] Creating schedules demo (module installed)...")
                from app.modules.schedules.seed import seed_schedules_demo

                stats = await seed_schedules_demo(
                    db,
                    clinic_id=CLINIC_ID,
                    dentist_id=USER_DENTIST_ID,
                    hygienist_id=USER_HYGIENIST_ID,
                )
                print(
                    f"  Clinic shifts: {stats['clinic_shifts']} | "
                    f"Professional shifts: {stats['professional_shifts']} | "
                    f"Overrides: {stats['overrides']}"
                )

            if await _module_is_installed(db, "patient_timeline"):
                print("\n[opt] Creating patient timeline demo (module installed)...")
                from app.seeds.patient_timeline_demo import seed_timeline_demo

                stats = await seed_timeline_demo(db, clinic_id=CLINIC_ID)
                print(
                    f"  Visits: {stats['visit']} | "
                    f"Treatments: {stats['treatment']} | "
                    f"Financial: {stats['financial']}"
                )

            if await _module_is_installed(db, "recalls"):
                print("\n[opt] Creating recalls demo (module installed)...")
                from app.modules.recalls.seed import seed_recalls_demo

                stats = await seed_recalls_demo(
                    db,
                    clinic_id=CLINIC_ID,
                    dentist_id=USER_DENTIST_ID,
                    hygienist_id=USER_HYGIENIST_ID,
                    receptionist_id=USER_RECEPTIONIST_ID,
                )
                print(
                    f"  Total: {stats['total']} | "
                    f"Pending: {stats['pending']} | "
                    f"No answer: {stats['contacted_no_answer']} | "
                    f"Scheduled: {stats['contacted_scheduled']} | "
                    f"Done: {stats['done']} | "
                    f"Needs review: {stats['needs_review']} | "
                    f"Attempts logged: {stats['attempts']}"
                )

            # --- Further optional modules (2026-11-20 demo-data coverage pass) ------
            # Same `core_module`-gated pattern as schedules/patient_timeline/recalls
            # above. Call order matters only where one module's seed reads rows
            # another just created: suppliers -> supplier_items -> purchase_orders ->
            # supplier_ratings; catalog+inventory -> treatment_consumables;
            # imaging_viewer -> imaging_ai (same-session DB reads, not real FKs);
            # activity_journal last, since it summarizes everything above it.

            if await _module_is_installed(db, "medication_catalog"):
                print("\n[opt] Creating medication catalog demo (module installed)...")
                from app.modules.medication_catalog.seed import seed_medications

                stats = await seed_medications(db, CLINIC_ID)
                print(f"  Created: {stats['created']} | Skipped: {stats['skipped']}")

            if await _module_is_installed(db, "medical_reference"):
                print("\n[opt] Creating medical reference demo (module installed)...")
                from app.modules.medical_reference.seed import seed_medical_reference_demo

                stats = await seed_medical_reference_demo(db, CLINIC_ID)
                print(
                    f"  Allergies: {stats['allergies']} | Medications: {stats['medications']} | "
                    f"Diseases: {stats['diseases']} | Surgeries: {stats['surgeries']} | "
                    f"Interactions: {stats['interactions_created']} | "
                    f"Contraindications: {stats['contraindications_created']}"
                )

            if await _module_is_installed(db, "contacts"):
                print("\n[opt] Creating contacts demo (module installed)...")
                from app.modules.contacts.seed import seed_contacts_demo

                stats = await seed_contacts_demo(db, CLINIC_ID)
                print(f"  Contacts: {stats['contacts']}")

            if await _module_is_installed(db, "inventory"):
                print("\n[opt] Creating inventory demo (module installed)...")
                from app.modules.inventory.seed import seed_inventory_demo

                stats = await seed_inventory_demo(db, CLINIC_ID, USER_ADMIN_ID)
                print(f"  Items: {stats['items']} | Stock movements: {stats['movements']}")

            if await _module_is_installed(db, "suppliers"):
                print("\n[opt] Creating suppliers demo (module installed)...")
                from app.modules.suppliers.seed import seed_suppliers_demo

                stats = await seed_suppliers_demo(db, CLINIC_ID)
                print(f"  Suppliers: {stats['suppliers']}")

            if await _module_is_installed(db, "supplier_items"):
                print("\n[opt] Creating supplier items demo (module installed)...")
                from app.modules.supplier_items.seed import seed_supplier_items_demo

                stats = await seed_supplier_items_demo(db, CLINIC_ID)
                print(f"  Supplier item links: {stats['links']}")

            if await _module_is_installed(db, "purchase_orders"):
                print("\n[opt] Creating purchase orders demo (module installed)...")
                from app.modules.purchase_orders.seed import seed_purchase_orders_demo

                stats = await seed_purchase_orders_demo(db, CLINIC_ID, USER_ADMIN_ID)
                print(
                    f"  Orders: {stats['orders']} | Lines: {stats['lines']} | "
                    f"Receipts: {stats['receipts']} | Receipt lines: {stats['receipt_lines']} | "
                    f"Stock movements: {stats['stock_movements']}"
                )

            if await _module_is_installed(db, "supplier_ratings"):
                print("\n[opt] Creating supplier ratings demo (module installed)...")
                from app.modules.supplier_ratings.seed import seed_supplier_ratings_demo

                stats = await seed_supplier_ratings_demo(db, CLINIC_ID)
                print(f"  Reviews: {stats['reviews']}")

            if await _module_is_installed(db, "treatment_consumables"):
                print("\n[opt] Creating treatment consumables demo (module installed)...")
                from app.modules.treatment_consumables.seed import (
                    seed_treatment_consumables_demo,
                )

                stats = await seed_treatment_consumables_demo(db, CLINIC_ID)
                print(f"  Links: {stats['links']}")

            if await _module_is_installed(db, "expenses"):
                print("\n[opt] Creating expenses demo (module installed)...")
                from app.modules.expenses.seed import seed_expenses_demo

                stats = await seed_expenses_demo(db, CLINIC_ID, USER_ADMIN_ID)
                print(f"  Expenses: {stats['expenses']}")

            if await _module_is_installed(db, "treasury"):
                print("\n[opt] Creating treasury demo (module installed)...")
                from app.modules.treasury.seed import seed_treasury_demo

                stats = await seed_treasury_demo(db, CLINIC_ID, USER_ADMIN_ID)
                print(f"  Accounts: {stats['accounts']} | Entries: {stats['entries']}")

            if await _module_is_installed(db, "leads"):
                print("\n[opt] Creating leads demo (module installed)...")
                from app.modules.leads.seed import seed_leads_demo

                stats = await seed_leads_demo(db, CLINIC_ID)
                print(
                    f"  New: {stats['new']} | Contacted: {stats['contacted']} | "
                    f"Discarded: {stats['discarded']} | Converted: {stats['converted']} | "
                    f"Total: {stats['total']}"
                )

            if await _module_is_installed(db, "staff_tasks"):
                print("\n[opt] Creating staff tasks demo (module installed)...")
                from app.modules.staff_tasks.seed import seed_staff_tasks_demo

                stats = await seed_staff_tasks_demo(
                    db,
                    CLINIC_ID,
                    USER_ADMIN_ID,
                    USER_DENTIST_ID,
                    USER_HYGIENIST_ID,
                    USER_ASSISTANT_ID,
                    USER_RECEPTIONIST_ID,
                )
                print(
                    f"  Open: {stats['open']} | Claimed: {stats['claimed']} | "
                    f"Done: {stats['done']} | Cancelled: {stats['cancelled']} | "
                    f"Total: {stats['total']}"
                )

            if await _module_is_installed(db, "staff_attendance"):
                print("\n[opt] Creating staff attendance demo (module installed)...")
                from app.modules.staff_attendance.seed import seed_staff_attendance_demo

                stats = await seed_staff_attendance_demo(
                    db,
                    CLINIC_ID,
                    USER_ADMIN_ID,
                    USER_DENTIST_ID,
                    USER_HYGIENIST_ID,
                    USER_ASSISTANT_ID,
                    USER_RECEPTIONIST_ID,
                )
                print(f"  Events: {stats['events']} | Days covered: {stats['days']}")

            if await _module_is_installed(db, "payroll"):
                print("\n[opt] Creating payroll demo (module installed)...")
                from app.modules.payroll.seed import seed_payroll_demo

                stats = await seed_payroll_demo(
                    db,
                    CLINIC_ID,
                    USER_ADMIN_ID,
                    USER_DENTIST_ID,
                    USER_HYGIENIST_ID,
                    USER_ASSISTANT_ID,
                    USER_RECEPTIONIST_ID,
                )
                print(
                    f"  Profiles: {stats['profiles']} | Periods: {stats['periods']} | "
                    f"Entries: {stats['entries']}"
                )

            if await _module_is_installed(db, "telephony"):
                print("\n[opt] Creating telephony demo (module installed)...")
                from app.modules.telephony.seed import seed_telephony_demo

                stats = await seed_telephony_demo(db, CLINIC_ID)
                print(
                    f"  Calls: {stats['calls']} | "
                    f"Linked to patient: {stats['linked_to_patient']} | "
                    f"Missed: {stats['missed']}"
                )

            if await _module_is_installed(db, "orthodontics"):
                print("\n[opt] Creating orthodontics demo (module installed)...")
                from app.modules.orthodontics.seed import seed_orthodontics_demo

                stats = await seed_orthodontics_demo(db, CLINIC_ID, USER_DENTIST_ID)
                print(
                    f"  Cases: {stats['cases']} | Controls: {stats['controls']} | "
                    f"Settings: {stats['settings']}"
                )

            if await _module_is_installed(db, "periodontogram"):
                print("\n[opt] Creating periodontogram demo (module installed)...")
                from app.modules.periodontogram.seed import seed_periodontogram_demo

                stats = await seed_periodontogram_demo(
                    db, CLINIC_ID, USER_DENTIST_ID, USER_HYGIENIST_ID
                )
                print(
                    f"  Snapshots: {stats['snapshots']} | Teeth: {stats['teeth']} | "
                    f"Sites: {stats['sites']}"
                )

            if await _module_is_installed(db, "prescriptions"):
                print("\n[opt] Creating prescriptions demo (module installed)...")
                from app.modules.prescriptions.seed import seed_prescriptions_demo

                stats = await seed_prescriptions_demo(db, CLINIC_ID, USER_DENTIST_ID)
                print(
                    f"  Profiles: {stats['profiles']} | Templates: {stats['templates']} | "
                    f"Prescriptions: {stats['prescriptions']} | Items: {stats['items']}"
                )

            if await _module_is_installed(db, "documents"):
                print("\n[opt] Creating documents demo (module installed)...")
                from app.modules.documents.seed import seed_documents_demo

                stats = await seed_documents_demo(db, CLINIC_ID, USER_DENTIST_ID)
                print(f"  Documents: {stats['documents']}")

            # media auto-installs with the app (other core modules depend on it) —
            # unlike everything else in this section, it is seeded unconditionally,
            # matching the unconditional `from app.modules.media.models import
            # Document` import at the top of this file.
            print("\n[opt] Creating media demo (always installed)...")
            from app.modules.media.seed import seed_media_demo

            stats = await seed_media_demo(db, CLINIC_ID, USER_DENTIST_ID)
            print(f"  Documents: {stats['documents']}")

            if await _module_is_installed(db, "patient_relationships"):
                print("\n[opt] Creating patient relationships demo (module installed)...")
                from app.modules.patient_relationships.seed import (
                    seed_patient_relationships_demo,
                )

                stats = await seed_patient_relationships_demo(db, CLINIC_ID)
                print(f"  Relationships: {stats['relationships']}")

            if await _module_is_installed(db, "patient_segments"):
                print("\n[opt] Creating patient segments demo (module installed)...")
                from app.modules.patient_segments.seed import seed_patient_segments_demo

                stats = await seed_patient_segments_demo(db, CLINIC_ID)
                print(f"  Segments: {stats['segments']} | Links: {stats['links']}")

            if await _module_is_installed(db, "imaging_viewer"):
                print("\n[opt] Creating imaging viewer demo (module installed)...")
                from app.modules.imaging_viewer.seed import seed_imaging_viewer_demo

                stats = await seed_imaging_viewer_demo(db, CLINIC_ID, USER_DENTIST_ID)
                print(
                    f"  Studies: {stats['studies']} | Annotations: {stats['annotations']} | "
                    f"RVG links: {stats['rvg_links']} | "
                    f"RVG imports pending: {stats['rvg_imports_pending']} | "
                    f"approved: {stats['rvg_imports_approved']}"
                )

            if await _module_is_installed(db, "imaging_ai"):
                print("\n[opt] Creating imaging AI demo (module installed)...")
                from app.modules.imaging_ai.seed import seed_imaging_ai_demo

                stats = await seed_imaging_ai_demo(db, CLINIC_ID, USER_DENTIST_ID)
                print(
                    f"  Done+confirmed: {stats['done_confirmed']} | "
                    f"Done+pending review: {stats['done_pending_review']} | "
                    f"Failed: {stats['failed']} | Queued: {stats['queued']} | "
                    f"Proposed: {stats['proposed']}"
                )

            if await _module_is_installed(db, "payment_gateways"):
                print("\n[opt] Creating payment gateways demo (module installed)...")
                from app.modules.payment_gateways.seed import seed_payment_gateways_demo

                stats = await seed_payment_gateways_demo(db, CLINIC_ID, USER_ADMIN_ID)
                print(
                    f"  Requests: {stats['requests']} | Succeeded: {stats['succeeded']} | "
                    f"Pending: {stats['pending']} | Failed: {stats['failed']} | "
                    f"Refund requests: {stats['refund_requests']}"
                )

            if await _module_is_installed(db, "payments"):
                print("\n[opt] Creating payment refunds demo (module installed)...")
                from app.modules.payments.seed import seed_payment_refunds_demo

                stats = await seed_payment_refunds_demo(db, CLINIC_ID, USER_ADMIN_ID)
                print(f"  Refunds: {stats['refunds']}")

            if await _module_is_installed(db, "activity_journal"):
                print("\n[opt] Creating activity journal demo (module installed)...")
                from app.modules.activity_journal.seed import seed_activity_journal_demo

                patient_tuples = [
                    (p.id, datetime.now(UTC) - timedelta(days=200 - i * 20))
                    for i, p in enumerate(patients[:8])
                ]
                appointment_tuples = [
                    (a["id"], a["patient_id"], a["start_time"], a["status"])
                    for a in appointments_result["appointments"][:6]
                ]
                budget_tuples = [
                    (b["id"], b["patient_id"], _as_datetime(b["valid_from"]), b["status"])
                    for b in budgets_result["budgets"][:4]
                ]
                invoice_tuples = [
                    (inv["id"], inv["patient_id"], _as_datetime(inv["issue_date"]))
                    for inv in invoices_result["invoices"]
                    if inv["issue_date"] is not None
                ][:4]
                payment_tuples = [
                    (
                        pay["id"],
                        pay["patient_id"],
                        _as_datetime(pay["payment_date"]),
                        pay["amount"],
                    )
                    for pay in invoices_result["payments"][:4]
                ]
                stats = await seed_activity_journal_demo(
                    db,
                    CLINIC_ID,
                    USER_ADMIN_ID,
                    USER_DENTIST_ID,
                    USER_RECEPTIONIST_ID,
                    patient_tuples,
                    appointment_tuples,
                    budget_tuples,
                    invoice_tuples,
                    payment_tuples,
                )
                print(f"  Total: {stats['total']}")

            await db.commit()
            print("\n" + "=" * 60)
            print("Demo data created successfully!")
            print("=" * 60)

        except Exception as e:
            await db.rollback()
            print(f"\nError creating demo data: {e}")
            raise

    users_data = get_users_data()
    print("\n" + "-" * 60)
    print("DEMO CREDENTIALS (all passwords: demo1234)")
    print("-" * 60)
    print(f"{'Email':<30} {'Role':<15} {'Name'}")
    print("-" * 60)
    for user in users_data:
        print(f"{user['email']:<30} {user['role']:<15} {user['first_name']} {user['last_name']}")
    print("-" * 60)
    print("\nOpen http://localhost:3000 to access the application.\n")


if __name__ == "__main__":
    args = parse_args()
    asyncio.run(main(lang=args.lang, country=args.country))
