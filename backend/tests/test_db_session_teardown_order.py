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
and that clone happens in the *next* cycle's setup, not this cycle's own
teardown — the destructive op genuinely moves. Without one (no reachable
Postgres at all; not this test environment, but kept working), it's the
original ``Base.metadata.drop_all`` within the same cycle's teardown.

Deliberately one self-contained test, not two/three separate test
*functions* relying on running back-to-back in the same process: CI
shards by hashing each test's node ID independently
(``ci_shard.py``: ``sha256(nodeid) % shard_count``) — nothing keys two
different test functions to the same shard, so a cross-test-function
version of this check is only ever correct by chance. Confirmed the
hard way (2026-12-04): a two-function version worked until a rename
shifted the hash outcomes and split them across shards, leaving one
function to run alone with an empty ``_ORDER``. Driving
``db_session.__wrapped__`` (the undecorated async generator
``pytest_asyncio.fixture`` wraps) directly, twice, keeps both cycles in
one test — and therefore one shard, deterministically.

This doesn't reproduce the deadlock itself (timing/protocol-dependent
across event loops, and per #188 doesn't reliably reproduce even in CI).
Instead it asserts the concrete, controllable invariant the fix
provides: ``engine.dispose()`` is called before whichever destructive
operation actually ran.
"""

from __future__ import annotations

import contextlib

import pytest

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


async def _run_one_db_session_cycle() -> None:
    """Drive `db_session`'s setup → yield → teardown once, without going
    through pytest's fixture injection (which caches a function-scoped
    fixture's result for the lifetime of one test — calling it twice via
    `request.getfixturevalue` would return the same cached cycle, not
    two independent ones)."""
    gen = conftest_module.db_session.__wrapped__()
    await gen.__anext__()  # setup, then yields the session
    with contextlib.suppress(StopAsyncIteration):
        await gen.__anext__()  # resumes past yield, runs teardown


@pytest.mark.asyncio
async def test_dispose_happens_before_the_next_cycles_destructive_op() -> None:
    """Pre-fix: only the autouse ``_dispose_app_engine`` fixture disposes
    the engine, and it's torn down *last* (LIFO) relative to a normal
    fixture's own teardown — so the destructive op would be recorded
    before dispose and this fails. Post-fix: db_session disposes
    explicitly first, every cycle.
    """
    await _run_one_db_session_cycle()
    await _run_one_db_session_cycle()

    assert "dispose" in _ORDER, "engine.dispose() was never called"

    destructive_indices = [
        i for i, m in enumerate(_ORDER) if m in ("drop_all", "recreate_from_template")
    ]
    # At least 2: the first cycle's own setup (cloning/creating fresh —
    # nothing to dispose yet, since nothing ran before it; not a
    # meaningful comparison) and the second cycle's setup, which
    # destroys/rebuilds whatever the first cycle's body left behind —
    # *that* one is what the invariant is actually about.
    assert len(destructive_indices) >= 2, (
        "expected at least 2 destructive ops (first cycle's initial setup "
        f"+ second cycle's cleanup of it), got order: {_ORDER}"
    )
    first_op, second_op = destructive_indices[0], destructive_indices[1]
    dispose_indices = [i for i, m in enumerate(_ORDER) if m == "dispose"]
    assert any(first_op < d < second_op for d in dispose_indices), (
        f"dispose must happen between the first cycle's destructive op and the second's — "
        f"got order: {_ORDER}"
    )
