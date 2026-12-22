"""Pytest configuration and fixtures."""

import asyncio
import os
from collections.abc import AsyncGenerator

# Set TESTING before importing settings
os.environ["TESTING"] = "true"

from app.config import settings
from app.core.db_safety import (
    assert_safe_test_database_static,
    create_isolated_session_database,
    create_template_database,
    drop_isolated_session_database,
    drop_template_database,
    ensure_live_verified,
    ensure_live_verified_async,
    mark_as_template_async,
    recreate_from_template_async,
)

# Fail closed (string/URL checks only — see assert_safe_test_database_static's
# docstring for why the stronger, connection-based check is deferred rather
# than run here), and redirect DATABASE_URL to the verified test database,
# BEFORE importing anything else from `app` below. Two reasons this has to
# happen here, this early, rather than as a per-fixture check:
#
# 1. `app.database` constructs its module-level `engine` at import
#    time — bound permanently to whatever `settings.DATABASE_URL` is at
#    that exact moment — and some event-bus handlers (patient_timeline &
#    co.) query through that engine directly, bypassing the `get_db`
#    override the `client` fixture installs further down. If this
#    check/redirect ran after those imports, that engine would stay
#    bound to the real application database for the whole test session
#    no matter what TEST_DATABASE_URL said.
# 2. Dozens of `test_uninstall_roundtrip.py` files (one per removable
#    module) plus a handful of top-level migration tests build their own
#    raw DSN from `settings.DATABASE_URL` and/or spawn `alembic`/
#    `app.cli` subprocesses that inherit `os.environ` — bypassing
#    `db_session`'s engine entirely. Rather than teach every one of
#    those files about TEST_DATABASE_URL individually, this makes
#    `settings.DATABASE_URL` and the `DATABASE_URL` env var themselves
#    equal the verified test database for the rest of the process:
#    every later read of either (direct Python attribute access, or a
#    subprocess's own fresh `Settings()`) safely resolves to it.
#    `settings` is unfrozen pydantic-settings, so this reassignment is
#    the whole mechanism — no monkeypatch plumbing needed outside an
#    individual test's own scope.
#
# See app/core/db_safety.py for the full P0-incident context
# (2026-11-19: a local pytest run with no such separation silently wiped
# the shared dev database).
assert_safe_test_database_static(
    settings.TEST_DATABASE_URL, settings.DATABASE_URL, settings.ENVIRONMENT
)
TEST_DATABASE_URL = settings.TEST_DATABASE_URL
# Saved before the redirect below overwrites settings.DATABASE_URL — this
# is the real application database to compare TEST_DATABASE_URL against
# once ensure_live_verified actually runs (see the db_session fixture).
_REAL_APP_DATABASE_URL = settings.DATABASE_URL

# Per-process test database isolation (2026-11-25 fix — see db_safety.py's
# "Per-session test database isolation" section for the full incident and
# design rationale). Each pytest *process* gets its own uniquely-named
# sibling of TEST_DATABASE_URL's database on the same Postgres server, so
# two concurrent pytest invocations never race each other's per-test
# `create_all`/`drop_all` schema DDL against one shared database — this
# was previously possible and has been directly reproduced (deadlocks and
# "relation does not exist" errors from one process's schema teardown
# interleaving with another's setup).
#
# `create_isolated_session_database` returns `None`, never raising, if
# the server can't even be reached — the exact case the manifest/catalog
# CI jobs rely on (a deliberately unreachable `DATABASE_URL=.../stub`,
# no Postgres anywhere in the job, and no test in that job ever requests
# `db_session`). That case falls through unchanged, below, to the exact
# same `TEST_DATABASE_URL` this file has always used. Any other failure
# (a reachable server where `CREATE DATABASE` itself fails) is a real
# misconfiguration and is allowed to raise here, loudly, rather than
# silently falling back to the shared database this fix exists to stop
# using.
_ISOLATED_SESSION_DATABASE_URL = create_isolated_session_database(TEST_DATABASE_URL)
if _ISOLATED_SESSION_DATABASE_URL is not None:
    TEST_DATABASE_URL = _ISOLATED_SESSION_DATABASE_URL
    # Re-validate the derived URL with the same static check as the base
    # one above — cheap (no network) defense-in-depth against a bug in
    # the derivation itself, not because the base check already passing
    # leaves any real doubt.
    assert_safe_test_database_static(TEST_DATABASE_URL, settings.DATABASE_URL, settings.ENVIRONMENT)
    settings.TEST_DATABASE_URL = TEST_DATABASE_URL
    os.environ["TEST_DATABASE_URL"] = TEST_DATABASE_URL

