"""Clinic-timezone helpers for appointment datetime semantics (issue #161).

Contract: naive datetimes entering the module are **clinic-local wall-clock**
(the receptionist books "11:00" in the clinic's timezone, whatever the
browser). Aware datetimes are instants and pass through. Everything is
persisted as UTC; API responses serialize ``start_time``/``end_time`` back
in the clinic timezone so wall-clock consumers (calendar grid) and instant
consumers (``new Date()`` on the dashboard) both read correctly.

2026-12-08: the actual timezone-resolution logic (``safe_zone``,
``get_clinic_tz``, ``as_utc``) now lives in ``app.core.utils.dates`` — the
one authoritative resolver that knows about ``Organization.timezone``
inheritance (``Clinic.timezone`` alone is no longer the whole story).
Re-exported here under their original names so every existing caller
(``agenda/service.py``, ``agenda/kanban_service.py``,
``notifications/tasks.py``) keeps working unchanged — there is only one
real implementation now, this module just keeps its old public names.
"""

from __future__ import annotations

from app.core.utils.dates import as_utc
from app.core.utils.dates import clinic_zone as safe_zone
from app.core.utils.dates import clinic_zone_for as get_clinic_tz

__all__ = ["as_utc", "get_clinic_tz", "safe_zone"]
