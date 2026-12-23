"""Structural regression guard: `treasury`'s settlement/posting fee events
stay event-driven, zero cross-module call into `expenses`, permanently
(financial architecture program, F6, Task 20).

Tasks 15 and 18 already publish `TREASURY_FEE_RECORDED`/`_ADJUSTED`/
`_REVERSED` correctly from their very first commit — this task adds no
new production behavior. Its only job is to make the "`treasury` never
calls into `expenses` directly for fee reporting" property a *permanent,
structural* guarantee rather than something that merely happens to be
true today and could regress silently in a future edit, the same class
of cross-module-dependency violation an earlier design review caught in
this plan's own history (before any of this code existed).

`treasury.manifest.depends == []` already makes this illegal at a whole-
module level — `tests/test_module_isolation.py`'s own generic guard scans
every file under `app/modules/treasury/` for any `app.modules.<other>`
import not declared in `depends`, and would already catch an `expenses`
import anywhere in this module, not just these two files. This test is a
narrower, explicitly-named companion to that generic guard, not a
replacement for it: it calls out *this specific* property by name (so a
future reader doesn't have to infer "fee events must stay payload-only"
from a generic cross-module rule), and keeps working as its own
independent check even if the generic guard's scope or implementation
ever changes.
"""

from __future__ import annotations

import ast
from pathlib import Path

import app.modules.treasury as _treasury_pkg

TREASURY_ROOT = Path(_treasury_pkg.__file__).resolve().parent


def _imports_expenses(file_path: Path) -> list[str]:
    """Every `app.modules.expenses` import statement in `file_path`,
    formatted for a readable failure message. Real AST parsing (not a
    regex) so a reformatted import or an unusual line-wrap can't hide
    one — and so a `# comment mentioning expenses` or a string literal
    never produces a false positive."""
    tree = ast.parse(file_path.read_text(), filename=str(file_path))
    offenders: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "app.modules.expenses" or alias.name.startswith(
                    "app.modules.expenses."
                ):
                    offenders.append(f"import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == "app.modules.expenses" or module.startswith("app.modules.expenses."):
                names = ", ".join(alias.name for alias in node.names)
                offenders.append(f"from {module} import {names}")
    return offenders


def test_settlement_module_never_imports_expenses() -> None:
    offenders = _imports_expenses(TREASURY_ROOT / "settlement.py")
    assert not offenders, (
        "treasury/settlement.py imports app.modules.expenses — settlement fee "
        "reporting (TREASURY_FEE_RECORDED/_ADJUSTED/_REVERSED) must stay payload-only "
        "and event-driven; the reportable Expense row is expenses' own job via its "
        "own subscriber, never a direct call from here. Found: " + "; ".join(offenders)
    )


def test_posting_module_never_imports_expenses() -> None:
    offenders = _imports_expenses(TREASURY_ROOT / "posting.py")
    assert not offenders, (
        "treasury/posting.py imports app.modules.expenses — this module has no "
        "legitimate reason to import expenses at all. Found: " + "; ".join(offenders)
    )
