"""Regression tests for the P0 test-database safety guard (2026-11-19).

Every rejection scenario here is validated with constructed URLs and
mocked connections — never against a real application database. The
guard this file protects is what stands between a `pytest` run and
destroying whatever `DATABASE_URL` happens to point at; these tests must
never be the thing that does that.
"""

from __future__ import annotations

import asyncio
import inspect
import os
import subprocess
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.core import db_safety
from app.core.db_safety import (
    AUTHORIZED_MIGRATION_SOURCE,
    CONFIRM_MIGRATION_DB_ENV,
    MIGRATION_SOURCE_ENV,
    SESSION_DB_STALE_SECONDS,
    UnsafeMigrationError,
    UnsafeTestDatabaseError,
    _maintenance_dsn,
    _session_database_name,
    assert_safe_migration,
    assert_safe_test_database_live,
    assert_safe_test_database_static,
    classify_database_role,
    create_isolated_session_database,
    drop_isolated_session_database,
    ensure_live_verified,
    ensure_live_verified_async,
)

APP_URL = "postgresql+asyncpg://dental:pw@db:5432/dental_clinic"
TEST_URL = "postgresql+asyncpg://dental_test:pw@db_test:5432/dental_clinic_test"


# --- Static (string/URL-only) checks ---------------------------------------


def test_missing_test_database_url_is_rejected() -> None:
    """Scenario 1: TEST_DATABASE_URL missing — reject."""
    with pytest.raises(UnsafeTestDatabaseError, match="TEST_DATABASE_URL is not set"):
        assert_safe_test_database_static(None, APP_URL, "development")


def test_empty_string_test_database_url_is_rejected() -> None:
    with pytest.raises(UnsafeTestDatabaseError, match="TEST_DATABASE_URL is not set"):
        assert_safe_test_database_static("", APP_URL, "development")


def test_test_url_equal_to_app_url_is_rejected() -> None:
    """Scenario 2: test URL equals application URL — reject."""
    with pytest.raises(UnsafeTestDatabaseError, match="same database as DATABASE_URL"):
        assert_safe_test_database_static(APP_URL, APP_URL, "development")


def test_test_url_equal_to_app_url_different_driver_suffix_is_rejected() -> None:
    """Same (host, port, db) even though the driver string differs."""
    app_url = "postgresql+psycopg2://dental:pw@db:5432/dental_clinic"
    test_url = "postgresql+asyncpg://dental:pw@db:5432/dental_clinic"
    with pytest.raises(UnsafeTestDatabaseError, match="same database as DATABASE_URL"):
        assert_safe_test_database_static(test_url, app_url, "development")


def test_database_name_without_test_marker_is_rejected() -> None:
    """Scenario 6: test database identity doesn't look disposable — reject."""
    not_test_url = "postgresql+asyncpg://dental_test:pw@db_test:5432/dental_clinic"
    with pytest.raises(UnsafeTestDatabaseError, match="doesn't look like a test database"):
        assert_safe_test_database_static(not_test_url, APP_URL, "development")


def test_production_environment_is_rejected_even_with_a_valid_test_url() -> None:
    """Scenarios 4 & 5: production environment / production-ish target — reject."""
    with pytest.raises(UnsafeTestDatabaseError, match="ENVIRONMENT=production"):
        assert_safe_test_database_static(TEST_URL, APP_URL, "production")


def test_production_check_runs_before_the_missing_url_check() -> None:
    """Production is refused outright — not merely "missing config"."""
    with pytest.raises(UnsafeTestDatabaseError, match="ENVIRONMENT=production"):
        assert_safe_test_database_static(None, APP_URL, "production")


def test_valid_distinct_test_database_is_permitted() -> None:
    """Scenario 7: correct, isolated test database — permit (no raise)."""
    assert_safe_test_database_static(TEST_URL, APP_URL, "development")


