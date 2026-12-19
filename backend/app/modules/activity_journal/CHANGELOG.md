# Changelog — activity_journal module

## Unreleased

- fix(GitHub #82, DF-81): `appointment.updated` joins `_SUBSCRIBED` now that its one publish
  site always passes `db=db` (GitHub #70, DF-69). Before this, a confirmed working-hours override
  on a RESCHEDULE left no audit trail at all — only the original create (`appointment.scheduled`)
  was ever journaled, so a visit moved outside hours after booking had no record of who authorized
  it or why. `agenda.update_appointment`'s generic-edit payload also gained `changed_by` (it never
  carried an actor before) so the new journal entries are attributed, not just reasoned.
  `appointment.status_changed`/`cabinet_changed` stay excluded — not for a `db=` reason anymore,
  but because subscribing to the generic transition event would duplicate the entry the specific
  per-status events already record. Frontend: `appointment.updated` added to
  `JOURNAL_EVENT_TYPES` (en/fr/ar labels only — see this repo's i18n scope policy); the matching
  parity tests (backend `test_event_registry_parity.py`, frontend
  `useActivityJournal.test.ts`) updated for 33 entries and narrowed the "every locale has a
  label" check to en/fr/ar, since full-locale backfill isn't this project's translation policy.

- fix(date/time architecture program, SA-1): `journal/index.vue`'s `fmtWhen` still
  formatted its date half via `toLocaleDateString(locale.value)` (UI language) while
  already using `useOrgDateTime().formatTime` for the time half — re-pointed to
  `formatDateTime()` so both halves follow the organization's configured
  `date_format`/`time_format` consistently.

- feat(date/time architecture program): subscribe to
  `organization.settings_updated` so organization-level regional/timezone
  config changes are audited. This is the module's first org-scoped
  event — `clinic_id` is now nullable and a new nullable
  `organization_id` column was added (migration `ajr_0002`), with a
  `ck_activity_journal_scope` CHECK enforcing exactly one of the two is
  set per row. Frontend `JOURNAL_EVENT_TYPES` + all 12 locale files
  updated to match (`test_event_registry_parity.py` guards this).

- fix(#723): the paginated list query now ends its `order_by` on the primary key. Rows that tied on the sort column (same date, name or timestamp) were cut from different orderings on each page, so some appeared twice and others on no page.

- feat(i18n): Hindi (`hi`) locale for the module's frontend layer.

- feat(i18n): Telugu (`te`) locale for the module's frontend layer.
- Subscribe to `prescription.issued` / `prescription.cancelled` (the
  prescriptions module publishes both transactionally with `db=db`),
  so issue/cancel lifecycle lands in the journal.

- feat(#232): sidebar entry grouped under the Practice header (`nav.section` "practice").
- Subscribe to `document.generated` (the documents module publishes it
  transactionally with `db=db`), so generated PDFs land in the journal
  with the acting user (`created_by`) when known.

- feat(i18n): Arabic (ar) locale for the module's frontend layer.


## 0.1.0 — initial release

- Append-only journal of transactionally-published events (25 event
  types across agenda, budgets, billing/payments, patients, recalls,
  odontogram treatments, lab orders and treatment plans), with rows
  written inside publishers' transactions (ADR 0019).
- Read-only HTTP surface with event-type/patient/date filters and
  pagination; per-entry payload viewer on the frontend.
- Agent tool `search_activity` (`exposes_free_text=True`).
- Sidebar entry (`nav.journal`) gated on `activity_journal.read`.
- `auto_install=False`, `removable=True`, own Alembic branch
  (`activity_journal`), uninstall round-trip + tenant isolation +
  transactional-handler tests.
- Admin-only role permissions by default; clinics can widen from the
  module admin UI.
- Docs: technical overview/events/permissions pages, user manual en+es.
