"""Shared live-schema-vs-models drift comparison.

Factored out of ``tests/test_alembic_model_parity.py`` (CI repair
#203/#204/#384, database-migration-integrity item) so the exact same
column-level comparison — not a re-derived, potentially-diverging copy of
it — backs both that CI-only check (always against a *freshly migrated*
scratch database) and ``python -m app.cli db check-drift`` (meant to run
against whatever persistent database ``DATABASE_URL`` currently points
at, including a long-lived dev database that can accumulate out-of-band
drift between ``alembic_version``'s stamped revision and the schema it
actually carries — the exact failure mode found in the ``notifications``
module's ``notif_0024``/``notif_0026`` investigation: a migration's DDL
had been applied to the shared dev database without its own version
stamp ever committing, so every later ``alembic upgrade`` silently
refused to proceed past it with a cryptic ``DuplicateColumnError``, and
nothing surfaced *why* until this was traced by hand. The CI-only parity
test can never catch this class of drift by construction — it always
starts from an empty scratch database, which has no out-of-band state to
drift from in the first place.

**Scope: columns and tables, not indexes** — see
``test_alembic_model_parity.py``'s own module docstring for why index/
constraint-spelling differences are excluded; the same reasoning applies
here unchanged.
"""

from __future__ import annotations

import importlib
import pkgutil

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy.ext.asyncio import AsyncConnection

import app.modules as modules_pkg
from app.database import Base

COLUMN_LEVEL = frozenset(
    {"add_table", "remove_table", "add_column", "remove_column", "modify_type", "modify_nullable"}
)

# Deliberate, documented model/schema disagreements — not drift to fix.
# Kept in lockstep with test_alembic_model_parity.py's own ALLOWED set by
# virtue of both importing this one copy; do not fork a second list.
ALLOWED: frozenset[tuple[str, str, str]] = frozenset(
    {
        ("modify_nullable", "clinics", "organization_id"),
    }
)


def app_tables() -> set[str]:
    """Import every model and return the tables **the app** declares."""
    modules = [importlib.import_module("app.core.auth.models")]
    for name in sorted(mod.name for mod in pkgutil.iter_modules(modules_pkg.__path__)):
        try:
            modules.append(importlib.import_module(f"app.modules.{name}.models"))
        except ModuleNotFoundError:
            continue

    owned: set[str] = set()
    for mapper in Base.registry.mappers:
        cls = mapper.class_
        if cls.__module__.startswith("app."):
            owned.add(cls.__table__.name)
    return owned


def _table_of(entry: object) -> str | None:
    """Table name an entry is about, whatever shape alembic reported it in."""
    if isinstance(entry, list):
        return _table_of(entry[0]) if entry else None
    if not isinstance(entry, tuple) or not entry:
        return None
    for item in entry[1:]:
        if isinstance(item, str):
            return item
        name = getattr(item, "name", None)
        table = getattr(item, "table", None)
        if table is not None:
            return getattr(table, "name", None)
        if isinstance(name, str):
            return name
    return None


def _kind(entry: object) -> str:
    """Diff entries are either a tuple or a list of tuples (per-column)."""
    if isinstance(entry, list):
        return _kind(entry[0]) if entry else "empty"
    if isinstance(entry, tuple) and entry and isinstance(entry[0], str):
        return entry[0]
    return "unknown"


def _is_allowed(entry: object) -> bool:
    if isinstance(entry, list):
        return bool(entry) and all(_is_allowed(e) for e in entry)
    if not isinstance(entry, tuple) or len(entry) < 4:
        return False
    kind, _schema, table, column = entry[0], entry[1], entry[2], entry[3]
    return (kind, table, column) in ALLOWED


async def compare_live_connection(conn: AsyncConnection) -> list[object]:
    """Raw ``compare_metadata`` diff entries between ``conn``'s actual
    schema and ``Base.metadata`` — no column/table filtering applied."""
    return await conn.run_sync(
        lambda sync_conn: compare_metadata(MigrationContext.configure(sync_conn), Base.metadata)
    )


def column_level_drift(diffs: list[object], owned_tables: set[str]) -> list[object]:
    """Filter raw diffs down to real, actionable column/table-level drift
    on tables this app owns, excluding the documented exemptions."""
    return [
        entry
        for entry in diffs
        if _kind(entry) in COLUMN_LEVEL
        and _table_of(entry) in owned_tables
        and not _is_allowed(entry)
    ]


def format_drift(drift: list[object]) -> str:
    return "\n".join(f"  {_kind(entry)}: {entry}" for entry in drift)