def test_ci_shaped_database_names_are_permitted() -> None:
    """Scenario 11: CI's two-database-on-one-service pattern is supported."""
    ci_app_url = "postgresql+asyncpg://dental:testpass@localhost:5432/dental_clinic_test"
    ci_test_url = "postgresql+asyncpg://dental:testpass@localhost:5432/dental_clinic_pytest"
    assert_safe_test_database_static(ci_test_url, ci_app_url, "test")


# --- Live (connection-based) checks, fully mocked ---------------------------


def _identity_sequence(*identities: tuple[str, str, int] | None):
    """Build an AsyncMock side_effect yielding these identities in order."""
    return AsyncMock(side_effect=list(identities))


def test_unreachable_test_database_is_rejected() -> None:
    """The live check requires TEST_DATABASE_URL to actually be reachable."""
    with patch.object(db_safety, "_server_identity", _identity_sequence(None)):
        with pytest.raises(UnsafeTestDatabaseError, match="Could not connect to TEST_DATABASE_URL"):
            assert_safe_test_database_live(TEST_URL, APP_URL)


def test_same_physical_database_behind_different_looking_urls_is_rejected() -> None:
    """Scenario 3: different spelling, same actual Postgres — reject."""
    same_identity = ("dental_clinic", "10.0.0.5", 5432)
    with patch.object(
        db_safety, "_server_identity", _identity_sequence(same_identity, same_identity)
    ):
        with pytest.raises(UnsafeTestDatabaseError, match="same physical Postgres database"):
            assert_safe_test_database_live(TEST_URL, APP_URL)


def test_genuinely_distinct_databases_pass_the_live_check() -> None:
    test_identity = ("dental_clinic_test", "10.0.0.6", 5432)
    app_identity = ("dental_clinic", "10.0.0.5", 5432)
    with patch.object(
        db_safety, "_server_identity", _identity_sequence(test_identity, app_identity)
    ):
        assert_safe_test_database_live(TEST_URL, APP_URL)  # no raise


def test_live_check_tolerates_an_unreachable_app_url() -> None:
    """CI's manifest-only jobs point DATABASE_URL at .../stub — unreachable,
    and that must never block a genuinely isolated TEST_DATABASE_URL."""
    test_identity = ("dental_clinic_test", "10.0.0.6", 5432)
    with patch.object(db_safety, "_server_identity", _identity_sequence(test_identity, None)):
        assert_safe_test_database_live(TEST_URL, APP_URL)  # no raise


def test_ensure_live_verified_runs_at_most_once_per_process() -> None:
    """Scenario 8 (migration-roundtrip tests share this same lazy trigger)
    and the memoization that keeps a per-test fixture from re-probing the
    network on every single test."""
    db_safety._live_verified = False  # isolate from any earlier test in this session
    test_identity = ("dental_clinic_test", "10.0.0.6", 5432)
    app_identity = ("dental_clinic", "10.0.0.5", 5432)
    mock = _identity_sequence(test_identity, app_identity)
    with patch.object(db_safety, "_server_identity", mock):
        ensure_live_verified(TEST_URL, APP_URL)
        ensure_live_verified(TEST_URL, APP_URL)
        ensure_live_verified(TEST_URL, APP_URL)
    assert mock.call_count == 2  # one (test, app) pair — not six
    db_safety._live_verified = False  # don't leak into other test files


def test_ensure_live_verified_rejects_an_unsafe_target() -> None:
    """Scenario 8: migration-roundtrip-shaped usage with an unsafe target — reject."""
    db_safety._live_verified = False
    same_identity = ("dental_clinic", "10.0.0.5", 5432)
    with patch.object(
        db_safety, "_server_identity", _identity_sequence(same_identity, same_identity)
    ):
        with pytest.raises(UnsafeTestDatabaseError):
            ensure_live_verified(TEST_URL, APP_URL)
    db_safety._live_verified = False


