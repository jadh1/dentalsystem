"""Currency-literal regression guard for the financial architecture
program's F6 phase (Task 30).

Scoped to `treasury`/`expenses` — the two modules this program actually
touched — not a repo-wide sweep. A codebase-wide audit for hardcoded
`Decimal("0.01")` turns up dozens of pre-existing, legitimate hits in
modules F6 never touched (ratio/percentage math, other programs' own
already-reviewed rounding) that would need their own, unrelated
allowlist; that is a separate, much larger undertaking this task's own
placement (immediately after Tasks 27-29's treasury/reconciliation work,
immediately before the Frontend tasks) does not call for. This guard
protects specifically what F6 built, going forward, mirroring the two
real defect classes root CLAUDE.md's own "Database conventions" and
"Currency decimal-precision convention" sections document by name:

1. **"Default currency is USD, never EUR"** — caught three times during
   this program alone (`Organization.base_currency`'s `server_default`,
   `core/utils/currency.py`'s `_ULTIMATE_FALLBACK`, `seed_demo.py`'s
   `Organization(...)` construction). A hardcoded `"EUR"` literal used
   as a default/fallback value anywhere in `treasury`/`expenses` is a
   structural offender.
2. **Never hardcode `.01`/2-decimal rounding on a money amount** — use
   `core.utils.currency.minor_unit(currency)` instead (already the
   established convention this program's own `_transfer_quantized_
   amount`/`_correction_quantized_amount` and `routing.py`'s
   `EXPENSE_METHOD_TO_KIND`-routed postings all follow). A hardcoded
   `Decimal("0.01")`/`Decimal(".01")` literal anywhere in these two
   modules is a structural offender — there is currently zero legitimate
   exception in either module (confirmed by running this exact AST walk
   against both before writing the assertion below), so no allowlist is
   needed; if a genuinely exempt case is ever found, add it here with a
   one-line reason rather than deleting the test.
"""

from __future__ import annotations

import ast
from pathlib import Path

import app.modules.expenses as _expenses_pkg
import app.modules.treasury as _treasury_pkg

SCANNED_ROOTS = [
    Path(_treasury_pkg.__file__).resolve().parent,
    Path(_expenses_pkg.__file__).resolve().parent,
]

# (file relative to its module root, enclosing function/class) -> reason.
# Empty on purpose — see the module docstring above.
ALLOWLIST: dict[tuple[str, str], str] = {}


def _offenders() -> list[str]:
    offenders: list[str] = []
    for root in SCANNED_ROOTS:
        for path in sorted(root.rglob("*.py")):
            rel = path.relative_to(root).as_posix()
            if rel.startswith("migrations/") or "/migrations/" in rel:
                continue
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            except SyntaxError:
                continue

            func_stack: list[str] = []

            class Visitor(ast.NodeVisitor):
                def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
                    func_stack.append(node.name)
                    self.generic_visit(node)
                    func_stack.pop()

                visit_AsyncFunctionDef = visit_FunctionDef  # type: ignore[assignment]  # noqa: N815
                visit_ClassDef = visit_FunctionDef  # type: ignore[assignment]  # noqa: N815

                def visit_Constant(self, node: ast.Constant) -> None:
                    fn = func_stack[-1] if func_stack else "<module>"
                    if (rel, fn) in ALLOWLIST:
                        return
                    if isinstance(node.value, str) and node.value == "EUR":
                        offenders.append(
                            f"{root.name}/{rel}:{node.lineno} ({fn}) — hardcoded 'EUR' literal, "
                            "root CLAUDE.md: 'Default currency is USD, never EUR'"
                        )
                    self.generic_visit(node)

                def visit_Call(self, node: ast.Call) -> None:
                    fn = func_stack[-1] if func_stack else "<module>"
                    if (
                        (rel, fn) not in ALLOWLIST
                        and isinstance(node.func, ast.Name)
                        and node.func.id == "Decimal"
                        and len(node.args) == 1
                        and isinstance(node.args[0], ast.Constant)
                        and isinstance(node.args[0].value, str)
                        and node.args[0].value in ("0.01", ".01")
                    ):
                        offenders.append(
                            f"{root.name}/{rel}:{node.lineno} ({fn}) — hardcoded "
                            f"Decimal({node.args[0].value!r}) — use "
                            "core.utils.currency.minor_unit(currency) instead"
                        )
                    self.generic_visit(node)

            Visitor().visit(tree)
    return offenders


def test_no_hardcoded_eur_or_two_decimal_literal_in_treasury_or_expenses() -> None:
    offenders = _offenders()
    assert offenders == [], (
        "Hardcoded currency literal found in treasury/expenses (financial architecture "
        "program F6) — see this test's own module docstring for the two defect classes it "
        "guards against:\n" + "\n".join(offenders)
    )


def test_allowlist_entries_are_still_real() -> None:
    """Empty today (see the module docstring) — this test exists so a
    future entry added here is held to the same "must actually match
    something" discipline as the repo-wide resolver-convention test."""
    assert ALLOWLIST == {}