os.environ["DATABASE_URL"] = TEST_DATABASE_URL
settings.DATABASE_URL = TEST_DATABASE_URL


#: Set by `pytest_sessionstart` below, once module registration (further
#: down this file) has populated `Base.metadata` with every table — the
#: schema template `db_session` clones from instead of running
#: `create_all` per test. `None` when there's no reachable Postgres at
#: all (manifest/catalog CI jobs) or template setup itself fails; either
#: way `db_session` falls back to the original create_all/drop_all path.
_TEMPLATE_DATABASE_URL: str | None = None


def pytest_sessionfinish() -> None:
    """Drop this process's isolated session database, if one was
    created. Runs once, at the very end of the whole pytest session —
    including after test failures, not just a clean run. Best-effort: a
    session killed outright (SIGKILL) never reaches this, which is why
    `create_isolated_session_database`'s own startup sweep (next
    session's, not this one's) reclaims it instead.
    """
    if _ISOLATED_SESSION_DATABASE_URL is not None:
        drop_isolated_session_database(_ISOLATED_SESSION_DATABASE_URL)
    if _TEMPLATE_DATABASE_URL is not None:
        drop_template_database(_TEMPLATE_DATABASE_URL)


import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

# Import all models so SQLAlchemy can configure relationships
from app.core.auth.models import Clinic, ClinicMembership, User  # noqa: F401
from app.core.plugins.loader import mount_modules, register_discovered
from app.database import Base, get_db
from app.database import engine as app_engine
from app.main import app
from app.modules.agenda.models import (  # noqa: F401
    Appointment,
    AppointmentCabinetEvent,
    AppointmentStatusEvent,
    Cabinet,
)
from app.modules.billing.models import (  # noqa: F401
    Invoice,
    InvoiceHistory,
    InvoiceItem,
    InvoicePayment,
    InvoiceSeries,
    InvoiceSeriesHistory,
)
from app.modules.budget.models import (  # noqa: F401
    Budget,
    BudgetHistory,
    BudgetItem,
    BudgetSignature,
)
from app.modules.catalog.models import (  # noqa: F401
    TreatmentCatalogItem,
    TreatmentCategory,
    TreatmentOdontogramMapping,
)
from app.modules.clinical_notes.models import ClinicalNote  # noqa: F401
from app.modules.india_gst.models import (  # noqa: F401
    IndiaGstCatalogItem,
    IndiaGstEinvoiceSubmission,
    IndiaGstInvoiceItem,
    IndiaGstSettings,
)
from app.modules.media.models import Document, MediaAttachment  # noqa: F401
from app.modules.odontogram.models import (  # noqa: F401
    OdontogramHistory,
    ToothRecord,
    Treatment,
    TreatmentTooth,
)
from app.modules.patients.models import Patient  # noqa: F401
from app.modules.payments.models import (  # noqa: F401
    PatientEarnedEntry,
    Payment,
    PaymentAllocation,
    PaymentHistory,
    Refund,
)
from app.modules.periodontogram.models import (  # noqa: F401
    PeriodontogramSite,
    PeriodontogramSnapshot,
    PeriodontogramTooth,
)
from app.modules.recalls.models import (  # noqa: F401
    Recall,
    RecallContactAttempt,
    RecallSettings,
)
from app.modules.schedules.models import (  # noqa: F401
    ClinicOverride,
    ClinicWeeklySchedule,
    ProfessionalOverride,
    ProfessionalWeeklySchedule,
    ScheduleShift,
)
from app.modules.treatment_plan.models import (  # noqa: F401
    AppointmentTreatment,
    PlannedTreatmentItem,
    TreatmentPlan,
)
from app.modules.verifactu.models import (  # noqa: F401
    VerifactuCertificate,
    VerifactuRecord,
    VerifactuRecordAttempt,
    VerifactuSettings,
    VerifactuVatClassification,
)