async def test_ensure_live_verified_async_works_inside_a_running_event_loop() -> None:
    """Regression for a real bug caught during manual verification: `db_session`
    is itself an async fixture already running inside pytest-asyncio's event
    loop, so calling the *sync* `ensure_live_verified` there raised
    "asyncio.run() cannot be called from a running event loop" the first
    time this was wired up. `ensure_live_verified_async` is the fix — this
    test runs inside pytest-asyncio's loop (asyncio_mode = "auto"), exactly
    like `db_session` does, so it would have caught that regression."""
    db_safety._live_verified = False
    test_identity = ("dental_clinic_test", "10.0.0.6", 5432)
    app_identity = ("dental_clinic", "10.0.0.5", 5432)
    with patch.object(
        db_safety, "_server_identity", _identity_sequence(test_identity, app_identity)
    ):
        await ensure_live_verified_async(TEST_URL, APP_URL)  # must not raise
    db_safety._live_verified = False


async def test_ensure_live_verified_async_rejects_an_unsafe_target() -> None:
    db_safety._live_verified = False
    same_identity = ("dental_clinic", "10.0.0.5", 5432)
    with patch.object(
        db_safety, "_server_identity", _identity_sequence(same_identity, same_identity)
    ):
        with pytest.raises(UnsafeTestDatabaseError):
            await ensure_live_verified_async(TEST_URL, APP_URL)
    db_safety._live_verified = False


def test_sync_and_async_entry_points_share_the_same_memoization() -> None:
    """Whichever of ensure_live_verified / ensure_live_verified_async runs
    first marks the module as verified for the other too — the suite mixes
    sync (`alembic_roundtrip`-marker) and async (`db_session`) fixtures in
    the same process and must not probe the network twice.

    Plain (sync) test on purpose: ensure_live_verified's asyncio.run() must
    not be called from inside a running loop, so this can't be an `async
    def` test calling it directly (that was a bug in an earlier version of
    this very test — asyncio.run(ensure_live_verified_async(...)) is the
    correct way to drive the async entry point from sync code)."""
    db_safety._live_verified = False
    test_identity = ("dental_clinic_test", "10.0.0.6", 5432)
    app_identity = ("dental_clinic", "10.0.0.5", 5432)
    mock = _identity_sequence(test_identity, app_identity)
    with patch.object(db_safety, "_server_identity", mock):
        ensure_live_verified(TEST_URL, APP_URL)
        asyncio.run(ensure_live_verified_async(TEST_URL, APP_URL))
    assert mock.call_count == 2  # the sync call verified; the async call was a no-op
    db_safety._live_verified = False


# --- Structural guarantees (scenarios 9, 10, 12) -----------------------------


def test_assert_static_raises_before_returning_anything_usable() -> None:
    """Scenario 9: a failed check is a raised exception, not a sentinel
    value a caller might accidentally treat as "ok, carry on" — there is
    no return value to fall back to on failure."""
    with pytest.raises(UnsafeTestDatabaseError):
        result = assert_safe_test_database_static(None, APP_URL, "development")
        assert result is None  # unreachable if the raise above fired, by design


def _conftest_source() -> str:
    path = Path(__file__).with_name("conftest.py")
    return path.read_text(encoding="utf-8")


def test_conftest_validates_before_importing_app_database_or_app_main() -> None:
    """Scenario 12: the normal local/documented `pytest` command is safe —
    guards the exact ordering bug this incident turned on. `app.database`
    builds a module-level engine at import time; if the safety check or
    the DATABASE_URL redirect ran after that import, the engine would stay
    bound to the real application database for the whole test session no
    matter what TEST_DATABASE_URL said."""
    src = _conftest_source()
    check_pos = src.index("assert_safe_test_database_static(")
    redirect_pos = src.index("settings.DATABASE_URL = TEST_DATABASE_URL")
    database_import_pos = src.index("from app.database import")
    main_import_pos = src.index("from app.main import app")

    assert check_pos < database_import_pos, (
        "assert_safe_test_database_static must run before `from app.database import …` "
        "— app.database constructs its engine at import time."
    )
    assert redirect_pos < database_import_pos, (
        "settings.DATABASE_URL must be redirected before `from app.database import …`."
    )
    assert check_pos < main_import_pos
    assert redirect_pos < main_import_pos


