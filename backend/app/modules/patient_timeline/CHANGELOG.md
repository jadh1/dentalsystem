# Changelog — patient_timeline module

## Unreleased

- fix(GitHub #23, DF-22/CL-02): the B15 outbox design (below) already
  made the *apply* sweep robust, but the *enqueue* commit in
  `events._record()` had no retry at all — a single transient failure
  there (pool exhaustion, a dropped connection, a momentary deadlock)
  meant the handler logged and returned with nothing durably written
  anywhere. The retry sweep (`process_outbox`) had no row to retrieve,
  because none was ever created — the timeline entry was permanently
  lost, with only a log line as evidence. `_record()` now retries the
  enqueue commit up to `_ENQUEUE_MAX_ATTEMPTS` (3) times, each attempt
  on a fresh session (the previous one may be poisoned after a
  rollback), with a short backoff between attempts; only after every
  attempt fails does it log and return, preserving the "the timeline
  must never fail the thing it is logging" contract. Two new tests
  (`test_patient_timeline_enqueue_retry.py`) confirmed to fail against
  the un-retried code (first simulated failure was fatal, no outbox row
  ever created) and pass with the fix: one single transient failure now
  recovers on the next attempt (exactly one outbox row, no duplicate);
  exhausting every attempt still returns cleanly with no half-written
  row left behind.

- feat(B15, Revised Phase 3): durable-dispatch outbox. Handlers now
  enqueue a `patient_timeline_outbox` row (migration `pt_0002`) instead
  of inserting directly; a scheduled sweep (`process_outbox`, every
  20s) applies pending rows with `FOR UPDATE SKIP LOCKED` + per-row
  commit (B15-dep.partial_failure) and an `ON CONFLICT DO NOTHING`
  idempotent apply keyed on the new `source_outbox_id` column
  (B15-dep.dup_delivery) — a crash-and-reclaim or manual re-apply of
  the same row can never create a duplicate entry. The migration's
  `downgrade()` refuses to run while pending rows exist
  (B15-dep.rollback). No handler body changed — only the shared
  `_record()` helper.

- fix(#723): the paginated list query now ends its `order_by` on the primary key. Rows that tied on the sort column (same date, name or timestamp) were cut from different orderings on each page, so some appeared twice and others on no page.

- docs(#707): CLAUDE.md claimed the routes mount at
  `/api/v1/patient-timeline/`; the loader mounts every module under its
  Python name, so the real prefix is `/api/v1/patient_timeline/`.

- feat(#657): owns the `patient_timeline` GDPR erasure coverage scope
  (`get_erasure_contributors()`). The feed is retained as the clinic's
  record of events (Art. 17(3)(b)) and nothing is redacted; the row only
  replaces one `gdpr` used to hardcode, so uninstalling the module now
  removes the claim with it.

- feat(i18n): the frontend layer's directional spacing, borders, text alignment and inset positioning now resolve against the document direction (physical→logical CSS utilities, Arabic RTL support).

- refactor(#309): the demo seed moved to the host seeds package (`app/seeds/patient_timeline_demo.py`) — the module deliberately declares only `patients`, and the seed's five cross-module imports had it on the isolation allowlist; all five entries drained.

- feat(#287): subscribes the generic notification.sent/notification.failed events (all channels) instead of the legacy email.* pair — WhatsApp outbound now shows on the timeline.

- i18n(#131/#275): demo-seed treatment names fall back to any non-empty
  catalog translation after `es→en→fr→pt→ta`.

- fix(#184): type-check clean — guard the IntersectionObserver entry before reading `isIntersecting`.
- docs(#183): handlers documented as own-session/payload-only — the timeline records what the payload carries and must never be able to fail the event it logs.
- i18n: add `pt` fallback to treatment name resolution in the demo
  timeline seed.

- feat(agents): expose `tools.py` — `get_patient_timeline` (READ)
  wrapping `TimelineService.get_timeline`. Returns structured event
  metadata only (type/category/title/timestamp); free-text description +
  event_data omitted so no un-redactable prose reaches the cloud LLM.
  Issue #81 P0 batch.

- perf(list): drop the ``select_from(query.subquery())`` count
  anti-pattern in ``TimelineService.get_timeline``; count now runs
  directly over the indexed ``(clinic_id, patient_id)`` filter.
- fix(isolation): ``PatientTimeline.patient`` no longer uses
  ``back_populates="timeline_entries"`` — that attribute was removed
  from the foundational ``patients`` module so it would stop pointing
  at this consumer. Relationship stays one-directional.
- Added per-module `CLAUDE.md` for AI-agent context (2026-04-27).

### Added (plan/budget workflow rework, 2026-04-29)

- Subscribed to 8 new cross-module events with snapshot payloads:
  `treatment_plan.{confirmed,closed,reactivated}` and
  `budget.{rejected,expired,renegotiated,viewed,reminder_sent}`. All
  rendered as Spanish-titled timeline entries; no upstream ORM imports.

## 0.1.0 — initial

- Unified activity log per patient.
- Subscribes to 22 events across the system.
- Append-only model with archive instead of delete.
