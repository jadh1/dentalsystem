"""GitHub #147: every CORE_PERMISSIONS entry must be either actively
consumed somewhere, or explicitly marked reserved.

``test_route_permissions.py::test_every_route_permission_exists`` and
``test_rbac_database_parity.py`` both check that permissions referenced
*somewhere* actually exist in the catalog — neither checks the reverse:
that every catalog entry is referenced *somewhere*. ``agents.configure``
sat in ``CORE_PERMISSIONS`` (and its frontend mirror,
``frontend/app/config/permissions.ts``) with zero route gates, zero tool
declarations, and zero tests, silently assignable to a role as if it did
something. This test makes that state impossible to reintroduce by
accident: an unconsumed entry now fails CI unless it is named in
``RESERVED_CORE_PERMISSIONS`` below, with a comment explaining why.
"""

from __future__ import annotations

import ast
from pathlib import Path

from app.core.auth.permissions import CORE_PERMISSIONS
from tests.test_route_permissions import _route_permission_sites

APP_ROOT = Path(__file__).resolve().parents[1] / "app"

# GitHub #147: permissions declared in the catalog with no active
# consumer today, kept because a near-term use is already anticipated —
# never a silent gap. Remove an entry the moment it gains a real
# `require_permission(...)` gate or `Tool(permissions=[...])` declaration
# (the assertions below force exactly that: a now-consumed entry left in
# this set would no longer prove anything about "reserved, not active").
RESERVED_CORE_PERMISSIONS: frozenset[str] = frozenset(
    {
        # No route or agent tool gates on this today — `agents.manage`
        # covers the only existing write path (create_agent). Reserved
        # for a future split between "create/delete agent definitions"
        # (agents.manage) and "edit an existing agent's own configuration
        # — model, budget, tool allowlist — without create/delete rights"
        # (agents.configure), which does not exist as a distinct
        # operation in the agents router yet. Confirmed via direct grep
        # of the whole backend + frontend before being marked reserved
        # here, 2026-12-22 (GitHub #147) — not an assumption.
        "agents.configure",
    }
)


def _org_route_permission_sites() -> dict[str, list[str]]:
    """``{permission: ["path:line", ...]}`` for ``require_org_permission(...)``
    literal call sites (ADR 0048's organization-scoped sibling of
    ``require_permission`` — a separate dependency function
    ``_route_permission_sites`` doesn't scan for, since that helper is
    purpose-built for the clinic-scoped one only)."""
    sites: dict[str, list[str]] = {}
    for path in sorted(APP_ROOT.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and getattr(node.func, "id", "") == "require_org_permission"
                and node.args
            ):
                continue
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                rel = path.relative_to(APP_ROOT.parent)
                sites.setdefault(first.value, []).append(f"{rel}:{first.lineno}")
    return sites


def _platform_route_permission_sites() -> dict[str, list[str]]:
    """``{permission: ["path:line", ...]}`` for
    ``require_platform_permission(...)`` literal call sites — the
    platform-admin-scoped sibling of ``require_permission``/
    ``require_org_permission``."""
    sites: dict[str, list[str]] = {}
    for path in sorted(APP_ROOT.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and getattr(node.func, "id", "") == "require_platform_permission"
                and node.args
            ):
                continue
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                rel = path.relative_to(APP_ROOT.parent)
                sites.setdefault(first.value, []).append(f"{rel}:{first.lineno}")
    return sites


def _tool_permission_sites() -> dict[str, list[str]]:
    """``{permission: ["path:line", ...]}`` for ``Tool(permissions=[...])``
    literal declarations — the agent-tool equivalent of
    ``_route_permission_sites``'s route scan."""
    sites: dict[str, list[str]] = {}
    for path in sorted(APP_ROOT.rglob("tools.py")):
        if "__pycache__" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            perms_kwarg = next((kw for kw in node.keywords if kw.arg == "permissions"), None)
            if perms_kwarg is None or not isinstance(perms_kwarg.value, ast.List):
                continue
            rel = path.relative_to(APP_ROOT.parent)
            for element in perms_kwarg.value.elts:
                if isinstance(element, ast.Constant) and isinstance(element.value, str):
                    sites.setdefault(element.value, []).append(f"{rel}:{element.lineno}")
    return sites


def _all_consumed_core_permissions() -> set[str]:
    return (
        set(_route_permission_sites())
        | set(_org_route_permission_sites())
        | set(_platform_route_permission_sites())
        | set(_tool_permission_sites())
    )


def test_every_core_permission_is_either_consumed_or_explicitly_reserved() -> None:
    consumed = _all_consumed_core_permissions()

    unexplained = [
        perm
        for perm in CORE_PERMISSIONS
        if perm not in consumed and perm not in RESERVED_CORE_PERMISSIONS
    ]
    assert not unexplained, (
        "CORE_PERMISSIONS entries with no route/tool consumer and no "
        "RESERVED_CORE_PERMISSIONS entry (mark reserved with a reason, "
        f"or add the missing consumer): {unexplained}"
    )


def test_reserved_core_permissions_stay_honest() -> None:
    """A reserved entry that quietly gained a real consumer must be
    removed from the reserved list — otherwise this file's own docstring
    ("reserved, not active") would be actively false."""
    consumed = _all_consumed_core_permissions()

    now_active = sorted(RESERVED_CORE_PERMISSIONS & consumed)
    assert not now_active, (
        "these RESERVED_CORE_PERMISSIONS entries now have a real consumer "
        f"— remove them from the reserved set: {now_active}"
    )


def test_reserved_core_permissions_are_real_catalog_entries() -> None:
    """Catches a stale reserved entry for a permission that was renamed
    or removed from the catalog entirely."""
    unknown = sorted(RESERVED_CORE_PERMISSIONS - set(CORE_PERMISSIONS))
    assert not unknown, (
        f"RESERVED_CORE_PERMISSIONS names permissions not in CORE_PERMISSIONS: {unknown}"
    )
