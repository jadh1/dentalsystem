#!/usr/bin/env python3
"""E2E precondition: a dedicated multi-clinic user + second clinic.

The browser E2E suite's clinic-switching scenarios need a user with
more than one membership, and nothing in the product can create a
second clinic for an *existing* admin — `POST /auth/setup` is gated
globally (``count(User) == 0``), one-time only. This is the same
documented-one-off-step pattern `periodontogram.spec.ts` already uses
for installing its own optional module; this script is this scenario's
equivalent, run once against the demo DB, not part of the main
`seed_demo.py` (keeping that script's own scope unchanged).

**Deliberately a brand-new, dedicated user (`multiclinic@demo.clinic`),
never `admin@demo.clinic`.** An earlier version of this script granted
`admin@demo.clinic` a second membership directly — that silently broke
several *other*, pre-existing E2E specs (`invite-link`, `periodontogram`,
`session-expiry`, `smoke-patient-detail`) whose own raw-API test helpers
were written when `admin@demo.clinic` was guaranteed single-clinic and
never pass `clinic_id` explicitly; `get_clinic_context`'s K-3 fix
correctly 400s an ambiguous multi-membership account that omits it.
Shared fixture data used by the whole suite must not be mutated for one
spec file's own precondition — a dedicated user isolates the blast
radius to exactly the specs that opt into it.

Idempotent: a second run is a no-op if the user/clinic already exist.

Usage:
    docker compose exec -T backend python scripts/seed_second_demo_clinic.py
"""

import asyncio
from uuid import uuid4

from sqlalchemy import select

from app.core.auth.models import Clinic, ClinicMembership, Organization, User
from app.core.auth.service import hash_password
from app.database import async_session_maker

# Importing these registers `Patient`/`Appointment`/`Cabinet` with
# SQLAlchemy's declarative registry before the first query runs —
# `Clinic`'s own relationships reference them by string name.
from app.modules.agenda.models import Appointment, Cabinet  # noqa: F401
from app.modules.patients.models import Patient  # noqa: F401

MULTICLINIC_EMAIL = "multiclinic@demo.clinic"
MULTICLINIC_PASSWORD = "demo1234"
SECOND_CLINIC_NAME = "Second Demo Clinic"


async def main() -> None:
    async with async_session_maker() as db:
        existing_user = (
            await db.execute(select(User).where(User.email == MULTICLINIC_EMAIL))
        ).scalar_one_or_none()
        if existing_user is not None:
            print(f"already exists: user {existing_user.id}")
            return

        first_clinic = (await db.execute(select(Clinic).limit(1))).scalar_one()

        user = User(
            id=uuid4(),
            email=MULTICLINIC_EMAIL,
            password_hash=hash_password(MULTICLINIC_PASSWORD),
            first_name="Multi",
            last_name="Clinic",
        )
        db.add(user)
        await db.flush()

        db.add(
            ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=first_clinic.id, role="admin")
        )

        # base_currency must agree with the clinic's own currency="EUR"
        # below (same bug class as scripts/seed_demo.py's fix,
        # test_seed_demo.py / test_auth.py's setup_system regression
        # test) — left unset, it falls back to the column's own "USD"
        # server default, and the very first payment with no explicit
        # currency 422s against this clinic.
        org = Organization(id=uuid4(), name=f"{SECOND_CLINIC_NAME} Org", base_currency="EUR")
        db.add(org)
        await db.flush()

        clinic = Clinic(
            id=uuid4(),
            organization_id=org.id,
            name=SECOND_CLINIC_NAME,
            tax_id="B87654321",
            timezone="Europe/Madrid",
            currency="EUR",
        )
        db.add(clinic)
        await db.flush()

        db.add(
            Cabinet(
                id=uuid4(),
                clinic_id=clinic.id,
                name="Gabinete 1",
                color="#3B82F6",
                display_order=0,
                is_active=True,
            )
        )
        db.add(ClinicMembership(id=uuid4(), user_id=user.id, clinic_id=clinic.id, role="admin"))
        await db.commit()
        print(
            f"created user {user.id} ({MULTICLINIC_EMAIL}), clinics {first_clinic.id} + {clinic.id}"
        )


if __name__ == "__main__":
    asyncio.run(main())
