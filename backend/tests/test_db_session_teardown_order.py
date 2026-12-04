"""Regression for #188: full-suite local deadlock.

``db_session``'s per-test engine dispose must run *before* whatever
destroys/recreates the schema next, not after. If it runs after, a
lingering own-session connection (patient_timeline & co., which use
``app.database.async_session_maker`` directly) can still hold locks that
block the destructive operation — the deadlock reported in #188.

Which operation that is depends on whether a schema template is
available (2026-12-04, measured ~17x faster than create_all/drop_all —
see conftest.py's ``pytest_collection_finish``): with one, ``db_session``
clones a fresh database from it via ``recreate_from_template_async``,
and that clone happens in the *next* test's setup, not this test's own
teardown — the destructive op genuinely moves. Without one (no reachable
Postgres at all; not this test environment, but kept working), it's the
original ``Base.metadata.drop_all`` within the same test's teardown.

This doesn't reproduce the deadlock itself (timing/protocol-dependent
across event loops, and per #188 doesn't reliably reproduce even in CI).
Instead it asserts the concrete, controllable invariant the fix
provides: ``engine.dispose()`` is called before whichever destructive
operation actually ran.
"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

import app.database as database_module
import tests.conftest as conftest_module

_ORDER: list[str] = []


@pytest.fixture(autouse=True)
def _spy_dispose_and_destructive_ops(monkeypatch):
    """Record call order of engine.dispose() and whichever of
    drop_all/recreate_from_template_async actually runs."""
    engine_cls = type(database_module.engine)
    real_dispose = engine_cls.dispose

    async def spy_dispose(self, *args, **kwargs):
        _ORDER.append("dispose")
        return await real_dispose(self, *args, **kwargs)

    monkeypatch.setattr(engine_cls, "dispose", spy_dispose)

    real_drop_all = database_module.Base.metadata.drop_all

    def spy_drop_all(bind, **kwargs):
        _ORDER.append("drop_all")
        return real_drop_all(bind, **kwargs)

    monkeypatch.setattr(database_module.Base.metadata, "drop_all", spy_drop_all)

    # Patched on `tests.conftest`, not `app.core.db_safety`: db_session
    # calls the bare name `recreate_from_template_async`, bound into
    # conftest's own namespace by its `from ... import` — patching the
    # source module wouldn't touch that already-bound reference.
    real_recreate = conftest_module.recreate_from_template_async

    async def spy_recreate(*args, **kwargs):
        _ORDER.append("recreate_from_template")
        return await real_recreate(*args, **kwargs)

    monkeypatch.setattr(conftest_module, "recreate_from_template_async", spy_recreate)


@pytest.mark.asyncio
async def test_a_uses_db_session(db_session: AsyncSession) -> None:
    """Just needs to go through one full db_session setup/teardown cycle."""
    assert db_session is not None


@pytest.mark.asyncio
async def test_b_uses_db_session_again(db_session: AsyncSession) -> None:
    """A second cycle — its own setup is what actually destroys/recreates
    the schema test_a's teardown left behind (whichever mechanism is
    active), since that destructive op lives in setup, not teardown,
    under the template path."""
    assert db_session is not None


@pytest.mark.asyncio
async def test_c_dispose_happened_before_the_destructive_op() -> None:
    """Runs after test_a and test_b's teardown/setup have fully completed
    (serial, no xdist).

    Pre-fix (either path): only the autouse ``_dispose_app_engine``
    fixture disposes the engine, and it's torn down *last* (LIFO) — so
    the destructive op is recorded before dispose and this fails.
    Post-fix: db_session disposes explicitly first.
    """
    assert "dispose" in _ORDER, "engine.dispose() was never called"

    destructive_indices = [
        i for i, m in enumerate(_ORDER) if m in ("drop_all", "recreate_from_template")
    ]
    # At least 2: test_a's own setup (cloning/creating fresh — nothing to
    # dispose yet, since nothing in this file ran before it; not a
    # meaningful comparison) and test_b's setup, which destroys/rebuilds
    # whatever test_a's body left behind — *that* one is what the
    # invariant is actually about.
    assert len(destructive_indices) >= 2, (
        "expected at least 2 destructive ops (test_a's initial setup + "
        f"test_b's cleanup of it), got order: {_ORDER}"
    )
    first_op, second_op = destructive_indices[0], destructive_indices[1]
    dispose_indices = [i for i, m in enumerate(_ORDER) if m == "dispose"]
    assert any(first_op < d < second_op for d in dispose_indices), (
        f"dispose must happen between test_a's destructive op and test_b's — got order: {_ORDER}"
    )