# Tests run with every discovered module mounted (the lifespan mounts only
# the installed ones; conftest is the one place that explicitly wants all).
# `include_restricted=True`: GitHub #208 excludes/defers 8 modules from the
# live product (never installable, never mounted by the real app), but
# their own test suites still need their router/events live on this shared
# test app — see `mount_modules`'s own docstring for why this is safe.
mount_modules(app, register_discovered(), include_restricted=True)


async def _build_schema_template(template_url: str) -> None:
    """Create every table once, in the template database, then mark it
    as a template. Needs `Base.metadata` fully populated — not just by
    `mount_modules(app, register_discovered())` above, but by every test
    *module's* own import-time side effects too (a handful add a table
    to `Base.metadata` directly when imported, e.g.
    test_module_yaml_loader.py's `seed_demo_items`) — which is why this
    runs from `pytest_collection_finish`, not `pytest_sessionstart`:
    collection is what imports every test module, and it hasn't happened
    yet at sessionstart time (confirmed the hard way — sessionstart ran
    before collection, so this test's table was missing from the
    template and every test in that file errored with
    `UndefinedTableError`)."""
    engine = create_async_engine(template_url, echo=False, poolclass=NullPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await engine.dispose()
    await mark_as_template_async(template_url)


def pytest_collection_finish(session: pytest.Session) -> None:
    """Build the schema template `db_session` clones from — once, here,
    rather than per test. Fires after collection has imported every test
    module (pytest's own hook-timing guarantee), so `Base.metadata` has
    every table, including ones only a specific test module adds, by the
    time this runs.

    Skips cleanly (`_TEMPLATE_DATABASE_URL` stays `None`) when there's no
    reachable Postgres at all — the manifest/catalog CI jobs' case,
    where `_ISOLATED_SESSION_DATABASE_URL` is already `None` for the same
    reason. `db_session` falls back to plain create_all/drop_all whenever
    this is `None`, so that path keeps working unchanged either way.
    """
    del session  # unused — the hook signature requires it
    global _TEMPLATE_DATABASE_URL
    if _ISOLATED_SESSION_DATABASE_URL is None:
        return
    template_url = create_template_database(TEST_DATABASE_URL)
    if template_url is None:
        return
    asyncio.run(_build_schema_template(template_url))
    _TEMPLATE_DATABASE_URL = template_url


@pytest_asyncio.fixture(autouse=True)
async def _dispose_app_engine() -> AsyncGenerator[None, None]:
    """Dispose the global app engine after every test.

    Event handlers (e.g. patient_timeline) use the module-level
    ``app.database.engine``; its pooled connections stay bound to the
    test's event loop and leak once the loop closes, exhausting CI
    Postgres near the end of the suite (TooManyConnectionsError).
    """
    yield
    await app_engine.dispose()


@pytest.fixture(autouse=True)
def _verify_live_database_for_alembic_roundtrip(request: pytest.FixtureRequest) -> None:
    """``alembic_roundtrip``-marked tests (test_alembic_roundtrip.py,
    test_boot_upgrade_roundtrip.py, every module's test_uninstall_roundtrip.py,
    …) build their own raw asyncpg connections and `alembic`/`app.cli`
    subprocesses instead of requesting `db_session` — so `db_session`'s own
    trigger for the connection-based identity check never fires for them.
    These are also the most destructive tests in the suite (full-schema
    drops), so they get the live check explicitly rather than relying on
    the static check alone.
    """
    if request.node.get_closest_marker("alembic_roundtrip") is not None:
        ensure_live_verified(TEST_DATABASE_URL, _REAL_APP_DATABASE_URL)


@pytest_asyncio.fixture
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    """Create a fresh database session for each test."""
    # The connection-based identity cross-check (asserts TEST_DATABASE_URL
    # isn't secretly the same physical Postgres as the real app database)
    # runs here, lazily and once per process — not at conftest.py import
    # time — so a pytest run that never requests db_session (the
    # manifest/catalog CI jobs, which use an unreachable DATABASE_URL=
    # .../stub and have no Postgres in the job at all) never needs a
    # reachable TEST_DATABASE_URL either. See db_safety.ensure_live_verified.
    # The `_async` variant specifically: this fixture is itself already
    # running inside pytest-asyncio's event loop, where the sync
    # ensure_live_verified's internal asyncio.run() would raise "cannot be
    # called from a running event loop".
    await ensure_live_verified_async(TEST_DATABASE_URL, _REAL_APP_DATABASE_URL)

    if _TEMPLATE_DATABASE_URL is not None:
        # Clone the template instead of replaying 180+ CREATE TABLE
        # statements — measured ~17x faster for this piece alone
        # (2026-12-04: 6.12s avg create_all+drop_all vs 0.35s avg clone+
        # drop, same schema, same machine). Every test still gets its
        # own real, independent database on its own connection — nothing
        # about test isolation changes (the 30+ tests that open a
        # *second* connection within one test, to simulate real
        # concurrent access, keep working exactly as before); only how
        # the empty schema gets there changes. Safe to run here: the
        # previous test's teardown below already disposed both engines
        # before yielding this fixture back, so nothing is connected to
        # this database right now.
        await recreate_from_template_async(TEST_DATABASE_URL, _TEMPLATE_DATABASE_URL)

    # Create a new engine for each test to avoid connection conflicts
    # NullPool: with one engine per test, pooled idle connections pile up
    # across ~800 tests and CI Postgres hits max_connections (100).
    test_engine = create_async_engine(TEST_DATABASE_URL, echo=False, poolclass=NullPool)
    test_session_maker = async_sessionmaker(
        test_engine, class_=AsyncSession, expire_on_commit=False
    )

    if _TEMPLATE_DATABASE_URL is None:
        # No reachable template (see pytest_sessionstart) — original path.
        async with test_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    async with test_session_maker() as session:
        # Mirror app/main.py's boot sequence: production always seeds the
        # roles/permissions/role_permissions tables before serving a single
        # request, so DB-backed resolution (RBAC_FROM_DB, issue #46) never
        # sees an empty catalog. Each test gets a brand-new, empty schema
        # (create_all above) with no such boot step of its own — without
        # this, every permission check made under the DB-backed path would
        # 403 against an empty role_permissions table regardless of role.
        from app.core.auth.seed_rbac import seed_rbac

        await seed_rbac(session)

        yield session

    # Dispose the global app engine's pool before drop_all (or, with a
    # template, before the *next* test's recreate): own-session event
    # handlers (patient_timeline & co.) leave connections on
    # app.database.engine, and if those outlive the drop/recreate their
    # locks block it — the full-suite deadlock in #188. _dispose_app_engine
    # (autouse, above) is set up first and so torn down *last* — after
    # this — so relying on it alone isn't enough; dispose explicitly
    # here, first.
    await app_engine.dispose()

    if _TEMPLATE_DATABASE_URL is None:
        # No template — drop_all here, same as always.
        async with test_engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
    # With a template, the *next* test's recreate_from_template_async
    # drops and rebuilds this database from scratch anyway — doing it
    # again here would just be redundant DDL work.

    await test_engine.dispose()


@pytest_asyncio.fixture(scope="function")
async def client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    """Create an HTTP client for testing."""

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        # NOTE (#188): production hands every request its own session;
        # this override shares ONE session across a test's requests, so
        # identity-mapped state (e.g. eager-loaded collections) can go
        # stale between requests on some local setups. Mimicking
        # production here (flush+expire per request) breaks ~70 tests
        # that rely on the shared-state semantics — tests that hit the
        # staleness instead call ``db_session.expire_all()`` themselves
        # before re-reading (see test_remove_budget_item).
        yield db_session

    app.dependency_overrides[get_db] = override_get_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def auth_headers(db_session: AsyncSession) -> dict[str, str]:
    """Create a test user directly in the DB and return auth headers."""
    from app.core.auth.service import create_access_token, hash_password

    user = User(
        email="test@example.com",
        password_hash=hash_password("TestPass1234"),
        first_name="Test",
        last_name="User",
    )
    db_session.add(user)
    await db_session.commit()
    token = create_access_token(user.id, token_version=user.token_version)
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture
async def test_clinic(
    db_session: AsyncSession, auth_headers: dict[str, str], client: AsyncClient
) -> Clinic:
    """Create a test clinic and assign the test user as admin."""
    from uuid import uuid4

    # Get user from /me endpoint
    response = await client.get("/api/v1/auth/me", headers=auth_headers)
    user_id = response.json()["data"]["user"]["id"]

    # Create clinic
    # 2026-12-08: timezone set explicitly — Clinic.timezone lost its
    # "Europe/Madrid" column default (it's now an optional override of
    # Organization.timezone; this fixture builds no Organization at all,
    # same as before). Every test relying on this fixture's clinic
    # resolving to Madrid wall-clock semantics did so implicitly via that
    # old default — preserved explicitly here instead, rather than
    # silently falling back to UTC.
    clinic = Clinic(
        id=uuid4(),
        name="Test Clinic",
        tax_id="B12345678",
        address={"street": "Test St", "city": "Madrid"},
        settings={"slot_duration_min": 15},
        timezone="Europe/Madrid",
    )
    db_session.add(clinic)
    await db_session.flush()

    # Create admin membership
    membership = ClinicMembership(
        id=uuid4(),
        user_id=user_id,
        clinic_id=clinic.id,
        role="admin",
    )
    db_session.add(membership)

    # Default cabinet so appointment-oriented tests resolve cabinet FK
    # without extra setup.

    db_session.add(
        Cabinet(
            id=uuid4(),
            clinic_id=clinic.id,
            name="Gabinete 1",
            color="#3B82F6",
            display_order=0,
            is_active=True,
        )
    )

    await db_session.commit()

    return clinic


@pytest_asyncio.fixture
async def test_patient(db_session: AsyncSession, test_clinic: Clinic) -> Patient:
    """Create a test patient in the test clinic."""
    from uuid import uuid4

    patient = Patient(
        id=uuid4(),
        clinic_id=test_clinic.id,
        first_name="Test",
        last_name="Patient",
        email="patient@test.com",
        phone="+34666123456",
    )
    db_session.add(patient)
    await db_session.commit()

    return patient


@pytest_asyncio.fixture
async def mailpit_api() -> AsyncGenerator[AsyncClient, None]:
    """SUB-D: an ``AsyncClient`` bound to Mailpit's own REST API.

    Function-scoped: this project's pytest-asyncio defaults to a
    function-scoped event loop (`asyncio_default_fixture_loop_scope`),
    and a session-scoped async fixture conflicts with that (`ScopeMismatch`)
    unless every consumer opts into a matching `loop_scope` marker. Mailpit
    itself is still the external, never-torn-down-by-this-suite container
    either way — only the client wrapper is per-test. Skips (not errors)
    when unreachable, so a developer who hasn't run `docker-compose up
    mailpit` still gets a clean local `pytest` run, the same posture
    already used for `pdftotext` in CI (see that step's own comment in
    ci.yml).
    """
    base_url = f"http://{os.environ.get('MAILPIT_HOST', 'localhost')}:{os.environ.get('MAILPIT_API_PORT', '8025')}"
    async with AsyncClient(base_url=base_url, timeout=2.0) as client:
        try:
            resp = await client.get("/")
            resp.raise_for_status()
        except Exception:  # noqa: BLE001 — any connectivity failure means "skip", not "error"
            pytest.skip(
                f"Mailpit not reachable at {base_url} — run `docker-compose up mailpit` "
                "or set MAILPIT_HOST/MAILPIT_API_PORT"
            )
        yield client
