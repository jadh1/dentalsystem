"""SA-9: no module may activate a real agent without a deliberate review.

The approval-queue / guardrails machinery (``test_agents_guardrails.py``,
``test_agents_approval.py``) is mature and heavily tested — the gap
this closes is one level up: **zero concrete ``BaseAgent`` subclasses
are registered anywhere today** (confirmed via ``get_agents()`` on
every module, below), which is itself a deliberate, standing product
decision (Stage E, master ledger — "supervised-agent activation... zero
BaseAgent subclass ever runs in SUPERVISED mode"), not an accident of
nothing having been built yet.

This test is not a guess that it will stay that way — it is the
structural guard that makes a silent change to that decision
impossible: the moment any module's ``get_agents()`` starts returning
something, this test fails and forces a human to update it (and, by
extension, to have actually reviewed turning agent activation on) —
exactly the shape of ``test_migration_depends_on.py``'s
``LEGACY_WITHOUT_DEPENDS_ON`` allowlist, applied to activation instead
of migration ordering.
"""

from __future__ import annotations

from app.core.plugins.loader import register_discovered


def test_zero_modules_register_a_real_agent() -> None:
    offenders = {
        module.name: [agent.__name__ for agent in module.get_agents()]
        for module in register_discovered()
        if module.get_agents()
    }
    assert offenders == {}, (
        "One or more modules now register a real BaseAgent subclass — supervised-agent "
        "activation is a standing-deferred product decision (Stage E), not something a "
        "module change should flip as a side effect. If this is a deliberate, reviewed "
        "activation, update this test explicitly rather than letting it fail silently "
        f"elsewhere: {offenders}"
    )
