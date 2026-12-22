"""Creates (idempotently) a dedicated test-only admin account for the
Schemathesis API-contract-fuzzing CI job (api-contract.yml) — a real
Organization/Clinic/User/ClinicMembership(admin), seeded via the app's
own models directly against whatever DATABASE_URL the environment
currently resolves to (the workflow points this at `db_test`, never
`db` — see docker-compose.schemathesis.yml).

Deliberately NOT the shared demo admin (admin@demo.clinic) — a separate
account named by SCHEMATHESIS_TEST_ADMIN_EMAIL/SCHEMATHESIS_TEST_ADMIN_
PASSWORD (repository secrets, not created by this script — see Task 17
of the QA-infrastructure plan for that requirement), so this job's
fuzzing traffic is attributable to its own identity, never conflated
with interactive demo use.

Idempotent: if the account already exists (a re-run of this job against
a database that wasn't freshly reset), updates its password rather than
failing on a duplicate-email conflict.
"""

from __future__ import annotations

import asyncio
import os
import sys
import uuid

from fastapi import FastAPI
from sqlalchemy import select

from app.core.auth.models import Clinic, ClinicMembership, Organization, User
from app.core.auth.seed_rbac import seed_rbac
from app.core.auth.service import hash_password
from app.core.plugins.loader import mount_modules, register_discovered
from app.core.plugins.service import ModuleService
from app.database import async_session_maker


async def _seed(email: str, password: str) -> None:
    # Clinic/User carry string-referenced relationships (e.g. to
    # Patient) that only resolve once every module's models package has
    # been imported — the same reason scripts/seed_demo.py calls this
    # before touching the ORM at all (confirmed directly: omitting this
    # raises `sqlalchemy.exc.InvalidRequestError: ... failed to locate
    # a name ('Patient')` the moment Clinic's mapper is configured).
    discovered = register_discovered()

    async with async_session_maker() as db:
        # This script runs as its own process, separate from the app's
        # lifespan, so module_registry starts with no module marked
        # active here — mount the same modules `modules install-all`
        # (the workflow step immediately before this one) actually
        # installed, so module_registry.list_active() is populated for
        # seed_rbac()'s module-permission catalogue. Without this,
        # _catalogue() never adds any module's permissions to `found`,
        # and ORG_ROLE_PERMISSIONS/PLATFORM_ROLE_PERMISSIONS entries
        # that grant a module permission (e.g. org_reporting_viewer ->
        # reports.organization.read) KeyError in _reconcile_role.
        # Identical fix/reasoning to scripts/seed_demo.py's own
        # main() — see that script's comment for the original
        # diagnosis.
        installed = await ModuleService.installed_names(db)
        mount_modules(FastAPI(), [m for m in discovered if m.name in installed])

        await seed_rbac(db)

        existing = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
        if existing is not None:
            existing.password_hash = hash_password(password)
            existing.is_active = True
            await db.commit()
            print(f"Updated existing Schemathesis test admin: {email}")
            return

        org = Organization(id=uuid.uuid4(), name="Schemathesis Test Org")
        db.add(org)
        await db.flush()

        clinic = Clinic(
            id=uuid.uuid4(),
            name="Schemathesis Test Clinic",
            tax_id="B00000000",
            organization_id=org.id,
            address={},
            settings={},
        )
        db.add(clinic)

        user = User(
            id=uuid.uuid4(),
            email=email,
            password_hash=hash_password(password),
            first_name="Schemathesis",
            last_name="Test Admin",
            is_active=True,
        )
        db.add(user)
        await db.flush()

        db.add(
            ClinicMembership(
                id=uuid.uuid4(),
                user_id=user.id,
                clinic_id=clinic.id,
                role="admin",
            )
        )
        await db.commit()
        print(f"Created Schemathesis test admin: {email}")


if __name__ == "__main__":
    email = os.environ.get("SCHEMATHESIS_TEST_ADMIN_EMAIL")
    password = os.environ.get("SCHEMATHESIS_TEST_ADMIN_PASSWORD")
    if not email or not password:
        print(
            "SCHEMATHESIS_TEST_ADMIN_EMAIL/SCHEMATHESIS_TEST_ADMIN_PASSWORD "
            "must both be set — refusing to seed with empty credentials.",
            file=sys.stderr,
        )
        sys.exit(1)
    asyncio.run(_seed(email, password))
