"""Every read of ``.timezone`` on a Clinic/Organization-shaped object must
go through the one authoritative resolver in ``core/utils/dates.py``.

Repo-wide structural guard, same spirit and shape as
``test_tenant_scope_convention.py``: before the date/time architecture
program (2026-12-08), nine separate call sites each reimplemented their
own "``Clinic.timezone`` with some fallback" logic — three different
fallback values across them (``Europe/Madrid``, ``UTC``, and a few with
none at all) — because nothing stopped a new consumer from reading the
column directly instead of resolving it. That root cause (no single
place forced the choice) is exactly what this test exists to close: a
plain ``.timezone`` attribute read on anything beside the resolver
itself is now a structural offender unless explicitly allowlisted below
with the reason it is genuinely exempt.

This was built by walking every ``ast.Attribute`` node in ``app/`` named
``timezone`` after the program's consolidation (Task 4) and tracing each
of the ~20 hits individually — one of them,
``modules/billing/router.py``'s invoice-issue endpoint, turned out to be
a real leftover direct read this audit itself caught and fixed (see the
module's CHANGELOG). The rest are the entries below.

A new offender appearing here either:

1. Is a genuine new bypass — call ``effective_timezone(clinic)`` /
   ``effective_clinic_timezone(db, clinic_id)`` / ``clinic_zone_for`` /
   ``clinic_today_for`` / ``clinic_day_bounds_for`` instead (whichever
   fits the call site — see ``core/utils/dates.py``), don't allowlist it.
2. Is legitimately exempt (same shapes as below) — add it with a
   one-line reason, don't delete the test.
"""

import ast
import re
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"

# Files allowed to contain a raw-SQL reference to the clinics/organizations
# timezone column outside the resolver — see
# `test_no_raw_sql_bypasses_the_resolver` below. Empty on purpose: the one
# real offender found by independent review (copilot/events.py's
# `_end_of_local_day`, a raw ``text("SELECT timezone FROM clinics ...")``
# invisible to the AST-based check above) was fixed, not allowlisted.
RAW_SQL_ALLOWLIST: set[str] = set()

_RAW_SQL_TIMEZONE_RE = re.compile(
    r"select\b[^;'\"]*\btimezone\b[^;'\"]*\bfrom\s+(clinics|organizations)\b", re.IGNORECASE
)

# (file relative to app/, enclosing function name) -> why this is exempt.
ALLOWLIST: dict[tuple[str, str], str] = {
    # -- the resolver itself --
    ("core/utils/dates.py", "effective_timezone"): "this is the authoritative resolver",
    ("core/utils/dates.py", "effective_clinic_timezone"): "this is the authoritative resolver",
    # -- the authoritative write/read paths for the two raw columns --
    (
        "core/auth/router.py",
        "update_clinic_metadata",
    ): "the sanctioned write path for Clinic.timezone's optional override itself (set/clear)",
    (
        "core/auth/router_organizations.py",
        "get_organization_regional_settings",
    ): "reads Organization.timezone directly — this endpoint IS the authoritative source being exposed, not a consumer",
    (
        "core/auth/router_organizations.py",
        "update_organization_regional_settings",
    ): "the sanctioned write/read path for Organization.timezone itself",
    # -- the ClinicMetadataResponse model_validator computing the
    #    override/inherited flags: the one place allowed to see the raw
    #    column next to the resolved value --
    (
        "core/auth/schemas.py",
        "_resolve_effective_timezone_and_currency",
    ): "computes timezone_override/timezone_inherited from the raw column — needs both the raw and resolved value by design (renamed 2026-12-16 when the sibling currency_override/currency_inherited resolution was added to the same validator)",
    # -- a brand-new clinic's own initial value at onboarding, before any
    #    organization/inheritance exists to resolve --
    (
        "core/auth/router.py",
        "setup",
    ): "country-preset default for a brand-new clinic being created, not a read of an existing Clinic/Organization's effective timezone",
    # -- bulk per-clinic background jobs: the same COALESCE formula as
    #    effective_clinic_timezone(), written inline because a single
    #    async per-row resolver call for N clinics would be N round
    #    trips instead of one query (see the in-code comment at each) --
    (
        "modules/budget/tasks.py",
        "_list_clinics_with_settings",
    ): "bulk COALESCE(Clinic.timezone, Organization.timezone, 'UTC') mirroring the resolver for one multi-clinic query, not a bypass",
    (
        "modules/treatment_plan/tasks.py",
        "auto_close_expired_plans",
    ): "bulk COALESCE(Clinic.timezone, Organization.timezone, 'UTC') mirroring the resolver for one multi-clinic query, not a bypass",
    # -- calendar_sync's outbound event timezone label: a separate,
    #    always-"UTC"-default dataclass field, never wired to any
    #    Clinic/Organization value (pre-existing, outside this
    #    program's scope — the actual instant is anchored by the
    #    explicit UTC offset on start_time/end_time regardless) --
    (
        "modules/calendar_sync/adapters/google.py",
        "_event_body",
    ): "CalendarEventData.timezone always defaults to 'UTC' and is never resolved from Clinic/Organization — cosmetic label only",
    (
        "modules/calendar_sync/adapters/outlook.py",
        "_event_body",
    ): "CalendarEventData.timezone always defaults to 'UTC' and is never resolved from Clinic/Organization — cosmetic label only",
}