def test_conftest_never_falls_back_to_database_url_for_the_test_engine() -> None:
    """Scenario 9 (no fallback) made concrete: db_session's own engine is
    always built from TEST_DATABASE_URL, never settings.DATABASE_URL
    directly (which — by the time db_session runs — holds the *redirected*
    value anyway, but the source should say so explicitly, not rely on
    that coincidence)."""
    from tests.conftest import db_session

    src = inspect.getsource(db_session)
    assert "create_async_engine(TEST_DATABASE_URL" in src
    assert "settings.DATABASE_URL" not in src


def test_classify_database_role_test_name() -> None:
    url = "postgresql+asyncpg://u:p@h:5432/dental_clinic_test"
    assert classify_database_role(url, "development") == "test"


def test_classify_database_role_staging_name() -> None:
    url = "postgresql+asyncpg://u:p@h:5432/dental_clinic_staging"
    assert classify_database_role(url, "development") == "staging"


def test_classify_database_role_production_by_environment() -> None:
    url = "postgresql+asyncpg://u:p@h:5432/dental_clinic"
    assert classify_database_role(url, "production") == "production"


def test_classify_database_role_production_by_name() -> None:
    url = "postgresql+asyncpg://u:p@h:5432/dental_clinic_prod"
    assert classify_database_role(url, "development") == "production"


def test_classify_database_role_default_development() -> None:
    url = "postgresql+asyncpg://u:p@h:5432/dental_clinic"
    assert classify_database_role(url, "development") == "development"


def test_classify_database_role_test_name_wins_over_production_environment() -> None:
    """Naming is the primary signal — a database that looks disposable is
    treated as disposable regardless of what ENVIRONMENT claims (that
    contradiction is instead rejected outright by assert_safe_migration)."""
    url = "postgresql+asyncpg://u:p@h:5432/dental_clinic_test"
    assert classify_database_role(url, "production") == "test"


DEV_URL = "postgresql+asyncpg://u:p@h:5432/dental_clinic"
STAGING_URL = "postgresql+asyncpg://u:p@h:5432/dental_clinic_staging"
PROD_NAMED_URL = "postgresql+asyncpg://u:p@h:5432/dental_clinic_prod"
TEST_NAMED_URL = "postgresql+asyncpg://u:p@h:5432/dental_clinic_test"
DISTINCT_TEST_URL = "postgresql+asyncpg://u:p@h:5433/dental_clinic_test"


def test_assert_safe_migration_blocks_unauthorized_downgrade_against_dev() -> None:
    with pytest.raises(UnsafeMigrationError, match="Refusing destructive 'downgrade'"):
        assert_safe_migration("downgrade", DEV_URL, DISTINCT_TEST_URL, "development")


def test_assert_safe_migration_blocks_unauthorized_downgrade_against_staging() -> None:
    with pytest.raises(UnsafeMigrationError, match="Refusing destructive 'downgrade'"):
        assert_safe_migration("downgrade", STAGING_URL, DISTINCT_TEST_URL, "development")


def test_assert_safe_migration_allows_downgrade_with_exact_name_confirmation(monkeypatch) -> None:
    monkeypatch.setenv(CONFIRM_MIGRATION_DB_ENV, "dental_clinic")
    assert_safe_migration("downgrade", DEV_URL, DISTINCT_TEST_URL, "development")  # no raise


def test_assert_safe_migration_rejects_confirmation_naming_the_wrong_database(monkeypatch) -> None:
    """The confirmation value must name THIS target exactly — confirming a
    different database by name must not grant blanket permission."""
    monkeypatch.setenv(CONFIRM_MIGRATION_DB_ENV, "some_other_db")
    with pytest.raises(UnsafeMigrationError, match="Refusing destructive 'downgrade'"):
        assert_safe_migration("downgrade", DEV_URL, DISTINCT_TEST_URL, "development")


