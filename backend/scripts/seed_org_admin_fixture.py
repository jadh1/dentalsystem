#!/usr/bin/env python3
"""E2E precondition: a dedicated organization-admin user (ADR 0048).

The browser E2E suite's organization-scoped concurrent-authorization
scenario (E5-dep extended, department/org split) needs a user holding
an `OrganizationMembership` with the `org_admin` system role, so it can
grant/revoke another disposable user's org-level access mid-session.
Nothing in the seeded demo data creates this today — `/setup` only ever
creates a `ClinicMembership`, never an `OrganizationMembership` (ADR
0048's org layer is additive, opt-in). Same pattern as
`seed_second_demo_clinic.py`:

**Deliberately a brand-new, dedicated user (`org-admin@demo.clinic`),
never `admin@demo.clinic`** — granting the existing demo admin an
org-level role is an unrelated capability change that could affect
other specs' assumptions about that account; a dedicated user isolates
the blast radius to exactly the spec that opts into it.

Idempotent: a second run is a no-op if the user already exists.

Usage:
    docker compose exec -T backend python scripts/seed_org_admin_fixture.py
"""

import asyncio
from uuid import uuid4

from sqlalchemy import select

from app.core.auth.models import Clinic, OrganizationMembership, Role, User
from app.core.auth.service import hash_password
from app.database import async_session_maker

# Importing these registers `Patient`/`Appointment`/`Cabinet` with
# SQLAlchemy's declarative registry before the first query runs —
# `Clinic`'s own relationships reference them by string name (same
# requirement `seed_second_demo_clinic.py` documents).
from app.modules.agenda.models import Appointment, Cabinet  # noqa: F401
from app.modules.patients.models import Patient  # noqa: F401

ORG_ADMIN_EMAIL = "org-admin@demo.clinic"
ORG_ADMIN_PASSWORD = "demo1234"


async def main() -> None:
    async with async_session_maker() as db:
        existing_user = (
            await db.execute(select(User).where(User.email == ORG_ADMIN_EMAIL))
        ).scalar_one_or_none()
        if existing_user is not None:
            print(f"already exists: user {existing_user.id}")
            return

        first_clinic = (await db.execute(select(Clinic).limit(1))).scalar_one()

        org_admin_role = (
            await db.execute(
                select(Role).where(Role.name == "org_admin", Role.scope == "organization")
            )
        ).scalar_one()

        user = User(
            id=uuid4(),
            email=ORG_ADMIN_EMAIL,
            password_hash=hash_password(ORG_ADMIN_PASSWORD),
            first_name="Org",
            last_name="Admin",
        )
        db.add(user)
        await db.flush()

        db.add(
            OrganizationMembership(
                id=uuid4(),
                user_id=user.id,
                organization_id=first_clinic.organization_id,
                role_id=org_admin_role.id,
            )
        )
        await db.commit()
        print(
            f"created user {user.id} ({ORG_ADMIN_EMAIL}), organization {first_clinic.organization_id}"
        )


if __name__ == "__main__":
    asyncio.run(main())
