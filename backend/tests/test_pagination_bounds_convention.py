"""Every ``page``/``limit`` query parameter must carry an upper bound.

GitHub #383/#384 (Schemathesis): ``page: int = Query(default=1, ge=1)`` was
copy-pasted across every module router (53 occurrences, confirmed via grep)
with no ``le=`` — a lower bound alone never stops a client from sending a
huge ``page``/``page_size`` combination. Two real endpoints
(``GET /gdpr/audit``, ``GET /lab_orders/``) crashed with a raw 500
(asyncpg DataError, "value out of int64 range") once the derived OFFSET
overflowed a bigint — not a theoretical gap, a reproduced one. The same
shape existed for ``limit`` on every ``medical_reference`` search endpoint,
missing ``ge=`` entirely, so a negative value reached Postgres as
``InvalidRowCountInLimitClauseError: LIMIT must not be negative``.

Structural guard, same spirit as ``test_tenant_scope_convention.py``: walks
every ``router.py`` under ``app/`` for a FastAPI ``Query(...)`` default on a
parameter literally named ``page`` or ``limit`` and asserts both ``ge=`` and
``le=`` keywords are present. A new unbounded pagination parameter fails
this test immediately instead of waiting for a fuzzer (or a real client) to
find the overflow.
"""

from __future__ import annotations

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"

_BOUNDED_NAMES = {"page", "limit"}


def _query_default_kwargs(node: ast.arg, default: ast.expr) -> dict[str, ast.expr] | None:
    """Return the keyword map of a ``Query(...)`` call, or None if the
    default isn't a ``Query(...)`` call at all (e.g. a plain literal)."""
    if not (isinstance(default, ast.Call) and isinstance(default.func, ast.Name)):
        return None
    if default.func.id != "Query":
        return None
    return {kw.arg: kw.value for kw in default.keywords if kw.arg is not None}


def _iter_pagination_params() -> list[tuple[str, str, bool, bool]]:
    """(relpath, param_name, has_ge, has_le) for every page/limit Query param."""
    found: list[tuple[str, str, bool, bool]] = []
    for path in sorted(APP.rglob("router.py")):
        relpath = str(path.relative_to(APP))
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=relpath)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            args = node.args
            all_args = args.posonlyargs + args.args
            defaults = [None] * (len(all_args) - len(args.defaults)) + list(args.defaults)
            for arg, default in zip(all_args, defaults):
                if arg.arg not in _BOUNDED_NAMES or default is None:
                    continue
                kwargs = _query_default_kwargs(arg, default)
                if kwargs is None:
                    continue
                found.append((relpath, arg.arg, "ge" in kwargs, "le" in kwargs))
    return found


def test_every_page_and_limit_query_param_is_bounded_both_ways():
    offenders = [
        (relpath, name)
        for relpath, name, has_ge, has_le in _iter_pagination_params()
        if not (has_ge and has_le)
    ]
    assert offenders == [], (
        "Every page/limit Query(...) parameter needs both ge= and le= "
        f"(GitHub #383/#384) - missing on: {offenders}"
    )


def test_the_scan_itself_actually_finds_known_bounded_params():
    # Guards against the AST walk silently finding nothing (e.g. a
    # rglob/parsing regression) and the test above vacuously passing.
    found = _iter_pagination_params()
    assert len(found) >= 50, f"expected ~53 page/limit params, found {len(found)}"
