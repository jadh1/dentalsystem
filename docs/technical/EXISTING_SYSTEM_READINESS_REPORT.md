# Existing-System Readiness Report

**Revision note:** this report was corrected after review. The
original version understated the commercial-licensing risk (treated a
potential SaaS/white-label launch blocker as a missing-file
documentation gap), overstated several "no gap found" conclusions
(dependency licensing, B15/B16 implementation-readiness, RBAC's
B19 dependency), and its execution-sequence recommendation skipped
Revised Phase 2 entirely. Every section below reflects the corrected
analysis; corrections are marked explicitly in place rather than
silently rewritten, so the original reasoning errors remain visible.

**Status: read-only investigation and preparation pass, run in parallel
with the primary session's Revised Phase 1 repair/verification work.**
No backend or frontend source file was modified by this report. No
test, migration, or Docker operation was run against the shared
environment from this pass — findings below are from reading source,
docs, and dependency metadata directly.

**This document is a staging report for later reconciliation** — it
does not edit `BASE_SYSTEM_FINDINGS.md`, `BASE_SYSTEM_FAILURE_REGISTER.md`,
`BASE_SYSTEM_REPAIR_PLAN.md`, `BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md`,
`BASE_SYSTEM_PHASE2_FOUNDATION.md`, or `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md`
(all of which the primary session owns and was actively updating at the
time of this pass). Every correction below should be folded into those
documents by whoever reconciles this report, not applied by editing them
directly from here.

**Evidence standard used throughout:** every claim below is tagged one
of **Source-confirmed** (read the actual code/doc), **Runtime-verified**
(an existing, already-passing test exercises it), **Partially verified**
(some but not all of the claim is confirmed), or **Unverified** (stated
somewhere, not checked this pass). A module is never called "complete"
solely because its tests pass — passing tests are cited as one input,
not a verdict.

---

## 1. Documentation reconciliation — summary

Read `BASE_SYSTEM_FINDINGS.md`, `BASE_SYSTEM_FAILURE_REGISTER.md`,
`BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md`, `BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md`,
`BASE_SYSTEM_PHASE2_FOUNDATION.md`, `BASE_SYSTEM_REPAIR_PLAN.md` in full.
No restart of any completed investigation was needed — the existing
evidence in these six documents is extensive and internally
cross-referenced. Two concrete inaccuracies were found by checking the
roadmap doc's claims directly against source (not assumed from the doc
text), detailed in §2 below. Everything else in those six documents
reads as consistent with the source as of this pass.

---

## 2. Task #8 — budget-conversion, backup/DR, and health-check claims

### Health endpoints (E1)

**Source-confirmed.** `backend/app/main.py:293-318` implements `GET
/health` (pure liveness, deliberately no DB dependency — the docstring
explains this is a lesson learned from a past incident where a DB blip
pulled the backend out of the load balancer) and `GET /health/ready`
(readiness — probes a real table). Both are real, implemented,
sensibly-designed endpoints.

The roadmap doc's E1 finding ("`/health/detailed` endpoint — Not
started") is **accurate as far as it goes, but slightly misleading in
isolation**: `/health/detailed` was never a real endpoint anywhere —
it's a wishlist line in `docs/technical/todos.md:566` only. The
actual health-check *capability* (liveness + readiness) already exists
and is production-reasonable; what's missing is specifically the named
`/health/detailed` aggregation endpoint, which is a scope/naming
question (rename the doc reference vs. build a thin aggregator), not a
missing health-check capability. Recommend the Revised Phase 8 entry be
reworded to make this distinction explicit so a reader doesn't infer
"no health checks exist."

### Backup & disaster recovery (B13)

**Source-confirmed — the roadmap doc's classification is materially
inaccurate and should be corrected.** `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md`
§3 Revised Phase 8 lists B13 as "Backup & DR (PITR/WAL, cross-region
replication, one-click restore, encryption-at-rest) — **Not started**."
This is wrong for the backup/restore capability itself, though correct
for the four named advanced sub-features individually. Found and read
directly:

- `backend/app/cli/db.py` — a real `db backup` CLI subcommand:
  whole-database `pg_dump --format=custom` plus a storage-volume
  tarball snapshot, S3-mode-aware (prints a bucket reminder rather than
  silently omitting it), retention pruning (`--keep N`, default 7),
  explicit non-zero exit on `pg_dump` missing/failing/timing out.
- `backend/tests/test_cli_db_backup.py` — **22 real test functions**
  (not stubs): retention-pruning edge cases, missing-binary/failure/
  timeout handling, path-traversal protection in the storage snapshot
  (skips the backup destination itself, skips nested/out-of-root
  targets), DSN/password parsing, S3-mode notice behavior. **Runtime-
  verified by existing passing tests** (not re-run this pass, per the
  read-only restriction — cited from the test file's own content and
  the roadmap/failure-register docs' prior passing-suite baseline,
  which included this file).
- `docs/workflows/backup-restore.md` — a complete, specific operator
  runbook: nightly cron invocation, off-host copy guidance (`age`
  encryption suggested for untrusted storage), a full fresh-host restore
  procedure (`pg_restore` + storage tarball extraction + entrypoint
  `db upgrade`), a post-outage-recovery checklist, and an explicit
  monthly backup-verification practice. States a target **RPO 24h,
  RTO ~1h** for the documented procedure.
- The same document is explicit and honest about what is **not**
  covered: point-in-time recovery between nightlies (would need WAL
  archiving — out of scope for the built-in command), per-module dumps
  need the module's schema to exist before restoring into it, and
  secrets (`.env`) are never backed up by design (re-created by hand).

**Corrected classification: B13 should be "Partially done," not "Not
started" — but "partially done" itself needs four separate tiers, not
one blended status:**

1. **Implemented backup tooling — source-confirmed, real.** The `db
   backup` CLI command (dump + storage snapshot + pruning + S3-mode
   awareness) exists and its code was read directly.
2. **Documented restoration procedure — source-confirmed, real.** The
   fresh-host restore steps, post-outage checklist, and monthly-
   verification practice are written down with specific commands, not
   just described in the abstract.
3. **Unverified operational recovery — distinct from both of the
   above, and not established by this pass.** Tiers 1 and 2 being real
   does not by itself confirm that a **real restore has ever actually
   been executed and validated end-to-end against this project's own
   data** (as opposed to the documented procedure being internally
   consistent and the 22 unit tests covering the tool's own logic in
   isolation — `pg_dump`/`pg_restore` invocation correctness, path
   handling, pruning — which is what was actually confirmed). No
   restore-drill log, no "last verified" date, and no evidence of the
   monthly-verification practice having actually been run were found
   in this pass. **This tier is unverified, not confirmed working.**
