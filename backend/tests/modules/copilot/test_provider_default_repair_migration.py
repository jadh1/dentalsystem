"""cop_0008 — repairs clinics orphaned by the old COPILOT_PROVIDER_DEFAULT.

The migration itself only ever runs through ``alembic``/``app.cli db
upgrade`` against a real deployment (this repo's test suite creates its
schema via ``Base.metadata.create_all``, not Alembic — same as every other
module here). What's actually under test is the update statement the
migration applies, executed here against a real connection to the disposable
test database so the predicate is proven against Postgres, not just read.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.modules.copilot.migrations.versions import cop_0008_provider_default_repair as migration
from app.modules.copilot.migrations.versions.cop_0008_provider_default_repair import (
    repair_statement,
)
from app.modules.copilot.models import CopilotSettings

_OPENROUTER_MODEL = "meta-llama/llama-3.3-70b-instruct"


async def _make_clinic(db_session: AsyncSession) -> Clinic:
    clinic = Clinic(
        id=uuid4(),
        name="Repair Target",
        tax_id=f"B{uuid4().hex[:8]}",
        address={"street": "Vieja", "city": "Madrid"},
        settings={"slot_duration_min": 15},
    )
    db_session.add(clinic)
    await db_session.flush()
    return clinic


async def _make_settings(
    db_session: AsyncSession, clinic: Clinic, *, provider: str, api_key_encrypted: str | None
) -> CopilotSettings:
    from datetime import UTC, datetime

    row = CopilotSettings(
        clinic_id=clinic.id,
        provider=provider,
        model="placeholder-model",
        api_key_encrypted=api_key_encrypted,
        period_start=datetime.now(UTC).date().replace(day=1),
    )
    db_session.add(row)
    await db_session.flush()
    return row


@pytest.mark.asyncio
async def test_orphaned_openai_clinic_with_no_own_key_is_moved_to_openrouter(
    db_session: AsyncSession,
) -> None:
    clinic = await _make_clinic(db_session)
    await _make_settings(db_session, clinic, provider="openai", api_key_encrypted=None)
    await db_session.commit()

    await db_session.execute(repair_statement(_OPENROUTER_MODEL))
    await db_session.commit()

    row = await db_session.get(CopilotSettings, clinic.id)
    assert row.provider == "openrouter"
    assert row.model == _OPENROUTER_MODEL


@pytest.mark.asyncio
async def test_clinic_with_its_own_key_is_never_touched(db_session: AsyncSession) -> None:
    clinic = await _make_clinic(db_session)
    await _make_settings(db_session, clinic, provider="openai", api_key_encrypted="encrypted-blob")
    await db_session.commit()

    await db_session.execute(repair_statement(_OPENROUTER_MODEL))
    await db_session.commit()

    row = await db_session.get(CopilotSettings, clinic.id)
    assert row.provider == "openai"
    assert row.model == "placeholder-model"


@pytest.mark.asyncio
async def test_clinic_already_on_a_different_provider_is_never_touched(
    db_session: AsyncSession,
) -> None:
    clinic = await _make_clinic(db_session)
    await _make_settings(db_session, clinic, provider="anthropic", api_key_encrypted=None)
    await db_session.commit()

    await db_session.execute(repair_statement(_OPENROUTER_MODEL))
    await db_session.commit()

    row = await db_session.get(CopilotSettings, clinic.id)
    assert row.provider == "anthropic"


@pytest.mark.asyncio
async def test_clinic_already_on_openrouter_is_left_alone(db_session: AsyncSession) -> None:
    clinic = await _make_clinic(db_session)
    await _make_settings(db_session, clinic, provider="openrouter", api_key_encrypted=None)
    await db_session.commit()

    await db_session.execute(repair_statement(_OPENROUTER_MODEL))
    await db_session.commit()

    row = await db_session.get(CopilotSettings, clinic.id)
    assert row.provider == "openrouter"
    assert row.model == "placeholder-model"  # untouched, not stomped with the OpenRouter default


def test_upgrade_skips_entirely_when_deployment_has_its_own_working_openai_key(
    monkeypatch,
) -> None:
    """An "openai" clinic on a deployment that actually configured
    OPENAI_API_KEY is working, not orphaned — the repair must not touch it."""
    monkeypatch.setattr(
        migration.op,
        "get_bind",
        lambda: (_ for _ in ()).throw(
            AssertionError("must not touch the DB when OPENAI_API_KEY is configured")
        ),
    )
    from app.config import settings as app_settings

    monkeypatch.setattr(app_settings, "OPENAI_API_KEY", "sk-real-openai-key")

    migration.upgrade()  # must return before ever calling op.get_bind()


def test_upgrade_runs_the_repair_when_no_openai_key_is_configured(monkeypatch) -> None:
    calls: list[object] = []

    class _FakeConn:
        def execute(self, stmt):
            calls.append(stmt)

    monkeypatch.setattr(migration.op, "get_bind", lambda: _FakeConn())
    from app.config import settings as app_settings

    monkeypatch.setattr(app_settings, "OPENAI_API_KEY", "")

    migration.upgrade()

    assert len(calls) == 1