def test_assert_safe_migration_allows_downgrade_from_the_authorized_application_path(
    monkeypatch,
) -> None:
    monkeypatch.setenv(MIGRATION_SOURCE_ENV, AUTHORIZED_MIGRATION_SOURCE)
    assert_safe_migration("downgrade", DEV_URL, DISTINCT_TEST_URL, "development")  # no raise


def test_assert_safe_migration_authorized_marker_with_wrong_value_does_not_bypass(
    monkeypatch,
) -> None:
    monkeypatch.setenv(MIGRATION_SOURCE_ENV, "something-a-human-typed")
    with pytest.raises(UnsafeMigrationError, match="Refusing destructive 'downgrade'"):
        assert_safe_migration("downgrade", DEV_URL, DISTINCT_TEST_URL, "development")


def test_assert_safe_migration_allows_downgrade_against_a_test_database() -> None:
    assert_safe_migration("downgrade", TEST_NAMED_URL, DISTINCT_TEST_URL, "development")  # no raise


def test_assert_safe_migration_does_not_gate_upgrade() -> None:
    """Module installs/upgrades run automatically in production via the
    lifecycle processor (and `app.cli db upgrade` at boot, ADR 0020) —
    gating upgrade would require changing that deployment workflow, a
    separate, approval-gated decision."""
    assert_safe_migration("upgrade", DEV_URL, DISTINCT_TEST_URL, "development")  # no raise
    assert_safe_migration("upgrade", STAGING_URL, DISTINCT_TEST_URL, "development")  # no raise


def test_assert_safe_migration_rejects_production_environment_with_test_named_db() -> None:
    with pytest.raises(UnsafeMigrationError, match="Refusing a contradictory migration target"):
        assert_safe_migration("upgrade", TEST_NAMED_URL, DISTINCT_TEST_URL, "production")


def test_assert_safe_migration_rejects_non_production_environment_with_prod_named_db() -> None:
    with pytest.raises(UnsafeMigrationError, match="Refusing a contradictory migration target"):
        assert_safe_migration("upgrade", PROD_NAMED_URL, DISTINCT_TEST_URL, "development")


def test_assert_safe_migration_rejects_ambiguous_identical_urls() -> None:
    """DATABASE_URL and TEST_DATABASE_URL resolving to the same (host,
    port, db) but not test-named — this guard refuses to guess which one
    is meant, for upgrade or downgrade alike."""
    with pytest.raises(UnsafeMigrationError, match="ambiguous migration target"):
        assert_safe_migration("upgrade", DEV_URL, DEV_URL, "development")


def test_assert_safe_migration_permits_normal_development_upgrade() -> None:
    """The ordinary, unremarkable case must not be blocked by any of this."""
    assert_safe_migration("upgrade", DEV_URL, DISTINCT_TEST_URL, "development")  # no raise


# --- End-to-end: the real `alembic` CLI through `alembic/env.py` ------------
#
# Every invocation below targets a nonexistent host (`dev-fake-host-xyz`) —
# even a scenario the guard is expected to ALLOW through can therefore never
# reach a real database: it fails at DNS resolution instead, which is the
# assertion that proves the guard didn't block it (a block raises our own
# UnsafeMigrationError message well before any connection is attempted).
# This is how "verify the safeguard without running destructive migrations
# against development or production" is satisfied for the real CLI path,
# not just the pure function above.

BACKEND_ROOT = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_ROOT / "alembic.ini"
_FAKE_HOST = "dev-fake-host-xyz"