def _timezone_attribute_reads() -> dict[tuple[str, str], list[int]]:
    """Every (file-relative-to-app, enclosing function) that contains a
    ``.timezone`` attribute read, mapped to its line numbers."""
    hits: dict[tuple[str, str], list[int]] = {}
    for path in sorted(APP.rglob("*.py")):
        rel = path.relative_to(APP).as_posix()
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

            def visit_Attribute(self, node: ast.Attribute) -> None:
                if node.attr == "timezone":
                    fn = func_stack[-1] if func_stack else "<module>"
                    hits.setdefault((rel, fn), []).append(node.lineno)
                self.generic_visit(node)

        Visitor().visit(tree)
    return hits


def test_every_timezone_attribute_read_is_allowlisted_or_routes_through_the_resolver() -> None:
    hits = _timezone_attribute_reads()
    offenders = [
        f"{rel}:{lineno} ({fn})"
        for (rel, fn), linenos in hits.items()
        if (rel, fn) not in ALLOWLIST
        for lineno in linenos
    ]
    assert offenders == [], (
        "Direct `.timezone` attribute read outside the authoritative resolver "
        "(`app/core/utils/dates.py`) and not in the explicit ALLOWLIST — call "
        "`effective_timezone()` / `effective_clinic_timezone()` / "
        "`clinic_zone_for()` / `clinic_today_for()` / `clinic_day_bounds_for()` "
        "instead, or add it to ALLOWLIST with a reason if it's genuinely "
        "exempt:\n" + "\n".join(offenders)
    )


def test_allowlist_entries_are_still_real_matches() -> None:
    """Guards against the allowlist going stale (a line gets edited/removed
    and the entry silently stops matching anything, masking a future real
    offender with the same function name elsewhere)."""
    stale = sorted(set(ALLOWLIST) - set(_timezone_attribute_reads()))
    assert stale == [], f"ALLOWLIST entries no longer match any `.timezone` read: {stale}"


def test_no_raw_sql_bypasses_the_resolver() -> None:
    """The AST check above only sees Python ``.timezone`` attribute
    reads — a raw SQL string naming the column (``text("SELECT timezone
    FROM clinics ...")``) is invisible to it. That is exactly how one
    real offender (``copilot/events.py::_end_of_local_day``) survived
    the program's own consolidation until an independent review caught
    it. This scans raw file text instead of the AST, so it catches that
    shape too."""
    offenders = []
    for path in sorted(APP.rglob("*.py")):
        rel = path.relative_to(APP).as_posix()
        if rel.startswith("migrations/") or "/migrations/" in rel:
            continue
        if rel == "core/utils/dates.py" or rel in RAW_SQL_ALLOWLIST:
            continue
        text = path.read_text(encoding="utf-8")
        for match in _RAW_SQL_TIMEZONE_RE.finditer(text):
            lineno = text.count("\n", 0, match.start()) + 1
            offenders.append(f"{rel}:{lineno}")
    assert offenders == [], (
        "Raw SQL selecting the clinics/organizations timezone column "
        "outside the resolver — use `clinic_zone_for(db, clinic_id)` / "
        "`effective_clinic_timezone(db, clinic_id)` instead, or add the "
        "file to RAW_SQL_ALLOWLIST with a reason if it's genuinely exempt:\n" + "\n".join(offenders)
    )