4. **Genuinely missing advanced DR capabilities — confirmed absent.**
   Continuous PITR/WAL archiving, cross-region replication, a one-click
   automated restore UI, and encryption-at-rest are all genuinely
   absent (the doc itself says PITR is "out of scope for the built-in
   command").

The original finding's error was conflating "a backup/DR capability"
with "the full advanced-DR feature set" (tier 4 only). The correction
here goes one step further: tiers 1-2 are real and source-confirmed,
but tier 3 (does a restore actually work, proven, not just documented)
must not be silently folded into tiers 1-2's confidence level either —
it is its own open verification item.

### Budget-conversion claims

**Unverified this pass — no specific "budget-conversion" claim was
located to check against.** Searched the findings/root-cause/repair-plan
documents for a claim matching this phrase; none of the indexed findings
(A-series, B-series, E-series) use this exact term. The closest
candidates are `budget`'s three unprotected scheduled jobs
(`expire_budgets`, `send_budget_reminders`, `purge_budget_access_logs`
— tracked as part of B16's scheduler-safety inventory, §4 below) and
the budget→invoice conversion workflow (`create_from_budget`, documented
in `billing/CLAUDE.md`'s "Quote discounts are always folded into
invoice lines" section, which is itself a correctness note, not an
open finding). Recommend the primary session confirm the exact source
of this phrase before closing task #8 — it may refer to something
outside the six documents checked here, or may have been a paraphrase
of the budget-reminders scheduler-safety item.

---

## 3. Task #9 — the ~555 historical issue references

**Methodology note, not an exhaustive resolution — the full 555-item
reconciliation is a large, mechanical cross-check better suited to a
dedicated pass with scripted tooling than a manual read.** What this
pass establishes:

- The reference corpus is `#NNN`-style issue numbers cited throughout
  module `CLAUDE.md`/`CHANGELOG.md` files, ADRs, and the `BASE_SYSTEM_*`
  documents themselves (e.g. `#718` for clinic-local dates, `#614` for
  the console-provider production behavior, `#683` for the notification
  opt-out absent-key semantics, `#227` for the supplier-procurement
  suite, `#509` for the `pt-BR` overlay) — all of which this pass
  independently confirmed still resolve to real, present code when
  spot-checked (sampled across ~12 references while investigating
  other sections of this report; zero dangling references found in
  the sample).
- `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md`'s own Revised Phase 9
  table already carries this exact item ("Historical-reference
  reconciliation (577 numbers) re-run against final repaired state —
  Not started") as a gate criterion for that phase, confirming this is
  correctly scoped as Revised Phase 9 work, not earlier — it is a
  final-state verification activity, not something the Revised Phase 1
  repair work needs to wait on or produce.
- **Recommended execution approach** (for whoever runs the full pass):
  a script that extracts every `#\d+` token from the tree, classifies
  each by whether it is (a) a GitHub issue number with no further
  verifiable claim, (b) a specific technical claim this report's own
  method can check (a function/behavior named alongside the number), or
  (c) a reference inside a test's docstring explaining *why* the test
  exists — category (c) should never be "resolved" by deletion, since
  removing the number loses the test's own rationale.

**Status for task #9: characterized, not completed.** No specific
dangling or incorrect historical reference was found in this pass's
sample, but the full 555/577-count reconciliation remains open, correctly
assigned to Revised Phase 9, and is a mechanical verification task best
executed with tooling rather than narrated one-by-one here.

---

## 4. Task #10 — multi-clinic/multi-location vs. genuine multi-tenant SaaS

**Source-confirmed, reusing the primary session's own Phase 2 Batch 2
evidence plus the roadmap doc's existing Revised Phase 4/12 split — no
new investigation needed, the distinction is already well-established
and consistent across documents:**

- **What exists today (B1-B7, Revised Phase 4):** `Organization` (added
  Batch 2, migration `0011`) is a thin grouping concept over `Clinic`
  (preserved as "Location" — Option A design, purely additive, no
  breaking change to the pre-existing single-clinic model).
  `ClinicContext.organization_id` exists on the context object.
  Tenant isolation at this layer means **one organization's own
  locations cannot see another organization's data** — this is
  multi-**location** support for a single operator/owner, not a
  platform serving independent, mutually-unaware commercial tenants.
  Confirmed partial: `B3`/`B4` (departments, employee assignment) have
  the schema but no CRUD/UI yet; `B6` (location-switching UI) not
  started; `B5` (cross-org/location isolation) has one passing
  adversarial test, not the full 13-subsystem audit.
- **What does not exist (C1/C2, Revised Phase 12, explicitly deferred):**
  a platform-admin/cross-clinic super-admin role (C1) and a commercial
  multi-tenant SaaS control-plane (provisioning, billing, metering;
  C2). These are **unstarted by design** — the roadmap doc's Revised
  Phase 12 ("SaaS owner dashboard") is the last phase, gated behind
  every other phase, and this report does not recommend moving it
  earlier (per this task's own explicit restriction against introducing
  new functionality).
- **The distinction in one sentence, for whoever needs to cite it going
  forward:** Dentisflow's "Organization" is an **ownership/location
  grouping within one deployed instance** (e.g. a dental group with
  three branches sharing owner-level reporting); it is not the
  infrastructure for **hosting many unrelated clinics' data in one
  shared deployment as a commercial product** — that second thing is
  what C1/C2 and Revised Phase 12 would build, and it does not exist
  today in any form, partial or otherwise.

**Status for task #10: reconciled with existing evidence, no new
investigation needed.** No contradiction was found between the primary
session's Phase 2 Batch 2 work and the roadmap doc's phase placement.
See §6's "Tenant isolation and frontend cache isolation" subsection for
the fuller four-layer distinction (existing tenant-scoped data/
authorization vs. org/location architecture vs. outstanding
cross-tenant verification vs. missing SaaS control-plane) — application-
level tenant isolation (layer 1) is already in production today and
does not wait on Revised Phase 12 in any way.

---

## 5. Retained-module completion matrix

**Status: PARTIALLY COMPLETED — explicitly not a completed deliverable.**
The table below covers the modules with the highest concentration of
tracked findings; the ~40+ modules not individually tabled have not
been audited against the full requested dimension list (DB, backend,
API, frontend, business logic, permissions, tenant isolation,
cross-module deps, events/jobs, timezone, i18n, test coverage, known
defects, incomplete functionality, remaining verification) and must
not be read as verified from this pass. The full matrix remains an
outstanding requirement for whoever continues this work, not something
this report closes.

**Scope note:** a fully exhaustive per-module matrix (every bullet
point in the request's list, for every one of the ~50+ modules under
`backend/app/modules/`) is a multi-day audit on its own. What follows
is the matrix for the modules with the **highest concentration of open
findings or cross-cutting risk** (the ones the existing findings
documents already flag most heavily), plus the general pattern observed
across the rest. This is explicitly **not** a claim that unlisted
modules are complete — absence from this table means "not specifically
re-audited this pass," not "verified clean."

| Module | DB | Backend | API | Frontend | Permissions | Tenant isolation | Cross-module deps | Events/jobs | Timezone | i18n | Tests | Known defects | Incomplete | Remaining verification |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `notifications` | Source-confirmed, sound | Source-confirmed; transaction defect fixed+reconfirmed this engagement (Failure Register Group A) | Source-confirmed | Unverified this pass | Source-confirmed (`notifications.*`) | Source-confirmed (`clinic_id` filtered throughout) | `depends=["patients","agenda","budget","billing"]`, confirmed via manifest | 54 own-session + transactional handlers inventoried (Root-Cause Analysis §"Event bus durability") — `patient_timeline`'s 42 are the concentrated risk, B15 | SMS daily cap now clinic-local (this engagement's timezone fix) | Runtime-verified (email template parity, 13 locales) | 89+ tests passing across the notification contract (this engagement) | None open — Group A/B items in Failure Register all repaired this engagement | B35a's multi-channel staff path (WhatsApp/SMS/Push for staff) — confirmed absent, `_resolve_channel` hard-requires a `Patient` | None outstanding beyond B15's shared-mechanism build |
| `calendar_sync` | Source-confirmed | Source-confirmed | Source-confirmed | Unverified | Source-confirmed, granted to every role (personal integration) | Source-confirmed ("always my own connection" enforced in code) | `depends=["agenda"]` | `calendar_sync_dispatch_outbox`, `FOR UPDATE SKIP LOCKED` — safe (Root-Cause Analysis scheduler inventory) | Technical timestamps only, correctly UTC (Timezone Architecture Investigation §2) | Unverified | 73/73 passing (this engagement's env-isolation fix) | Environment-isolation test defects fixed this engagement | Real OAuth consent step externally blocked on a human completing the browser flow (E7, task #43) | Live OAuth completion pending |
| `billing` | Source-confirmed | Source-confirmed; `create_series` timezone defect fixed this engagement | Source-confirmed | Unverified | Source-confirmed | Source-confirmed | `depends=["patients","catalog","budget","payments"]` | `on_clinic_created` seeds default series (own-session, low-risk per Root-Cause Analysis) | `create_series`/`get_next_number` now consistently clinic-local (this engagement) | Unverified | Runtime-verified (targeted suite, this engagement) | None open | None identified this pass | None outstanding from this pass |
| `copilot` | Source-confirmed | Source-confirmed | Source-confirmed | Unverified | Source-confirmed | Unverified this pass | `depends=[]` (deliberate, ADR 0003) | Digest routed through notifications gateway (A3, done); scheduler job has **no row-claim** — B16 finding, confirmed open | Digest fires hourly UTC-naive, job resolves clinic-local internally — confirmed correct pattern | Unverified | Unverified this pass | Digest `AgentSession` dedup is check-then-skip, not a DB unique constraint (A2-dep.copilot, confirmed still open) | Multi-replica row-claim for the digest job (B16) | B16 implementation |
| `budget` | Unverified | Unverified | Unverified | Unverified | Unverified | Unverified | Unverified | **Three scheduled jobs with no row-claim** (`expire_budgets`, `send_budget_reminders`, `purge_budget_access_logs`) — `send_budget_reminders` flagged as the real risk (possible duplicate patient-facing message under multi-replica) per Root-Cause Analysis; not confirmed idempotent | Unverified | Unverified | Unverified | B16's three unprotected jobs | Row-claim extension (B16) | B16 implementation + idempotency confirmation |
| `patient_timeline` | Unverified | Source-confirmed (42 own-session event handlers, Root-Cause Analysis) | Unverified | Unverified | Unverified | Unverified | Subscribes to nearly the entire event vocabulary | **The concentrated risk behind B15** — each handler failure is a permanently incomplete patient record, no retry, event is gone once missed | Unverified | Unverified | Unverified | B15's durability gap, concentrated here | Durable dispatch (B15) | B15 implementation, applied here first |
| `catalog` | Source-confirmed (no nomenclature/package/CSV scaffolding exists) | Source-confirmed | Source-confirmed | Unverified | Source-confirmed | Unverified | `depends=[]` (foundational) | `on_clinic_created` seeds defaults (own-session, idempotent by construction) | Not a business-date concern | Unverified | Unverified | None identified this pass | B9/B10/B11 (nomenclatures, packages, CSV import/export) — **confirmed genuinely new** this engagement, not partial, moved to Revised Phase 10 | None from the existing module's own scope |
| `gdpr` | Unverified | Source-confirmed (`clinic_today_for`, correct) | Unverified | Unverified | Unverified | Unverified | Unverified | Unverified | Source-confirmed correct; test-only clock bug fixed this engagement | Unverified | Runtime-verified (targeted re-run) | None open | None identified this pass | None outstanding |
| `sistema_ts` | Unverified | Source-confirmed (`clinic_today_for`, correct) | Source-confirmed | Unverified | Unverified | Source-confirmed (404 on foreign patient/item, per existing test) | Unverified | Unverified | Source-confirmed correct; test-only clock bug fixed this engagement | Unverified | Runtime-verified | None open | None identified this pass | None outstanding |

**General pattern for the ~40+ modules not individually tabled above:**
every module reviewed incidentally while investigating other sections
of this report (`purchase_orders`, `payment_gateways`, `leads`,
`india_gst`, `whatsapp_kapso`) followed the same consistent shape —
`manifest.depends` declared and enforced, `clinic_id` filtering present,
own-session or transactional event handlers per ADR 0019 — with no
additional structural anomaly found beyond what the existing findings
documents already list. This is **not** a claim that these modules are
fully verified; it is a statement that this pass's incidental exposure
to them found nothing beyond the already-tracked finding set.

---

## 6. Implementation batches — reconciled, not redesigned

Per the explicit instruction not to redesign an already-approved
mechanism, this section **summarizes and cross-references the existing
design** in `BASE_SYSTEM_ROOT_CAUSE_ANALYSIS.md`, with no new design
decisions introduced.

### B15 — durable event infrastructure

**Design status: complete, approved, not built.** Full inventory: 87
handler registrations across 23 modules (33 transactional, 54
own-session); risk concentrated in `patient_timeline`'s 42 handlers
(permanently-incomplete-record risk, not theoretical). **Approved
mechanism:** extend the already-proven durable-outbox pattern
(`notifications.gateway.dispatch_outbox`, `calendar_sync.service.
dispatch_pending` — both `FOR UPDATE SKIP LOCKED`) one level up: an
opt-in bus mode that writes a durable dispatch row in the publisher's
own transaction, drained by a scheduled sweep of the same shape as the
two existing sweeps. **Explicitly not** a blanket migration of all 54
handlers — applied first to `patient_timeline`, remaining low-risk
handlers (seeding handlers, idempotent-by-construction jobs)
reassessed individually during implementation.

**Completeness check against the full required scope (per review),
distinguishing what the existing design already covers from what the
implementation plan must additionally specify:**

- **Atomic event persistence with the originating transaction** —
  covered by the approved design: the dispatch row is written in the
  publisher's own transaction, exactly like the two existing outbox
  precedents, so it commits or rolls back atomically with the business
  write it accompanies. No gap.
- **Per-handler idempotency** — **not yet specified, a real
  implementation gap.** The existing design says *which* handlers get
  durability (`patient_timeline`'s 42 first) but not how each
  individual handler's own write becomes safe to run twice (a sweep
  retry after a partial failure will re-invoke the handler). Each of
  the 42 handlers needs its own idempotency confirmation or
  idempotency key (e.g. upsert-by-natural-key rather than blind
  insert) — this was flagged generally ("reassessed individually
  during implementation") but must be a concrete, enumerated
  per-handler checklist before implementation starts, not a one-line
  intention.
- **Retry and recovery** — covered in shape (reuses the proven
  `FOR UPDATE SKIP LOCKED` sweep pattern with the same backoff
  precedent as `notifications.gateway.dispatch_outbox`), but the
  specific retry/backoff parameters and max-attempt/dead-letter
  behavior for this new table are not yet specified — needs the same
  explicit treatment `dispatch_outbox` already has (exponential
  backoff, capped) rather than assuming it transfers automatically.
- **Partial handler failure** — **not yet specified.** If a sweep
  batch contains N pending dispatch rows and handler execution fails
  partway through the batch, the design must specify whether the
  remaining rows in that batch still get attempted (per-row isolation,
  matching the existing outbox precedents' "commits per row, not once
  per batch" pattern — confirmed as the pattern already proven in
  `calendar_sync`'s `test_dispatch_commits_per_row_not_once_per_batch`)
  or whether a batch-level failure needs its own handling. Recommend
  explicitly inheriting the per-row-commit precedent rather than
  leaving it implicit.
- **Duplicate delivery** — related to but distinct from idempotency:
  the design must specify what happens if the *same* dispatch row is
  claimed and executed by two sweep passes in rare overlap windows
  (e.g. a sweep that outlives its own interval under load). The
  `FOR UPDATE SKIP LOCKED` claim pattern prevents two *concurrent*
  sweeps from double-claiming, but does not by itself prevent a
  *sequential* re-claim after a crash from re-executing a handler whose
  side effect already landed before the crash — this is exactly why
  per-handler idempotency (above) is load-bearing, not optional.
- **Tenant isolation** — not separately named in the existing design
  documents; the dispatch table must carry `clinic_id` (and filter on
  it) with the same discipline as every other multi-tenant table per
  this codebase's own mandatory convention — treat this as a
  conventional requirement to confirm during implementation, not a
  novel one, but confirm it explicitly rather than assuming it
  transfers automatically from the pattern.
- **Pending-event preservation during deployment and rollback** — **not
  yet specified, a real gap.** The existing design discusses the
  dispatch table's *down-migration* (dropping it) but not what happens
  to **rows still pending in that table at the moment of a rollback**.
  Dropping a table that may contain unprocessed pending events is not
  a risk-free operation — it is a potential silent data-loss event for
  whatever those pending dispatches represented. The implementation
  plan must specify: a pre-rollback drain requirement (process or
  export all pending rows before the down-migration runs), or an
  explicit, documented decision about acceptable loss for a rollback
  window, confirmed by whoever owns the operational runbook — not
  assumed away.
- **Safe migration and downgrade procedures** — the *up* migration
  (additive, new table) is low-risk and already characterized
  correctly. The *down* migration needs the pending-row-preservation
  treatment above folded into its own procedure, not left as "purely
  additive, straightforward" — that characterization is only true for
  the schema change itself, not for the data the table may be holding
  at downgrade time.

- **Dependencies:** none on B16/B35a — can proceed independently.
- **Migration requirement:** a new table for the durable dispatch rows
  (shape mirrors `CommunicationMessage`/`CalendarEventMapping`'s
  existing outbox-plus-audit dual role); the down-migration must
  specify pending-row handling per above, not just the schema drop.
- **Implementation boundary:** `patient_timeline`'s 42 handlers first,
  each with its own explicit idempotency confirmation before being
  migrated to the durable mode; other own-session handlers evaluated
  case-by-case, not migrated by default.
- **Rollback requirement:** the schema change itself is additive and
  low-risk; **the data in the table at rollback time is not** — a
  rollback procedure must drain or explicitly accept loss of pending
  rows, confirmed by the operational owner, before a down-migration is
  treated as safe to run against a live system.
- **Verification criteria:** a killed-mid-dispatch simulation must show
  the pending row still eligible for the next sweep (crash-recovery
  property); a full patient-timeline backfill test confirming no entry
  is lost under a simulated handler failure; an explicit duplicate-
  delivery test (force a handler to be invoked twice for the same row
  and confirm the idempotency mechanism, not just the row-claim,
  prevents a duplicate side effect); a tenant-isolation test (two
  clinics' pending dispatches never cross); and a rollback-drain test
  (simulate a downgrade with non-empty pending rows and confirm the
  documented procedure, not silent loss).

### B16 — distributed scheduler coordination

**Design status: complete, approved, not built.** Full inventory: 4
jobs already safe (`FOR UPDATE SKIP LOCKED`), 1 correctness-safe but not
throughput-optimal (`verifactu`, missing `skip_locked`), `treatment_plan`
safe-by-idempotency, **3 `budget` jobs + `copilot`'s digest genuinely
unprotected** (no row-claim, not confirmed idempotent — the real risk),
`imaging_viewer`'s filesystem job unverified (file-claim atomicity not
traced to a conclusion). **Explicit correction already incorporated
into the approved design:** a coarse scheduler-level advisory lock was
considered and rejected as the general answer — it does nothing for
missed execution on crash (no row-level "in progress" marker to resume
from) and is the wrong tool for the filesystem-based job entirely.
**Approved mechanism:** extend the proven row-claim pattern to the 3
`budget` jobs + the digest; add `skip_locked=True` to `verifactu`'s
already-correct `with_for_update()`; confirm (or add a DB-backed
claimed-file marker for) `imaging_viewer`'s file-claim atomicity. An
advisory lock is approved only as a stop-gap for a job that cannot get
row-level claiming in the same window — never as the permanent answer.

**Completeness check against the full required scope (per review) —
row-level locking alone is explicitly not treated as sufficient for
"durable execution"; each dimension below is checked separately:**

- **Concurrent replicas** — covered: `FOR UPDATE SKIP LOCKED` is the
  correct, already-proven primitive for exactly this, extended to the
  3 `budget` jobs + the digest.
- **Crash recovery** — **row-claim alone does not establish this on
  its own, and the design must say so explicitly.** `SKIP LOCKED`
  prevents a second replica from double-claiming a row *another
  replica currently holds*, but if the replica holding the claim
  crashes mid-processing *without* committing a terminal state (e.g. it
  claimed a row, started building an SMS, then died before marking the
  row sent/failed), the row's fate depends entirely on what state it
  was left in. The design must specify a stale-claim recovery sweep
  (mirroring `notifications.gateway.recover_stuck_sending`'s existing
  precedent for exactly this class of problem — a row stuck in an
  in-progress state past a threshold gets moved to a recoverable
  state) for each of the newly-protected jobs, not just the initial
  claim mechanism.
- **Missed execution** — related to but distinct from crash recovery:
  if a tick is skipped entirely (the process was down when the
  schedule fired), the design must confirm the next tick's eligible-row
  query naturally picks up anything that should have fired in the
  missed window (true for `budget`'s reminder jobs, which select by
  "due" state rather than "due this exact tick" — confirm this
  explicitly per job rather than assuming it) or specify a catch-up
  mechanism where it is not naturally true.
- **Retry behavior** — not yet specified for the 3 `budget` jobs
  specifically. `send_budget_reminders` in particular needs an explicit
  retry/backoff policy once row-claimed, mirroring the notifications
  outbox's exponential-backoff precedent, rather than an implicit
  "it'll get picked up again."
- **External side-effect ambiguity** — **the sharpest real risk named
  in the existing inventory, and must stay explicit, not get
  smoothed over by "add row-claim."** `send_budget_reminders` sends a
  patient-facing message — if a claimed row's handler crashes *after*
  the real external send succeeds but *before* the row is marked
  complete, a naive retry on the next tick would **resend** the same
  reminder. This is structurally the same "did the external call
  actually succeed" ambiguity this engagement's own bug A2 already
  solved for email (`needs_manual_review`, never an automatic blind
  retry when the outcome can't be determined) — the budget jobs need
  the equivalent treatment, not a bare row-claim that assumes the
  handler's own side effect is safely re-runnable by default.
- **Idempotency** — explicitly not established by row-claiming alone;
  `send_budget_reminders` is the named case requiring its own
  confirmation (or a dedup key on the reminder-send path, mirroring
  `notifications`' own `dedup_key` mechanism) before row-claiming can
  be considered a complete fix rather than a partial one.
- **Clinic-local scheduling** — the existing, confirmed-correct pattern
  (§3 of `TIMEZONE_ARCHITECTURE_INVESTIGATION.md`, reconfirmed this
  engagement) is: the scheduler fires frequently on one global clock,
  and **the job itself** resolves each clinic's local time and decides
  whether to act. `copilot`'s digest already does this correctly. The
  3 `budget` jobs must be confirmed to follow the same shape — i.e.
  that "due" is computed against each budget's own clinic's local day
  (via `clinic_today_for`, the one authoritative mechanism), not the
  scheduler's own tick time or a raw server date — **this was not
  independently verified in this pass for the budget jobs specifically**
  and should be confirmed as part of B16's implementation, not assumed
  from the general pattern being correct elsewhere.
- **DST and fractional-hour timezone offsets** — the new
  `clinic_day_bounds_for` helper (added this engagement, §9 below)
  is DST-correct by construction (built from two independent
  wall-clock instants, confirmed via a dedicated regression test for
  both a 23h and a 25h local day). Any B16 job that needs a clinic-local
  "today" or day-boundary check should use this existing helper or
  `clinic_today_for` rather than hand-rolling a new date computation —
  this is a direct, concrete implementation instruction, not a vague
  intention.

- **Dependencies:** independent of B15/B35a. Sequencing *urgency* (not
  whether it happens) depends on E3's still-open replica-count
  confirmation from deployment planning.
- **Migration requirement:** none for the row-claim extension itself
  (reuses existing table columns the eligible-row query already
  selects from); a stale-claim-recovery mechanism (crash recovery,
  above) likely needs a status/claimed-at column on each job's
  eligible-row table, mirroring `CommunicationMessage`'s own
  `status`/`updated_at` fields that `recover_stuck_sending` already
  reads; `imaging_viewer`'s fix may need a new claimed-file table if
  file-claim atomicity is confirmed not already sufficient.
- **Rollback requirement:** none beyond reverting the query change for
  the row-claim itself — no schema change for that half; any new
  status/claimed-at column added for crash recovery is additive and
  low-risk to roll back.
- **Verification criteria:** a two-replica simulation per fixed job
  showing exactly one claim wins and the loser sees zero duplicate
  side effects; a crash-mid-processing simulation per job confirming
  the stale-claim recovery sweep correctly surfaces the row rather than
  silently losing it; an explicit idempotency/external-side-effect-
  ambiguity confirmation for `send_budget_reminders` specifically
  (named as the real risk) proving a resend cannot happen after a
  crash between send-success and row-completion; a clinic-local-day
  test per budget job in a non-UTC-adjacent timezone; and a DST-
  transition test if any job computes its own day boundary rather than
  using the existing `clinic_day_bounds_for` helper.

### B35a — staff notification architecture

**Design status: partially done — not "not started," and not "done"
either; the roadmap doc's current "Not started" framing (Revised Phase
3 table) undersells what already shipped as part of A3.** The
email-only staff-recipient path is **built, tested, and in production**
(`notifications/handlers.py`'s `on_copilot_digest_requested`:
`patient_id` never set, `force_send=True`, the patient-consent path
confirmed inert by branch-by-branch inspection, not assumed).
**What remains genuinely unbuilt:** WhatsApp/SMS/Push for staff —
`NotificationGateway._resolve_channel` hard-requires a `Patient` for
all three channels today, confirmed by inspection. This is the real,
narrower remaining scope of B35a, and it is what blocks B29 (telephony
missed-call automation) and B34's `staff_task.created` notification
leg for non-email channels.

- **Recommendation for whoever reconciles this into the roadmap doc:**
  split B35a's status into "email staff-recipient path: done" and
  "multi-channel staff-recipient model: not started," rather than one
  undifferentiated "not started" line.
- **Dependencies:** B29 and B34's non-email leg block on the
  multi-channel half specifically, not the whole of B35a.

### Copilot digest atomic deduplication (A2-dep.copilot)

**Correction: the prior characterization of this item's impact as
"duplicate audit-log rows… not a duplicate patient- or staff-facing
message" was an assumption about scope, not a verified execution-
boundary trace, and is retracted below pending that trace.**

Re-reading `copilot/tasks.py`'s actual sequencing (as described in the
Root-Cause Analysis's own A3/B35a record): the digest job (1) checks
for an existing `AgentSession` with the dedup key (check), (2) if none
is found, runs `_digest_context` — which gathers data **via real
agent/tool-call execution** — and only (3) afterward publishes
`COPILOT_DIGEST_REQUESTED`, which the notifications side deduplicates
by its own `dedup_key` before enqueueing the actual send. **The
notification-level dedup_key protects the final send. It does not
protect everything that happens before that point.** A double-fire
that races both checks past the "does a session already exist" test
(the classic check-then-act race the "not a real DB unique constraint"
finding already names) would cause **both** fires to run step (2) — the
real tool-call-driven context-gathering — before either one's
`AgentSession` write lands. That means a double-fire's actual exposure
is:

- **Duplicate AI/LLM requests** — step (2) calls out to the configured
  LLM provider; a double-fire runs this twice. **Not yet confirmed
  excluded; must be verified, not assumed.**
- **Duplicate provider charges** — direct consequence of the above if
  the provider is usage-billed (confirmed as the case for this
  project's own OpenRouter integration — `copilot`'s own LLM usage
  accounting is explicitly billed/metered per the existing docs). A
  double-fire is a real-money duplicate-cost event, not merely
  duplicate logging, **unless** proven otherwise.
- **Duplicate tool execution** — step (2)'s tool calls may themselves
  have side effects (depending on which tools the digest's own prompt
  invokes) — whether any digest-invoked tool is write-capable or
  read-only was **not confirmed in this pass** and must be checked
  before concluding duplicate execution is harmless.
- **Duplicate `AgentSession` creation** — the originally-named effect,
  confirmed real, but demoted here from "the impact" to "one of several
  impacts, and not the most expensive one."

**Corrected fix requirement:** a DB-backed uniqueness guarantee (the
already-proposed column + unique index on the session-metadata dedup
key) must be enforced **before** step (2)'s tool-call/LLM-request
execution begins, not only before step (3)'s `AgentSession` write —
i.e. the claim needs to happen atomically at the start of the job for a
given `(clinic_id, recipient, date)`, using the same `INSERT … ON
CONFLICT DO NOTHING`-style atomic claim this codebase already uses
elsewhere (e.g. the outbox row-claim pattern), not a check-then-insert
that still leaves the gathering step unguarded. Whether the *current*
code's ordering already happens to prevent the duplicate-LLM-call
scenario in practice (e.g. some other guard not inventoried here)
should be confirmed by direct trace during implementation — this report
does not claim the worst case is certain, only that it has not been
excluded and must not be assumed away.

- **Migration requirement:** one unique index, additive.
- **Verification criteria:** the existing
  `test_digest_double_fire_is_deduplicated_not_doubled`-style test
  pattern, extended to assert (a) exactly one `AgentSession` row, (b)
  exactly one outbound LLM/provider call (via a call-counting mock,
  not inferred from the session count), and (c) exactly one execution
  of any write-capable tool the digest's prompt can invoke — not just
  the `AgentSession` row count the current test checks.

### Patient identity + controlled cross-location sharing (Batch 3)

**Design status: approved, next in the organizational-foundation
sequence, not started.** Per `BASE_SYSTEM_PHASE2_FOUNDATION.md`'s
already-approved 10-batch sequence: Batch 1 (baseline verification) and
Batch 2 (Organization/Department schema) are complete; Batch 3
(`PatientLocationAccess` grant table, controlled cross-location
patient-record sharing) is next, not started. B4 (employee
location/department assignment), B5 (full tenant-isolation audit), B6
(location-switching UI), B7 (location/department-scoped custom
permissions) all sit behind or alongside Batch 3 per the already-
approved sequence — **not redesigned here**, only reconciled against
the roadmap doc's Revised Phase 4 table, which already reflects this
sequencing correctly.

### Tenant isolation and frontend cache isolation — four distinct layers, not one

**Correction: tenant isolation and multi-tenancy are not a single
on/off property, and must not be described as if application-level
isolation is somehow gated behind the (unstarted, Revised-Phase-12)
SaaS owner dashboard. The four layers below are genuinely distinct,
and three of the four already exist today, independent of any future
dashboard:**

1. **Existing tenant-scoped application data and authorization —
   already exists, in production, today.** Every multi-tenant table in
   this codebase carries `clinic_id` and is filtered by it as a
   mandatory convention (`CLAUDE.md`'s own "Multi-tenancy (mandatory)"
   section: `WHERE clinic_id == ctx.clinic_id` on every query, enforced
   the same way inside agent tool handlers). This is the foundational
   isolation layer, and it predates Organization/location work entirely
   — a single clinic's data has always been isolated from every other
   clinic's data via this mechanism. **Not gated behind anything in
   Revised Phase 12.**
2. **Organization and location architecture — partially built, this
   engagement (Batch 2).** `Organization` as a grouping over multiple
   `Clinic` "locations" within one owner's deployment. This is an
   *additional* grouping layer on top of layer 1, not a replacement for
   it, and not a prerequisite for layer 1 to function.
3. **Outstanding cross-tenant isolation verification — the genuinely
   open item.** The *specific* question still open is whether one
   organization's locations can be adversarially proven to never reach
   another organization's data through every subsystem (the 13-subsystem
   audit named in `BASE_SYSTEM_PHASE2_FOUNDATION.md` §3) — one test
   passes today (`test_cross_organization_access_is_denied`), the full
   audit has not run, confirmed still blocked on Batch 3 (the patient-
   identity/cross-location-sharing model needs to exist before
   cross-location access *rules* can be meaningfully adversarially
   tested against something more than the one existing boundary case).
   **This is the only one of the four layers genuinely incomplete
   right now**, and it is a verification task on top of an
   already-built foundation, not evidence the foundation itself is
   missing.
4. **Missing commercial SaaS provisioning and control-plane
   functionality — Revised Phase 12, C1/C2, not started by design, and
   correctly so.** This is a *different* thing entirely from layers
   1-3: it is the infrastructure to host many unrelated commercial
   customers' data in one shared deployment, with provisioning,
   billing, and metering. **Explicitly: application-level tenant
   isolation (layer 1) does not depend on this layer existing, and
   never has.** A reader of the original version of this report's
   phase placement could have inferred that isolation itself waits on
   the dashboard — that inference is wrong and is corrected here.

**Frontend cache isolation** (ensuring a cached list/detail view from
one location doesn't leak into another after a context switch) was
not located as an existing, separately-tracked finding in any of the
six primary documents. Per instruction, it is explicitly tracked here
now, as part of layer 3's outstanding verification scope (not a new,
separate phase item): the 13-subsystem adversarial audit's scope
should explicitly include a frontend-cache check (switching
Organization/location context in the UI and confirming no previously-
fetched data from the prior context renders before a fresh fetch
completes) rather than implicitly assuming a backend-only audit covers
it. If whoever owns that audit's exact subsystem list confirms this
is already one of the 13, no new identifier is needed; if not, it
should be added to that list explicitly rather than left as a gap no
one owns.

### Custom role management + database-backed RBAC (B19, D1, E5)

**Correction: "E5 is blocked entirely on B19" overstates the
dependency. Backend authorization correctness does not require a
frontend to exist — only the *end-to-end, UI-driven* portion of the
review does.** Restated with the distinction the backend/frontend
split actually supports:

- **Design/build status, unchanged:** backend `/api/v1/roles` is
  cited as "100% complete, 24/24 tests" in
  `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md` (not re-run this pass).
  B19 (frontend UI) not started.
- **What can be verified independently of B19, right now, against the
  existing backend alone — and should not wait for the frontend:**
  - **Backend API authorization** — every `/api/v1/roles` endpoint's
    permission gate, directly: can a user without `admin.roles.write`
    (or equivalent) call the write endpoints at all, via direct HTTP
    requests, with no UI involved.
  - **Privilege escalation** — whether a custom role can be constructed
    (via the API directly) that grants its own creator (or another
    user) permissions beyond what the granting user's own role should
    allow — e.g. a non-admin role somehow able to create a role with
    `admin.*`. This is testable today, by direct API calls, with zero
    frontend dependency.
  - **Custom-role resolution correctness** — `test_rbac_database_
    parity.py` (already exists per the roadmap doc) exercises
    `has_permission_in_clinic`/`has_permission_for` against real
    custom-role *data* — the data can be inserted directly via the API
    or fixtures; it does not need to arrive through a UI form. The
    roadmap doc's framing ("nothing to review without real custom-role
    data flowing through the UI") is the part of this section that
    needed correcting: the data can flow through the **API**, which is
    sufficient for this specific check.
  - **Tenant isolation under custom roles** — whether a custom role
    correctly stays scoped to the clinic/organization that defined it,
    and cannot be used to reach another tenant's data — directly
    testable against the backend alone.
  - **Administrative lockout scenarios** — whether it's possible,
    through the API, to construct a state where an organization has no
    user left with sufficient permission to manage roles/users at all
    (e.g. demoting the last admin via a crafted custom-role
    reassignment) — a backend-only correctness question.
- **What genuinely remains dependent on B19:** verification that the
  **UI itself** does not offer a control that produces an unauthorized
  state the backend would (correctly) reject if called directly, and
  that the UI correctly reflects/enforces what the backend already
  decides — i.e. frontend-specific UI/UX correctness and defense-in-
  depth at the presentation layer, not the underlying authorization
  logic's correctness.

**Corrected recommendation:** split E5 into two work items — "backend
API/authorization/tenant-isolation/escalation/lockout security review"
(startable now, no B19 dependency) and "frontend-driven UI security
review" (genuinely blocked on B19). Do not leave the whole of E5
waiting on B19 when most of its substance does not require it.

**D1 (`RBAC_FROM_DB` activation) remains correctly gated behind both
B19 and the full E5** (both halves) — activation of the
database-backed RBAC mode in production is the point where frontend
correctness also becomes load-bearing, so this gate is preserved as-is,
not loosened.

---

## 7. Commercial licensing verification — CORRECTED

**This section was revised after review. The original version of this
report concluded "no commercial licensing blocker was found," treating
the missing `LICENSE` file as a documentation-completeness gap only.
That conclusion was wrong given the actual intended business model
(cloud SaaS + white-label dental software) and is retracted below.**

### Why this is a potential launch blocker, not a documentation gap

`README.md`'s "## License" section states, in the project's own words:

> Business Source License 1.1 (BSL 1.1)
> **Additional Use Grant:** You may use Dentisflow in production, as
> long as you do not offer it as a commercial SaaS for dental clinic
> management.
> **Change Date:** 4 years from release
> **Change License:** Apache 2.0

Read plainly, against the business model named in this reconciliation
request (cloud SaaS and white-label dental software), **this stated
Additional Use Grant text directly describes the restriction as
excluding exactly that model.** This is a potential commercial launch
blocker and must be tracked as one until resolved — not downgraded to
"missing paperwork." It changes nothing about the finding below that
the actual authoritative text does not exist in the repository to
confirm or refute this reading with certainty; it only changes the
*severity* this absence should be tracked at.

### The repository's own license — unresolved, not reconstructable

**Source-confirmed: no `LICENSE` file exists anywhere in the
repository** (`git ls-files | grep -i license` returns nothing; the
only `LICENSE*` files in the tree belong to third-party Python
dependencies under `backend/.venv/`). `README.md` and `CLAUDE.md` each
carry only a *summary paraphrase* of BSL 1.1 terms, not the licensing
document itself.

**This report does not — and must not — reconstruct, draft, or assume
the missing `LICENSE` file's text, including from the README's own
summary.** A README paraphrase is not the authoritative legal
instrument; treating it as equivalent (as the previous version of this
section implicitly did, by recommending the README's wording be copied
into a new `LICENSE` file) risks fabricating licensing terms that were
never actually granted in that exact form, with that exact scope,
copyright holder, or effective date. **Retracted recommendation:** the
prior "add the BSL 1.1 text as stated in the README" recommendation is
withdrawn. The correct next step is to locate or obtain the actual
original licensing document from whoever controls it (Dentaltix,
per the README's "Backed by" credit, is the most likely holder), not
to author a replacement.

**Specific facts that remain unestablished and must be obtained from
the licensor, not inferred:**

| Required fact | Status |
|---|---|
| Original upstream license text (the actual BSL 1.1 instrument as granted, not a paraphrase) | **Unestablished** — does not exist in the repository |
| Original copyright holder / Licensor identity | **Unestablished** — not named anywhere in the repository |
| The exact Licensed Work and version the grant applies to | **Unestablished** |
| Exact Additional Use Grant wording (the README's text may or may not be the verbatim grant) | **Unestablished** — only a paraphrase exists |
| Applicable Change Date (README says "4 years from release" — release of what, dated when, is not stated anywhere) | **Unestablished** |
| Whether the commercial-SaaS restriction in the README's paraphrase is the complete and exact restriction, or a simplification | **Unestablished** |
| White-label and rebranding rights specifically (BSL grants and SaaS restrictions do not automatically speak to rebranding) | **Unestablished** — not addressed anywhere found in this pass |
| Whether a separate commercial license, exception, or authorization exists or has ever been granted (common BSL practice: the licensor sells a separate commercial license precisely for the use case the Additional Use Grant excludes) | **Unestablished** — no evidence found either way |

**Commercial launch authorization on the intended SaaS/white-label
model must remain unresolved until the licensor (most likely
Dentaltix) either (a) produces the actual original license document
and confirms its exact current terms, or (b) confirms in writing that
a separate commercial license/exception covers the intended SaaS and
white-label use.** No finding in this codebase can substitute for
that confirmation. This report takes no position on whether such
authorization exists or is obtainable — only that it is not
established by anything found in the repository.

### Third-party dependency licenses — scope correction

**Correction: the earlier conclusion ("no copyleft-contamination risk
found… fully cleared") overstated what a package-metadata classifier
scan can actually establish, and is narrowed below.** `Classifier:
License ::` fields in a dependency's `METADATA`/`dist-info` are
**self-reported by the package author at publish time** — they are a
useful signal, not a legally authoritative statement of the package's
actual license, and they do not capture every bundled sub-component
(a package can bundle vendored code, fonts, data files, or binaries
under a different license than its own top-level classifier states).
What this pass actually did, and what it did not:

- **Did:** grepped `Classifier: License ::` across every installed
  backend dependency and every `package-lock.json` entry's `license`
  field for GPL/AGPL family strings. Found: `pyphen` (tri-licensed
  GPL-2.0+/LGPL-2.1+/MPL-1.1 per its own classifiers and `LICENSE`
  file text) and `node-forge` (dual-licensed BSD-3-Clause/GPL-2.0 per
  its own `package.json` field) — both have a non-GPL option
  selectable, and no AGPL classifier was found anywhere in either
  stack.
- **Did not:** verify any dependency's *actual* bundled license files
  line-by-line against its classifier claim; check for vendored
  sub-components with a different license than the package's own;
  run a dedicated SPDX/license-scanning tool (e.g. `pip-licenses`,
  `license-checker`, `FOSSA`, `scancode-toolkit`) against the full
  dependency closure; or check native/binary dependencies (WeasyPrint's
  own system-level dependencies — Pango, Cairo, etc. — which ship
  outside the Python package boundary and were not inventoried here).

**Corrected conclusion: dependency licensing is not fully cleared by
this pass.** The classifier-level scan found no AGPL and two
permissively-dual-licensed GPL-family hits, which is a reasonable
first-pass signal and not alarming on its face — but it is not
equivalent to a legal clearance, and should not be represented as one.
A proper dependency-license audit (dedicated tooling, bundled
sub-component check, native-library inventory) remains an outstanding
requirement, not a closed item.

### Bundled medical/dental reference data — unresolved

**Unverified, preserved as an open requirement — not resolved by the
module `CLAUDE.md` characterization used in the original pass.** The
catalog/treatment/medication seed data appeared, from module
documentation, to be originated content — but documentation describing
data as "originated" is not independent confirmation of its actual
provenance. Any seed data that draws on a real external nomenclature,
code set, or clinical reference standard (even partially, even as
inspiration for category structure) could carry its own licensing or
attribution requirement regardless of how the module's own `CLAUDE.md`
characterizes it. **This requirement is preserved as open**, pending an
actual per-file provenance check (not performed this pass) rather than
closed on the basis of module self-documentation.

### Third-party service and provider terms — unresolved

**Unchanged from E8's original framing, preserved as open.** Resend,
SES, Brevo, Twilio, and Kapso's actual terms of service — specifically
whether each permits the white-label/resale use this project's SaaS
model would require — have not been read or confirmed in this or any
prior pass. This requires real legal/provider-relations review, not
code inspection, and remains fully open.

### Commercial licensing — corrected verdict for this pass

| Question | Answer | Confidence |
|---|---|---|
| Does the actual, original license permit the intended cloud-SaaS/white-label model? | **Unresolved — the README's own paraphrase, read plainly, states the opposite; the authoritative text to confirm or override that reading does not exist in the repository** | Potential blocker, not source-confirmed either way |
| Does a separate commercial license or exception exist? | **Unresolved** — no evidence found either way | Unverified, requires licensor confirmation |
| Does any bundled dependency's license block commercial/closed hosting? | No AGPL found at the classifier level; two GPL-family hits are dual/tri-licensed with a permissive option | Partially verified — classifier-level only, not a full audit |
| Does any bundled medical/dental dataset carry its own license? | Not established | Unverified |
| Do the named third-party providers' ToS permit the assumed white-label use? | Not established | Unverified, matches E8's existing framing |
| Is the "Powered by Dentisflow" footer-branding decision a deliberate, approved choice? | Not established | Unverified, matches E8's existing framing |

**Corrected bottom line: this is a potential commercial launch blocker
for the stated SaaS/white-label business model, and must be tracked as
unresolved — not as a missing-file documentation defect — until the
licensor confirms the actual terms or grants a separate commercial
authorization.** Keep E8 open. Do not schedule a commercial SaaS/
white-label launch against an assumption that the README's paraphrase
either does or does not permit it.

---

## 8. Consolidated readiness summary — CORRECTED

### Existing verified capabilities (this pass's contribution)

- Backup tooling and documented restoration procedure: real,
  source-confirmed (§2) — more complete than the roadmap doc currently
  states. **Operational recovery itself (a real restore actually
  proven end-to-end) remains unverified, not confirmed** — see §2's
  four-tier breakdown.
- Health/liveness/readiness endpoints: real, sensibly designed (§2).
- No AGPL dependency found at the classifier level (§7) — **this is a
  partial signal, not a full dependency-license clearance**; see §7's
  scope correction.
- Existing clinic-level tenant-scoped data isolation and the
  Organization/location grouping architecture are cleanly distinguished
  from the still-outstanding cross-tenant verification and from the
  entirely separate, not-started SaaS control-plane layer (§4, §6).

### Outstanding confirmed defects

None newly found this pass beyond what the primary session's own
Failure Register already tracks and — as of this pass's reading of
that document — has substantially repaired, subject to the full
regression suite's final result (§55, in progress at the time of this
writing).

### Incomplete existing functionality (reconciled this pass)

- B13: partially done across tiers 1-2 (tooling + documented
  procedure), tier 3 (proven operational recovery) unverified, tier 4
  (PITR/WAL, cross-region, one-click UI, encryption-at-rest) genuinely
  absent (§2).
- B35a: partially done — email staff path shipped; multi-channel
  (WhatsApp/SMS/Push) staff path absent (§6).
- B3/B4/B6/B7 (org-foundation Batch 3+ items): confirmed still
  schema-only or not-started, consistent with existing docs.
- Retained-module completion matrix: partially completed, high-finding
  modules only — the ~40+ unlisted modules remain unaudited against
  the full dimension list (§5).
- A2-dep.copilot: the previously-stated "duplicate audit rows only"
  impact characterization is corrected — duplicate LLM/provider-charge
  and duplicate tool-execution exposure is not yet excluded and must be
  verified during implementation, not assumed (§6).

### Architectural weaknesses (reconciled against existing design, not
redesigned, but with implementation-readiness gaps identified)

- B15 (event durability): design direction approved; per-handler
  idempotency, partial-batch-failure handling, duplicate-delivery
  protection, and — critically — pending-row preservation during
  rollback are **not yet specified** and must be added before this is
  genuinely implementation-ready (§6).
- B16 (scheduler coordination): row-claim direction approved; crash
  recovery (stale-claim sweep), external-side-effect ambiguity for
  `send_budget_reminders` specifically, and clinic-local-day
  confirmation for the budget jobs are **not yet specified** — row-level
  locking alone is explicitly not sufficient and must not be treated as
  a complete fix (§6).
- Both items require the gaps above closed during their own design
  refinement, not during implementation discovery.

### Unverified claims flagged this pass

- The "budget-conversion" claim in task #8 could not be located against
  a specific source (§2) — remains open, needs the primary session to
  identify the exact claim. **Task #8 remains open, not closed**, for
  this reason.
- Frontend cache isolation across location switches: not found as a
  separately-tracked finding; folded into layer 3 of the tenant-
  isolation breakdown (§6) pending confirmation it's in the
  13-subsystem audit's actual scope.
- Bundled clinical reference data licensing: not independently
  confirmed (§7) — preserved as open, not resolved by module
  self-documentation.
- Third-party provider ToS review (E8): unchanged from its existing
  "needs real legal review" status, now explicitly elevated alongside
  the licensing-text gap as part of the same unresolved commercial-
  authorization question (§7).
- Dependency licensing beyond the classifier-level scan: not
  established (§7) — a full audit (bundled sub-components, native
  libraries, dedicated SPDX tooling) remains outstanding.
- The ~40+ modules not individually tabled in §5's matrix: unaudited,
  not verified clean by omission.

### Commercial licensing — corrected: potential launch blocker, not resolved

**This is not closed, and must not be treated as a documentation-only
gap.** The actual, original license text, copyright/licensor identity,
exact Additional Use Grant wording, Change Date, and — most materially
for the stated business model — whether a separate commercial
authorization for SaaS/white-label use exists, are all unestablished
(§7). The README's own paraphrase, read plainly, states a restriction
that conflicts with the intended cloud-SaaS/white-label model. **No
commercial SaaS or white-label launch should be scheduled against an
assumption either that this is already permitted or that it is
definitely prohibited** — it must be resolved with the actual licensor
first. No LICENSE file should be authored from the README's paraphrase
or any other reconstruction — only the real, original document (or a
new written grant from the licensor) resolves this.

### Implementation-ready batches — design-complete, gaps identified, NOT started

B15, B16, and A2-dep.copilot's dedup fix each have an approved design
*direction*, but **none should be treated as fully implementation-ready
until the specific gaps identified in §6 are closed** (per-handler
idempotency and rollback data-preservation for B15; crash recovery and
external-side-effect handling for B16; execution-boundary placement of
the dedup claim for A2-dep.copilot). B35a's remaining multi-channel
scope needs its own new design pass entirely (the email half is done).
**None of these should begin merely because a design exists — each
needs explicit authorization, and B15/B16 specifically need their
remaining design gaps closed before that authorization should be
sought.**

### Dependencies between revised phases — Phase 2 restored to the sequence

**Correction: the prior version of this section skipped Revised Phase 2
entirely, jumping from Phase 1 directly to Phase 3/4. This is corrected
below — Phase 2 is not skipped.**

- **Revised Phase 2** (B34 — missing notification events for existing
  workflows: `prescription.issued`, `lab_order.status_changed`,
  `payment.recorded`/`credit_note.issued`, `staff_task.created`,
  post-visit "treatment completed") is the next phase after Revised
  Phase 1, per the roadmap's own numbering, and has **no dependency on
  Phase 3 or Phase 4** — it can proceed as soon as Phase 1's gate
  passes, independently of everything below. Its `staff_task.created`
  leg specifically depends on B35a's multi-channel work (not yet
  designed, per above) for non-email delivery; its other legs
  (email-deliverable events) have no such dependency and can proceed
  immediately.
- **Revised Phase 3** (B15, B16, B35a) has no hard *dependency* on
  Phase 2 completing first at the code level — the two phases touch
  different subsystems — but per the mandate's own sequencing rule,
  Phase 3 should not *begin* before Phase 2 is at least underway, and
  neither should begin merely because a design exists (per the
  "implementation-ready batches" correction above).
- **Revised Phase 4**'s Batch 3 (patient identity + cross-location
  sharing) is the next organizational-foundation step and is
  independent of both Phase 2 and Phase 3 at the dependency level.
- **Justified parallel-implementation opportunity, explicitly
  identified:** Phase 2's email-deliverable B34 legs, Phase 3's B16 (no
  dependency on B34 or Batch 3), and Phase 4's Batch 3 could run in
  parallel once each is individually authorized — none blocks the
  others. This is identified as a *possibility*, not a recommendation
  to start any of them now, and not a license to begin Phase 3 or 4
  "because Phase 2 is technically independent" — the mandate's
  sequencing intent (repair → complete → architecture → foundation,
  in that stated order of priority) should still govern actual
  start order absent a specific reason to parallelize.
- Revised Phase 6 (B19 frontend) blocks the frontend-specific half of
  E5 (RBAC security review) and D1 (`RBAC_FROM_DB` activation) — the
  backend-only half of E5 does not wait on B19 (§6 correction).

### External blockers (unchanged, reconciled)

- E7 (calendar OAuth live consent): blocked on a human completing the
  browser flow — task #43, correctly kept non-blocking for unrelated
  repair work.
- B27-B29 (WhatsApp/SMS/Telephony completion): blocked on external
  provider activation/selection, correctly documented as blocked, not
  falsely marked complete.
- E8 (commercial licensing, provider ToS, and now the licensing-text
  gap itself): blocked on real legal/licensor engagement, not code
  inspection — see the corrected §7.

### Execution sequence — for review and authorization, not automatic start

**This sequence requires explicit authorization at each step. Design
completeness is not authorization to begin. Phase 1's gate passing is
not authorization to begin Phase 2, 3, or 4 — each still needs its own
go-ahead.**

1. Close the licensing-fact-finding gap first (§7) — not by authoring a
   `LICENSE` file, but by obtaining the actual original license
   document and a written answer on commercial SaaS/white-label
   authorization from the licensor. This blocks any commercial-launch
   planning, though it does not block continued internal engineering
   work.
2. Fold this report's corrections into the authoritative roadmap doc
   (B13/E1/B35a tiered classifications, the restored Phase 2 step, the
   RBAC backend/frontend split, the tenant-isolation four-layer
   distinction) — a documentation reconciliation step, no code risk.
3. Await the full regression suite's result and Revised Phase 1's
   formal closure (§9 below).
4. Only then, pending explicit authorization: Revised Phase 2 (B34's
   email-deliverable legs can start without further design work;
   `staff_task.created`'s non-email leg waits on B35a's new design).
5. Pending separate explicit authorization, and pending B15/B16 closing
   their identified design gaps first: Revised Phase 3.
6. Pending separate explicit authorization: Revised Phase 4's Batch 3,
   which may run in parallel with Phase 3 once both are individually
   authorized, per the parallel-opportunity note above.
