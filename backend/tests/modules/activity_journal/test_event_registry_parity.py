"""Backend `_SUBSCRIBED` must exactly match the frontend's event-type list.

`useActivityJournal.ts::JOURNAL_EVENT_TYPES` drives the journal's filter
dropdown and is the only client-side record of "which event types exist
here" — it is a hand-maintained duplicate of this module's `_SUBSCRIBED`,
not a derived value, so nothing stops the two from drifting apart. That
already happened once: `_SUBSCRIBED` grew to include `document.generated`,
`prescription.issued`, `prescription.cancelled`, `staff_attendance.clocked`,
`treasury.transferred` and `treasury.corrected` while the frontend array
stayed at the older set, silently removing those six event types from the
filter options (the table still rendered rows for them — only the
dropdown was missing options).

This test reads the frontend source as text rather than importing it —
there is no Python/TypeScript bridge in this repo for that — the same
approach `test_frontend_api_paths.py` uses to check frontend API paths
against the backend route table.

Deriving the frontend's dropdown options *only* from the i18n translation
map (`journal.events.*` in en.json) would not catch this class of bug: a
label map can be perfectly internally consistent with the dropdown array
while both silently omit an event type the backend actually subscribes
to. Only a direct comparison against `_SUBSCRIBED` closes that gap.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.modules.activity_journal.__init__ import _SUBSCRIBED

REPO_ROOT = Path(__file__).resolve().parents[4]
COMPOSABLE = (
    REPO_ROOT
    / "backend"
    / "app"
    / "modules"
    / "activity_journal"
    / "frontend"
    / "composables"
    / "useActivityJournal.ts"
)


def _frontend_event_types() -> set[str]:
    text = COMPOSABLE.read_text(encoding="utf-8")
    match = re.search(
        r"JOURNAL_EVENT_TYPES\s*=\s*\[(.*?)\]\s*as const", text, re.DOTALL
    )
    assert match, f"could not locate JOURNAL_EVENT_TYPES array in {COMPOSABLE}"
    return set(re.findall(r"'([^']+)'", match.group(1)))


def test_frontend_event_list_matches_backend_subscription() -> None:
    backend = set(_SUBSCRIBED)
    frontend = _frontend_event_types()

    # A loader that silently matched nothing would pass this vacuously.
    assert len(backend) >= 20, f"backend _SUBSCRIBED looks wrong: {sorted(backend)}"
    assert len(frontend) >= 20, f"frontend JOURNAL_EVENT_TYPES looks wrong: {sorted(frontend)}"

    missing_from_frontend = sorted(backend - frontend)
    missing_from_backend = sorted(frontend - backend)

    problems = []
    if missing_from_frontend:
        problems.append(
            "backend subscribes to these but the frontend filter dropdown "
            f"does not list them: {missing_from_frontend} — add to "
            "JOURNAL_EVENT_TYPES in useActivityJournal.ts"
        )
    if missing_from_backend:
        problems.append(
            "frontend lists these but the backend no longer subscribes to "
            f"them: {missing_from_backend} — remove from "
            "JOURNAL_EVENT_TYPES in useActivityJournal.ts (or re-subscribe "
            "on the backend if that was unintentional)"
        )

    assert not problems, "\n".join(problems)