def _run_alembic(
    args: list[str], *, database_url: str, environment: str, extra_env: dict | None = None
):
    env = {
        **os.environ,
        "DATABASE_URL": database_url,
        "TEST_DATABASE_URL": f"postgresql+asyncpg://u:p@{_FAKE_HOST}:5433/dental_clinic_test",
        "ENVIRONMENT": environment,
    }
    env.pop(MIGRATION_SOURCE_ENV, None)
    env.pop(CONFIRM_MIGRATION_DB_ENV, None)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        ["alembic", "-c", str(ALEMBIC_INI), *args],
        cwd=str(BACKEND_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
    )


def _blocked_by_our_guard(result: subprocess.CompletedProcess) -> bool:
    return "app.core.db_safety.UnsafeMigrationError" in result.stderr


@pytest.mark.alembic_roundtrip
def test_cli_downgrade_against_dev_looking_database_is_blocked() -> None:
    result = _run_alembic(
        ["downgrade", "whatsapp_kapso@-1"],
        database_url=f"postgresql+asyncpg://u:p@{_FAKE_HOST}:5432/dental_clinic",
        environment="development",
    )
    assert result.returncode != 0
    assert _blocked_by_our_guard(result)
    assert "Refusing destructive 'downgrade'" in result.stderr


@pytest.mark.alembic_roundtrip
def test_cli_downgrade_with_exact_confirmation_reaches_connection_stage_not_blocked() -> None:
    result = _run_alembic(
        ["downgrade", "whatsapp_kapso@-1"],
        database_url=f"postgresql+asyncpg://u:p@{_FAKE_HOST}:5432/dental_clinic",
        environment="development",
        extra_env={CONFIRM_MIGRATION_DB_ENV: "dental_clinic"},
    )
    assert result.returncode != 0  # the fake host still can't resolve
    assert not _blocked_by_our_guard(result)
    assert "gaierror" in result.stderr or "Name or service not known" in result.stderr


@pytest.mark.alembic_roundtrip
def test_cli_downgrade_from_authorized_application_marker_is_not_blocked() -> None:
    result = _run_alembic(
        ["downgrade", "whatsapp_kapso@-1"],
        database_url=f"postgresql+asyncpg://u:p@{_FAKE_HOST}:5432/dental_clinic",
        environment="development",
        extra_env={MIGRATION_SOURCE_ENV: AUTHORIZED_MIGRATION_SOURCE},
    )
    assert result.returncode != 0
    assert not _blocked_by_our_guard(result)


@pytest.mark.alembic_roundtrip
def test_cli_downgrade_against_test_named_database_is_not_blocked() -> None:
    result = _run_alembic(
        ["downgrade", "whatsapp_kapso@-1"],
        database_url=f"postgresql+asyncpg://u:p@{_FAKE_HOST}:5432/dental_clinic_test",
        environment="development",
    )
    assert result.returncode != 0
    assert not _blocked_by_our_guard(result)


@pytest.mark.alembic_roundtrip
def test_cli_upgrade_against_dev_looking_database_is_not_blocked() -> None:
    """Upgrade is never gated — module installs/upgrades run automatically
    in production (lifecycle processor, `app.cli db upgrade` at boot)."""
    result = _run_alembic(
        ["upgrade", "whatsapp_kapso@head"],
        database_url=f"postgresql+asyncpg://u:p@{_FAKE_HOST}:5432/dental_clinic",
        environment="development",
    )
    assert result.returncode != 0
    assert not _blocked_by_our_guard(result)


@pytest.mark.alembic_roundtrip
def test_cli_rejects_prod_environment_with_test_named_database() -> None:
    result = _run_alembic(
        ["upgrade", "heads"],
        database_url=f"postgresql+asyncpg://u:p@{_FAKE_HOST}:5432/dental_clinic_test",
        environment="production",
        extra_env={
            # Unrelated prod-only requirements — satisfied here purely so
            # Settings() construction succeeds and this guard is actually
            # reached; not something this guard itself checks.
            "BUDGET_PUBLIC_SECRET_KEY": "a" * 32,
            "AGENDA_PUBLIC_SECRET_KEY": "b" * 32,
            "WHATSAPP_KAPSO_SHARED_ACTION_SECRET_KEY": "c" * 32,
            # _validate_email_from_address (added alongside this test's own
            # guard): a real sender address, since the CI runner has no
            # ambient EMAIL_FROM_ADDRESS to fall back on like a dev .env does.
            "EMAIL_FROM_ADDRESS": "ci@dentisflow.test",
        },
    )
    assert result.returncode != 0
    assert _blocked_by_our_guard(result)
    assert "contradictory migration target" in result.stderr


