# Patient timeline module

Unified per-patient activity log. The **firehose subscriber** — listens
to ~29 handler functions (42 `EventType` mappings) across the system to
build a single chronological feed via a durable-dispatch outbox (B15).

## Public API

Routes mounted at `/api/v1/patient_timeline/`.

## Dependencies

`manifest.depends = ["patients"]`. Despite consuming events from many
modules, the only **hard** dependency is `patients` (the entity it
indexes). Other event sources are runtime-optional — when a producing
module is uninstalled, this module simply stops receiving its events.

## Permissions

`patient_timeline.read`.

## Tools exposed

Agent tool in `tools.py` (wraps `TimelineService`, no logic duplicated).

| Tool | Category | Wraps | Permission |
|---|---|---|---|
| `get_patient_timeline` | READ | `TimelineService.get_timeline` | `patient_timeline.read` |

Returns structured event metadata only (type/category/title/timestamp);
the free-text `description` + `event_data` are omitted so no
un-redactable prose reaches the cloud LLM.

## Events emitted

None.

## Events consumed

22 events: appointment lifecycle, budget lifecycle, invoice lifecycle,
treatment_plan lifecycle, odontogram, documents, email, medical
updates. See `docs/events-catalog.md` for the full list.

## Lifecycle

- `removable=False` today, but a strong candidate for `removable=True`
  in the future — the module is purely a derived view.

## Gotchas

- **GDPR erasure: the feed is retained, never rewritten.**
  `erasure.PatientTimelineErasureContributor` is pulled by `gdpr` inside
  the erasure transaction (ADR 0038, #657) and writes nothing: it owns the
  `patient_timeline` coverage scope and reports `retained` under
  Art. 17(3)(b). `title`/`description`/`event_data` are free-form, so all
  three erasure categories are declared. Don't add a redaction pass here
  without a decision on the record — the feed's value is that it is
  append-only.

- **Append-only.** Timeline entries are never edited or deleted, only
  archived. Reactions to delete events log a "removed" entry rather
  than deleting the original.
- **The enqueue commit itself retries, the apply sweep always did
  (GitHub #23, DF-22/CL-02, closed 2026-12-18).** B15's outbox design
  below made `process_outbox` (the *apply* step) robust against a
  poisoned row, but originally gave the *enqueue* commit in `_record()`
  zero retries — one transient failure there (pool exhaustion, a
  dropped connection, a deadlock) meant nothing was ever durably
  written, so the apply sweep had no row to retrieve and the event was
  gone for good. `_record()` now retries the enqueue commit up to
  `_ENQUEUE_MAX_ATTEMPTS` (3), each attempt on a **fresh**
  `async_session_maker()` session — reusing the same session after a
  rollback is unsafe, the same lesson the identity-map gotchas
  elsewhere in this codebase reach for a different reason. Only after
  every attempt fails does it log and return — still never raises into
  the publisher.
- **Durable dispatch (B15).** Handlers no longer insert into
  `patient_timeline` directly — `_record()` (`events.py`) enqueues a
  `patient_timeline_outbox` row (fast, own-session, same reliability
  contract as before: the timeline must not be able to fail the thing
  it's logging) and returns. A scheduled sweep (`TimelineService
  .process_outbox`, every 20s) applies pending rows: `FOR UPDATE SKIP
  LOCKED` + **per-row commit** (B15-dep.partial_failure — one poisoned
  row never blocks the rest of the batch), and `patient_timeline
  .source_outbox_id` + its partial unique index make re-applying the
  same outbox row (a crash-and-reclaim, or a manual re-run) a no-op
  (`ON CONFLICT DO NOTHING`) rather than a duplicate row
  (B15-dep.dup_delivery) — no per-event `(event_type, source_id)` dedup
  key needed. The outbox migration's `downgrade()` refuses to drop
  pending rows silently (B15-dep.rollback) — see `pt_0002`'s own
  docstring for the drain procedure.
  A crash between claiming a row (`FOR UPDATE SKIP LOCKED`) and
  committing it just releases the lock on rollback — the row stays
  `pending` for the next tick, no separate stale-claim recovery sweep
  needed (same reasoning this phase's B16 budget-job fix used).
- **The per-handler idempotency audit still matters for a different
  reason than dedup.** A per-handler audit (Phase 1 reconciliation,
  `RECONCILIATION_PROGRESS_LEDGER.md` §6.26) classified every handler
  as once-ever/repeatable/ambiguous — `on_medical_updated` most
  severely (every medical update for a patient shares one `source_id`,
  so a naive `(event_type, source_id)` constraint would allow at most
  one update, ever). That classification is why B15's durable dispatch
  deliberately does **not** add any such blanket constraint — the
  outbox-row-id-keyed idempotency above is universal and doesn't need
  one. Read that audit before changing how a specific handler's
  `source_id` is chosen.
- **No upstream coupling.** Don't import any of the producing modules'
  services. The whole point of this module is that it's loosely
  coupled to everyone.

## Related ADRs

- `docs/adr/0001-modular-plugin-architecture.md`
- `docs/adr/0003-event-bus-over-direct-imports.md` — the canonical
  example of the event bus paying off.

## CHANGELOG

See `./CHANGELOG.md`.
