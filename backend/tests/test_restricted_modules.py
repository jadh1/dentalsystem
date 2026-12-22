"""GitHub #208: the eight excluded/deferred modules can never be
activated through any path, regardless of ``force``, while their own
code/data/migrations/tests stay completely untouched.
"""

from __future__ import annotations

import pytest
from fastapi import APIRouter, FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.plugins.base import BaseModule
from app.core.plugins.loader import mount_modules, register_discovered
from app.core.plugins.registry import module_registry
from app.core.plugins.restricted import RESTRICTED_MODULES, is_restricted, restriction_reason
from app.core.plugins.service import ModuleOperationError, ModuleService


@pytest.mark.parametrize("name", sorted(RESTRICTED_MODULES))
@pytest.mark.asyncio
async def test_install_is_blocked_for_every_restricted_module(
    db_session: AsyncSession, name: str
) -> None:
    register_discovered()
    svc = ModuleService(db_session)
    await svc.reconcile_with_db()

    with pytest.raises(ModuleOperationError, match="excluded/deferred"):
        await svc.install(name)


@pytest.mark.parametrize("name", sorted(RESTRICTED_MODULES))
@pytest.mark.asyncio
async def test_force_does_not_bypass_the_restriction(db_session: AsyncSession, name: str) -> None:
    """Unlike the ``installable=False`` check, which ``force=True`` is
    allowed to override, this restriction has no bypass at all — "no
    administrator action... alone may bypass the policy."""
    register_discovered()
    svc = ModuleService(db_session)
    await svc.reconcile_with_db()

    with pytest.raises(ModuleOperationError, match="excluded/deferred"):
        await svc.install(name, force=True)


@pytest.mark.asyncio
async def test_install_blocked_for_a_restricted_module_schedules_nothing(
    db_session: AsyncSession,
) -> None:
    """A rejected install must never partially apply — no ModuleRecord
    row for the restricted module itself should be created or changed."""
    from sqlalchemy import select

    from app.core.plugins.db_models import ModuleRecord

    register_discovered()
    svc = ModuleService(db_session)
    await svc.reconcile_with_db()

    with pytest.raises(ModuleOperationError):
        await svc.install("razorpay", force=True)

    record = (
        await db_session.execute(select(ModuleRecord).where(ModuleRecord.name == "razorpay"))
    ).scalar_one_or_none()
    assert record is not None
    assert record.state == "uninstalled"


@pytest.mark.parametrize("name", sorted(RESTRICTED_MODULES))
def test_restriction_reason_is_a_real_sentence(name: str) -> None:
    reason = restriction_reason(name)
    assert reason is not None
    assert reason.startswith(("Excluded", "Deferred"))


def test_is_restricted_is_false_for_an_ordinary_module() -> None:
    assert is_restricted("patients") is False
    assert is_restricted("billing") is False


def test_no_other_module_declares_a_dependency_on_a_restricted_one() -> None:
    """GitHub #208: 'preserve unrelated modules' structural guard — fails
    the moment any future module adds ``depends`` on one of the eight,
    which this issue's own investigation confirmed is true today."""
    for module in register_discovered():
        if module.name in RESTRICTED_MODULES:
            continue
        offending = [dep for dep in module.dependencies if dep in RESTRICTED_MODULES]
        assert not offending, (
            f"{module.name} depends on restricted module(s) {offending} — "
            "this must be reviewed against the GitHub #208 policy before merging"
        )


def test_none_of_the_eight_are_auto_install() -> None:
    """A sanity check on the premise this policy's "no new orgs get them
    either" requirement relies on: none of the eight are auto-install,
    so a fresh organization never gets them even before this policy's
    own install-time guard runs."""
    discovered = {m.name: m for m in register_discovered()}
    for name in RESTRICTED_MODULES:
        module = discovered[name]
        assert module.get_manifest().auto_install is False, (
            f"{name} is auto_install=True — a fresh org would get it installed "
            "before the install-time restriction guard ever runs"
        )


class _FakeRestrictedProducer(BaseModule):
    """Simulates a restricted module for the mount-time test below,
    without touching any of the real eight's own registration."""

    manifest = {
        "name": "zz_fake_restricted_for_test",
        "version": "0.1.0",
        "depends": [],
        "auto_install": False,
        "removable": True,
    }

    def get_models(self) -> list:
        return []

    def get_router(self) -> APIRouter:
        return APIRouter()

    def get_tools(self) -> list:
        return []


def test_mount_never_activates_a_restricted_module_even_if_passed_explicitly(monkeypatch) -> None:
    """GitHub #208: mounting is name-based, not state-based — passing a
    restricted module to ``mount_modules`` directly (simulating an
    already-``installed`` DB row from before this policy existed) must
    still never activate it."""
    import app.core.plugins.restricted as restricted_mod

    monkeypatch.setitem(
        restricted_mod.RESTRICTED_MODULES, "zz_fake_restricted_for_test", "Test-only entry"
    )

    module = _FakeRestrictedProducer()
    module_registry.register(module)
    try:
        assert mount_modules(FastAPI(), [module]) == []
        assert not module_registry.is_active("zz_fake_restricted_for_test")
    finally:
        module_registry.unregister("zz_fake_restricted_for_test")