@pytest.mark.alembic_roundtrip
def test_cli_rejects_identical_database_url_and_test_database_url() -> None:
    same = f"postgresql+asyncpg://u:p@{_FAKE_HOST}:5432/dental_clinic"
    env = {
        **os.environ,
        "DATABASE_URL": same,
        "TEST_DATABASE_URL": same,
        "ENVIRONMENT": "development",
    }
    env.pop(MIGRATION_SOURCE_ENV, None)
    env.pop(CONFIRM_MIGRATION_DB_ENV, None)
    result = subprocess.run(
        ["alembic", "-c", str(ALEMBIC_INI), "upgrade", "heads"],
        cwd=str(BACKEND_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
    )
    assert result.returncode != 0
    assert _blocked_by_our_guard(result)
    assert "ambiguous migration target" in result.stderr


def test_conftest_drop_all_only_ever_targets_the_test_engine() -> None:
    """Scenario 10: teardown (create_all/drop_all) only ever runs against
    test_engine — never against app_engine or any other connection — so a
    failure elsewhere in teardown can't be mistaken for license to fall
    back to touching a different database."""
    from tests.conftest import db_session

    src = inspect.getsource(db_session)
    assert src.count("Base.metadata.drop_all") == 1
    assert src.count("Base.metadata.create_all") == 1
    # Every create_all/drop_all call in this fixture runs through
    # `test_engine` (via `conn.run_sync`, where `conn` comes from
    # `test_engine.begin()`) — app_engine only ever appears in a
    # `.dispose()` call, which closes a pool rather than touching schema.
    assert "app_engine.dispose()" in src
    assert "app_engine.begin()" not in src


# --- Per-session test database isolation (2026-11-25 fix) -------------------
#
# Confirmed defect this closes: two concurrent pytest processes sharing one
# fixed TEST_DATABASE_URL database raced each other's per-test
# `create_all`/`drop_all` schema DDL (reproduced directly as
# `UndefinedTableError: relation "users" does not exist` and
# `DeadlockDetectedError`). These tests mock the Postgres connection, same
# as the live-check tests above — never touch a real database.

_BASE_TEST_URL = "postgresql+asyncpg://dental_test:pw@db_test:5432/dental_clinic_test"


def test_maintenance_dsn_swaps_only_the_database_name() -> None:
    dsn = _maintenance_dsn(_BASE_TEST_URL)
    assert dsn.startswith("postgresql://dental_test:pw@db_test:5432/postgres")


def test_session_database_name_matches_the_isolation_regex() -> None:
    name = _session_database_name("dental_clinic_test")
    match = db_safety._SESSION_DB_NAME_RE.match(name)
    assert match is not None
    assert match.group("base") == "dental_clinic_test"
    assert name.startswith("dental_clinic_test_s")
    assert "test" in name  # the floor assert_safe_test_database_static requires


def test_create_isolated_session_database_returns_none_when_unreachable() -> None:
    """The one case this must never raise for — a job with no live
    Postgres anywhere (manifest/catalog CI jobs) must keep working."""
    with patch.object(db_safety.asyncpg, "connect", AsyncMock(side_effect=OSError("no route"))):
        assert create_isolated_session_database(_BASE_TEST_URL) is None


def test_create_isolated_session_database_creates_a_uniquely_named_sibling() -> None:
    conn = AsyncMock()
    conn.fetch = AsyncMock(return_value=[])  # no stale databases to sweep
    conn.execute = AsyncMock()
    conn.close = AsyncMock()
    with patch.object(db_safety.asyncpg, "connect", AsyncMock(return_value=conn)):
        new_url = create_isolated_session_database(_BASE_TEST_URL)

    assert new_url is not None
    from sqlalchemy.engine import make_url

    new_name = make_url(new_url).database
    assert new_name.startswith("dental_clinic_test_s")
    create_calls = [c for c in conn.execute.call_args_list if "CREATE DATABASE" in c.args[0]]
    assert len(create_calls) == 1
    assert new_name in create_calls[0].args[0]
    conn.close.assert_awaited_once()


def test_create_isolated_session_database_propagates_a_real_failure() -> None:
    """Connected fine, but CREATE DATABASE itself failed — a real
    misconfiguration in an otherwise-live environment. Must not be
    swallowed into a silent fallback (that would quietly reintroduce the
    shared-database collision this mechanism exists to close)."""
    conn = AsyncMock()
    conn.fetch = AsyncMock(return_value=[])
    conn.execute = AsyncMock(side_effect=RuntimeError("permission denied to create database"))
    conn.close = AsyncMock()
    with patch.object(db_safety.asyncpg, "connect", AsyncMock(return_value=conn)):
        with pytest.raises(RuntimeError, match="permission denied"):
            create_isolated_session_database(_BASE_TEST_URL)
    conn.close.assert_awaited_once()  # still cleaned up the connection


def test_stale_sweep_only_drops_old_matching_session_databases() -> None:
    """Exercises the real sweep against a fake `pg_database` listing: a
    young same-base session database is left alone (might be a live
    concurrent session), an old same-base one is reclaimed, an old
    DIFFERENT-base one is never touched, and the bare base name itself
    is never a candidate at all."""
    now = int(time.time())
    old_same_base = f"dental_clinic_test_s{now - SESSION_DB_STALE_SECONDS - 10}_111_aaaaaaaa"
    young_same_base = f"dental_clinic_test_s{now - 10}_222_bbbbbbbb"
    old_other_base = f"dental_clinic_pytest_s{now - SESSION_DB_STALE_SECONDS - 10}_333_cccccccc"

    conn = AsyncMock()
    conn.fetch = AsyncMock(
        return_value=[
            {"datname": old_same_base},
            {"datname": young_same_base},
            {"datname": old_other_base},
            {"datname": "dental_clinic_test"},
        ]
    )
    conn.execute = AsyncMock()
    conn.close = AsyncMock()
    with patch.object(db_safety.asyncpg, "connect", AsyncMock(return_value=conn)):
        create_isolated_session_database(_BASE_TEST_URL)

    dropped = [c.args[0] for c in conn.execute.call_args_list if "DROP DATABASE" in c.args[0]]
    assert len(dropped) == 1
    assert old_same_base in dropped[0]


def test_drop_isolated_session_database_is_best_effort() -> None:
    """A failed cleanup must not raise — a failed teardown must not turn
    a green test run red; the next session's startup sweep reclaims it."""
    with patch.object(db_safety.asyncpg, "connect", AsyncMock(side_effect=OSError("gone"))):
        drop_isolated_session_database(_BASE_TEST_URL + "_s123_1_deadbeef")  # must not raise


def test_drop_isolated_session_database_drops_the_named_database() -> None:
    conn = AsyncMock()
    conn.execute = AsyncMock()
    conn.close = AsyncMock()
    with patch.object(db_safety.asyncpg, "connect", AsyncMock(return_value=conn)):
        drop_isolated_session_database(
            "postgresql+asyncpg://dental_test:pw@db_test:5432/dental_clinic_test_s1_1_aaaaaaaa"
        )
    drop_calls = [c.args[0] for c in conn.execute.call_args_list if "DROP DATABASE" in c.args[0]]
    assert len(drop_calls) == 1
    assert "dental_clinic_test_s1_1_aaaaaaaa" in drop_calls[0]
