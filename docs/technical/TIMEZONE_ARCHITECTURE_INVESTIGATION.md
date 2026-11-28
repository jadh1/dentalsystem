# Organization/Clinic Timezone Architecture — Investigation Report

Status: **investigation only. No repair implemented.** Per the explicit
instruction, this document establishes what exists and what's actually
defective before any timezone-related code changes — including the
two already-registered "UTC-midnight" test failures, which are
reinvestigated here against production semantics, not assumed to be
test-only.

---

## 1. Existing implementation — what's actually there

### 1.1 Who owns the timezone: location (`Clinic`), not `Organization`

`backend/app/core/auth/models.py:105-109` — `Clinic.timezone` is an
IANA id (`String(64)`, `server_default="Europe/Madrid"`), with its own
comment: **"Single source of truth for any module that needs
local-time semantics."** `Organization` (added in Phase 2 Batch 2) has
no timezone field of its own — by design, not omission: Option A kept
`Clinic` as the physical *location*, and a location is exactly the
right granularity for timezone, since a single `Organization` can span
multiple locations in different timezones (a multi-branch org with
clinics in Madrid and Beirut has one business entity, two real local
clocks). **An organization-level timezone would be actively wrong**
for that case — it's confirmed, not just assumed, that per-location is
the correct existing design, and nothing here recommends changing it.

Selected at setup time from the client-supplied country (`core/auth/
router.py:196-197`, `country_presets.py`) or an explicit value;
editable per-clinic afterward (`router.py:1106-1107`).

### 1.2 The shared, authoritative mechanism already exists

`backend/app/core/utils/dates.py` (4 functions, read in full):
`clinic_zone(timezone)` → `ZoneInfo` (UTC-safe fallback on an invalid/
missing id), `clinic_today(timezone)`, `clinic_zone_for(db, clinic_id)`,
`clinic_today_for(db, clinic_id)`. Built on Python's `zoneinfo`, which
handles DST transitions natively (no manual offset math anywhere) and
takes real IANA ids (`Asia/Beirut`, not a fixed offset) — exactly the
two properties required.

`backend/app/modules/agenda/tz.py` is a **second, purpose-built**
helper for appointment wall-clock semantics specifically (issue #161):
`safe_zone`, `get_clinic_tz`, `as_utc(dt, tz)`. Its own docstring states
the contract precisely: *naive* datetimes entering the module are
clinic-local wall-clock; *aware* datetimes are instants and pass
through; storage is always UTC; API responses re-serialize with the
clinic offset. This is a deliberate, narrower tool for one module's
specific need (converting *input* wall-clock strings), not a
duplicate of `core/utils/dates.py` (which answers "what calendar date
is it for this clinic *right now*").

**Frontend**: `~~/app/utils/wallClock` (`parseWallClock()`/
`clinicNow()`) exists specifically to stop the frontend from
re-rendering a UTC instant in the *device's* timezone instead of the
clinic's — `agenda/CLAUDE.md`'s own documented incident: *"mobile
showed 13:00 for a 12:00 appointment on a phone one hour ahead of the
clinic."* Confirms this isn't a backend-only concern already handled
correctly end-to-end for at least the agenda module.

### 1.3 A dedicated, already-enforced regression guard exists

`backend/tests/test_no_server_calendar_day.py` — an AST-based static
scanner (not a runtime test) that walks every `.py` file in `app/` and
flags any `date.today()` or `datetime.now(UTC).date()`/`.year`/`.month`
— i.e., exactly the "read a calendar date from the server's clock
instead of the clinic's" bug class — with a reviewed `ALLOWED`
exemption list (10 entries, each with its own stated reason:
`core/utils/dates.py` itself, two defensible `today or date.today()`
fallback patterns in `billing/`, five `migration_import` mappers
defaulting an *undated historical source row* — not a clinic calendar
day at all, correctly out of scope — and `copilot/service.py`'s LLM
usage-period accounting, explicitly "UTC by design" for a
cross-clinic-uniform usage window). This is strong, pre-existing
institutional evidence that the project already understands and
actively defends against this exact defect family — the investigation
below is not discovering a new category of risk, it's checking the
*coverage* of an existing one.

**Confirmed gap in the guard's own AST pattern, not a design flaw in
the guard's intent**: it matches `.date()`/`.year`/`.month` chained
directly off `datetime.now(...)`/`datetime.utcnow()`, but does **not**
match `datetime.now(UTC).replace(hour=0, minute=0, ...)` — a
semantically identical "UTC calendar day" construction that simply
doesn't end in one of those three attribute names. This is exactly how
finding #2 below evaded it.

---

## 2. Complete affected-module inventory

Checked directly (read the actual current source, not assumed) across
every module the authorization named, plus the two already-failing
tests:

| Module | Business-date logic? | Mechanism used | Verdict |
|---|---|---|---|
| `agenda` | Yes — appointment wall-clock | `agenda/tz.py`, documented contract | ✅ Correct |
| `recalls` | Yes — dashboard "this month" stats | `clinic_zone_for`, test-injectable `today` (`test_dashboard_month_tz.py` already covers it) | ✅ Correct |
| `notifications` — reminder sweep | Instant math (`start_time` + offset) | Correctly clinic-agnostic; day-end TTL uses `agenda.tz.safe_zone`/`as_utc` | ✅ Correct |
| **`notifications` — SMS daily cap** | Yes — "today's" send count | `datetime.now(UTC).replace(hour=0,...)`, docstring literally says **"UTC day"** | ❌ **Confirmed defect (#2 below)** |
| `copilot` — morning digest | Yes — "is it this clinic's send hour" | Scheduler fires hourly (UTC-naive, by design — see §1 pattern below); job computes `local_now` per clinic and compares to `digest_hour` itself | ✅ Correct (compensates inside the job, not in the scheduler) |
| `copilot` — LLM usage accounting | Yes, but deliberately cross-clinic-uniform | UTC month, explicitly allowlisted with a stated reason | ✅ Correct as designed, not a gap |
| `billing` — invoice numbering (`router.py:679`) | Yes | Real caller passes `clinic_today(ctx.clinic.timezone)` | ✅ Correct |
| `billing` — `get_next_number`'s fallback | Yes, defensive default only | `(today or date.today()).year` — only reached if a caller doesn't supply `today` | ✅ Correct in the reviewed/real path; see §2's note on the sibling line |
| **`billing` — `create_series`** | Yes — `last_reset_year` | `date.today().year`, unconditional, no clinic-local path offered at all | ❌ **Confirmed defect (#1 below)** |
| `treasury` | Technical only (`_as_utc(at or now, tz)`, transaction timestamps) | UTC, correctly | ✅ Not a business date |
| `gdpr` (retention/erasure) | Yes — legal hold expiry | `clinic_today_for` (`service.py:408`) | ✅ Correct |
| `sistema_ts` (opposition date) | Yes — `opposed_since` | `clinic_today_for` (`router.py:358`) | ✅ Correct |
| `calendar_sync` | Technical only (`last_synced_at`, `last_attempt_at`) | UTC, correctly — this module talks to external calendar APIs, which are their own timezone-aware systems | ✅ Not a business date |
| `reports` (financial/operational) | Takes date ranges as caller-supplied params | Pushes responsibility to the (already-correct) caller | ✅ Correct by construction |
| Activity journal | Technical event timestamps only | UTC, correctly | ✅ Not a business date |
| `patients_clinical` | Technical `updated_at`-style only | UTC, correctly | ✅ Not a business date |
| `app/core/scheduler.py` | N/A — the scheduler itself | `CronTrigger`/`IntervalTrigger` with no `timezone` kwarg anywhere; runs one global clock | ✅ **Correct pattern, not a gap** — see §3 |
| GDPR/sistema_ts **tests** | — | `datetime.now(UTC).date()`, directly, for their own fixture/assertion construction | ❌ **Test-only bugs (§4) — zero production defect in either module** |

### Confirmed production defect #1 — `billing/service.py` `create_series`

```python
series = InvoiceSeries(
    ...
    last_reset_year=date.today().year,   # raw UTC — should be clinic-local
)
```

Unlike the file's *other* `date.today()` use (`get_next_number`'s
`today or date.today()` — a defensive fallback behind a parameter the
real caller already fills correctly), this one has no fallback shape
at all — it's the only value ever used here. The AST guard
(`test_no_server_calendar_day.py`) exempts the whole file for the
*other* line's reason; it does not mean this specific line was
reviewed under that reason. **Impact**: a new invoice series created
in the (short, real) window where the clinic's local year differs from
UTC's year — i.e. near the clinic's own New Year's local midnight —
gets seeded with the wrong initial `last_reset_year`, which can make
the very first invoice against that series incorrectly trigger (or
incorrectly skip) the yearly sequence reset the next time
`get_next_number` runs.

### Confirmed production defect #2 — `notifications/gateway.py` `_sms_within_limit`

```python
"""Per-clinic SMS daily cap (UTC day, skips don't consume)."""
...
day_start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
```

Explicitly, deliberately "UTC day" per its own docstring — not an
oversight in the sense of "nobody thought about it," but a choice that
doesn't hold up against the same reasoning `test_no_server_calendar_
day.py`'s own module docstring states: *"the UTC day... differs from
the clinic's for hours every day."* **Impact**: a clinic's daily SMS
cap resets at UTC midnight, not the clinic's own midnight — for any
clinic not in a UTC-adjacent zone, the cap's "day" doesn't correspond
to the clinic's actual business day, meaning the available-message
count a clinic sees can be wrong (too few left, or too many) for
several hours around their own local midnight, and the reset itself
happens at a non-business-relevant moment. Evaded the AST guard purely
because the guard's pattern-match doesn't include `.replace(hour=0,
...)`, which is a gap in the guard, not evidence the guard's authors
reviewed and accepted this specific case.

**Neither defect is implemented in this pass.** Both are small,
mechanical fixes (swap the clock, no architectural change — see §5)
but are held for explicit authorization, per instruction.

---

## 3. The scheduler's own timezone pattern — confirmed correct

`app/core/scheduler.py`'s triggers carry no per-job timezone — every
job fires on one global (effectively UTC, since the containers run
with no `TZ` set) clock. This is **not** the gap it might look like in
isolation: the established, correct pattern (confirmed via the copilot
digest) is that the scheduler fires *frequently enough* (hourly, for
the digest) and the **job function itself** resolves each clinic's own
local time and decides whether to act this tick. This correctly
supports clinics in different timezones from one global scheduler
without per-clinic cron entries, DST drift in a per-job timezone
config, or a scheduler restart needed when a clinic changes its
timezone. **This is the one authoritative mechanism's scheduling half**
(§5) — any future clinic-local-sensitive job should follow this same
shape (frequent global tick + clinic-local decision inside the job),
not introduce a second pattern.

---

## 4. The two "UTC-midnight" test failures — reinvestigated, not assumed

**Finding: both are confirmed test-clock-only bugs. Zero production
defect in either module.** This reverses the earlier working
classification ("flake caused by this run's own long duration crossing
midnight") in one important respect: the actual mechanism is **not** a
rare, one-time boundary crossing — it's a **deterministic, multi-hour
daily window** (the size of the clinic's UTC offset) during which
these two tests' own, independently-computed comparison clock
disagrees with the correctly-clinic-local production code they're
testing. Any run that happens to execute during that window on any day
fails the same way — this was likely to recur, not a one-off fluke.

### `sistema_ts::test_opposition_roundtrip`

Production (`router.py:358`): `today = await clinic_today_for(db,
ctx.clinic_id)` — **correct**, clinic-local (`test_clinic` defaults to
`Europe/Madrid`, ahead of UTC). The test's own comment is **stale**:
*"The route stamps datetime.now(UTC).date() (router.py:349)"* —
describing code that no longer exists at that location; the route was
already migrated to `clinic_today_for` at some point and this test's
own comparison (`datetime.now(UTC).date().isoformat()`) was never
updated to match. Madrid is ahead of UTC, so Madrid's local date
becomes "tomorrow" *before* UTC's does — for roughly the hour(s) right
before real UTC midnight (window size = Madrid's current UTC offset,
1h winter / 2h summer), the clinic-local value production correctly
computes is already the next day while the test's raw-UTC comparison
still reads the previous one. Exactly the `'2026-11-26' == '2026-11-25'`
mismatch observed.

### `gdpr::test_hold_boundary_today_holds_yesterday_releases`

Subtler: `ErasureService.erasure_eligible`'s fourth parameter is
`anchor_date` (used only for the age/retention-years window), **not**
a `today` override — the function always computes its own `today`
internally via `clinic_today_for` (`service.py:408`), ignoring
whatever the test passed positionally. The test builds `legal_hold_
until` from `datetime.now(UTC).date()` and expects it to still be "in
force." Whenever the clinic's local date (what the function actually
compares against) is already one day ahead of the UTC date the test
used to construct the hold, `policy.legal_hold_until (UTC-dated) <
today (clinic-local, one day ahead)` evaluates true — the hold reads as
already expired, flipping the category from `retained` to `erasable`.
Same root mechanism as the `sistema_ts` case: the test's fixture
construction uses the wrong clock, production does not.

**Repair** (test-only, not held for the same authorization gate as the
two production findings, since it doesn't touch production behavior):
both tests should build their comparison/fixture dates via
`clinic_today_for(db, test_clinic.id)` (or `clinic_today(test_clinic.
timezone)`), matching the exact clock production already correctly
uses, instead of `datetime.now(UTC).date()`. Not implemented in this
document — tracked for the already-authorized test-repair batch
(§7, "next steps").

---

## 5. Shared mechanism — reuse, don't duplicate

**`app/core/utils/dates.py` is already the one authoritative mechanism**
for "what is today/now for this clinic" and should stay that way — no
new parallel implementation is needed or recommended. It already
covers:

- Current absolute time: ordinary `datetime.now(UTC)` (unchanged,
  correct for technical timestamps — not this mechanism's concern).
- Organization(-location)-local time: `clinic_zone`/`clinic_zone_for`.
- Organization(-location) business date: `clinic_today`/`clinic_
  today_for`.
- Conversion local↔UTC: `agenda/tz.py`'s `as_utc` already does this for
  the one module that needs *input* wall-clock parsing; `core/utils/
  dates.py` itself doesn't need a mirror of this, since it only ever
  reads "now," never parses caller-supplied wall-clock strings — adding
  one speculatively would be exactly the "duplicate implementation"
  the instruction warns against.
- Timezone-aware scheduling: the scheduler-fires-frequently +
  job-resolves-locally pattern (§3), not a per-job timezone
  configuration mechanism — confirmed as the deliberate, correct shape.
- Local day start/end: not yet a named helper (callers currently build
  `datetime(...).replace(hour=0,...)` by hand where needed, e.g.
  `agenda/tz.py`'s own day-end TTL construction) — **a reasonable small
  addition** (`clinic_day_bounds_for(db, clinic_id) -> tuple[datetime,
  datetime]`, UTC-instant start/end of the clinic's local day) would
  directly fix defect #2 cleanly and give defect #2's fix (and any
  future SMS/daily-cap-shaped need) one shared call instead of each
  caller hand-rolling its own `.replace(hour=0,...)`. **Proposed, not
  implemented.**

No evidence anywhere in this investigation of a second, competing
date-calculation implementation that needs consolidating — the
architecture is already singular. The two confirmed defects are
*bypasses* of the shared mechanism (one missing fallback branch, one
hand-rolled day-boundary that forgot to resolve the clinic's zone),
not evidence of a second, parallel system.

---

## 6. Migration/compatibility implications of the proposed fixes

Both confirmed defects are **pure code fixes, no schema or migration
impact**:

- Defect #1: `create_series` already receives `clinic_id` as a
  parameter — the fix is `last_reset_year=(await clinic_today_for(db,
  clinic_id)).year`, no new column, no backfill (existing
  `InvoiceSeries` rows keep whatever `last_reset_year` they already
  have; only *new* series created after the fix benefit).
- Defect #2: swapping the UTC `day_start` computation for a
  clinic-local one (via the proposed `clinic_day_bounds_for`, or
  inline `clinic_today_for` + zone-aware boundary construction) is a
  pure logic change inside `_sms_within_limit` — no stored data changes
  meaning (the daily count is derived live from `CommunicationMessage`
  rows filtered by a timestamp range, never persisted as "today's
  count" anywhere that would need migrating).
- Test fixes (§4): no production code touched at all.

---

## 7. Comprehensive repair and verification plan (not implemented)

1. Add `clinic_day_bounds_for(db, clinic_id) -> tuple[datetime,
   datetime]` to `app/core/utils/dates.py` (UTC-instant local-day
   start/end, DST-correct by construction since it's built from
   `ZoneInfo` the same way `clinic_today_for` already is).
2. Fix defect #1 (`billing/service.py` `create_series`).
3. Fix defect #2 (`notifications/gateway.py::_sms_within_limit`),
   using the new helper from step 1.
4. Fix both test-clock bugs (§4) to use `clinic_today_for`/`clinic_
   today`, matching production exactly.
5. Regression tests to add:
   - A clinic in a non-UTC-adjacent zone (e.g. `Asia/Beirut`, named
     explicitly per the instruction) creating an `InvoiceSeries` at a
     moment chosen so UTC-year ≠ Beirut-year — confirms `last_
     reset_year` seeds correctly.
   - An SMS-cap test with two clinics in different timezones, run at a
     moment where UTC-day ≠ one clinic's local day — confirms the cap
     window matches the clinic's own day, not UTC's.
   - A DST-transition-spanning case for `clinic_day_bounds_for` itself
     (e.g. a `Europe/Madrid` local day that is 23 or 25 real UTC hours
     long on the transition date) — confirms the helper returns correct
     instants on both sides, not a naive ±24h window.
   - Re-run `test_no_server_calendar_day.py` unchanged after the fixes
     — it should still pass (neither fix adds a new bare `date.today()`
     — the new helper lives in the already-allowlisted `core/utils/
     dates.py`), and is itself worth extending (separately, not in this
     pass) to also catch the `.replace(hour=0,...)` shape that let
     defect #2 through.
6. Re-run the two now-fixed tests (§4) specifically, then the full
   `gdpr`/`sistema_ts` module suites, then the full regression suite.

**This plan is not authorized for implementation by this document** —
awaiting the explicit review/go-ahead the instruction requires before
any of the above lands.

---

## 8. Repair closure verification

**Status: the repair authorized above has been implemented and
targeted-tested. This section verifies the closure evidence against
every specific item named in the review's reconciliation request,
distinguishing what this pass actually confirmed from what belongs to
a later phase. No new test was run to produce this section — it cites
evidence already gathered during implementation (this session's own
targeted re-run, 360/360 passing) and direct source reading, per the
instruction not to launch conflicting tests while the final full
regression suite runs.**

1. **Invoice numbering fallback paths** — **verified, unchanged, still
   correct.** `billing/service.py:183`, `InvoiceNumberService`'s
   `current_year = (today or date.today()).year` — this is the
   *other*, already-reviewed/allowlisted `date.today()` fallback in
   this file (distinct from `create_series`'s now-fixed line), reached
   only when a caller omits `today`. The real caller
   (`router.py:679`) always supplies `clinic_today(ctx.clinic.timezone)`
   explicitly — confirmed by reading the call site directly, not
   re-run. This fallback was correctly left untouched by the repair:
   it was never the confirmed defect, and changing it was not
   authorized or needed.
2. **Existing invoice series compatibility** — **verified by design,
   confirmed no migration/backfill occurred.** The `create_series` fix
   only changes the value written for *newly created* `InvoiceSeries`
   rows going forward (`last_reset_year=(await clinic_today_for(db,
   clinic_id)).year`, replacing `date.today().year`). No migration was
   written or needed — existing rows keep whatever `last_reset_year`
   they already had, exactly as the original investigation's §6
   predicted ("no schema or migration impact"). Confirmed by reading
   the diff: the only change is the one assignment expression.
3. **SMS daily-limit boundary behavior** — **verified with a real
   regression test, not just by inspection.** `test_sms_daily_cap_
   uses_the_clinic_local_day_not_utc` constructs the exact scenario
   the defect described (a message sent during the clinic's previous
   local day that would have been wrongly counted under the old
   UTC-day boundary) and confirms the fixed code correctly excludes it.
   The test was additionally hardened to freeze `gateway.py`'s own
   `datetime` reference (not only the helper module's), and was
   confirmed to **fail** against the reverted buggy code before being
   confirmed to **pass** against the fix — a fail-without/pass-with
   verification, not an assumption.
4. **Regression guard improvements** — **not done in this pass;
   explicitly deferred, not silently dropped.** The known gap in
   `test_no_server_calendar_day.py`'s AST pattern (it does not match
   the `.replace(hour=0, minute=0, …)` shape that let defect #2 evade
   it originally) was identified during the original investigation and
   explicitly scoped as "worth extending, separately, not in this
   pass." It remains unextended. **This is a real, open follow-up
   item** — recommend a dedicated small task to extend the AST
   matcher's pattern set to catch day-boundary construction via
   `.replace(...)`, not only via `.date()`/attribute access on a bare
   `datetime.now()`/`date.today()` call, so a future regression of
   this exact shape is caught statically rather than requiring another
   full architecture investigation to find.
5. **Invalid timezone handling** — **verified, unchanged, still
   correct, and exercised by the new helper too.** `dates.py`'s
   `clinic_zone()` catches `(ZoneInfoNotFoundError, ValueError)` and
   falls back to UTC for any unrecognized or malformed timezone
   string. The new `clinic_day_bounds()`/`clinic_day_bounds_for()`
   call `clinic_zone()` internally rather than constructing their own
   `ZoneInfo`, so they inherit this same fallback automatically —
   confirmed by reading the implementation, not a separate code path
   that could drift from it.
6. **Scheduler timezone verification** — **verified by inspection
   against the already-confirmed-correct pattern; not independently
   re-tested for the specific jobs using the new helper.** §3 above
   (unchanged by this repair) established the scheduler's own pattern —
   fire frequently on one global clock, let the job resolve clinic-local
   time internally — is correct and should not change. Neither of the
   two fixed defects is itself a scheduled-job timezone question
   (`create_series` runs on-demand at series-creation time; `_sms_
   within_limit` runs inline during `enqueue`, not on a scheduler
   tick), so this repair did not touch any scheduled job directly. The
   B16 scheduler-coordination work (§6 of `EXISTING_SYSTEM_READINESS_
   REPORT.md`) is where clinic-local scheduling verification for the
   `budget` jobs specifically belongs, and is correctly assigned there
   as a later-phase item, not part of this repair's closure.
7. **Report date-range semantics** — **verified, unchanged, still
   correct by construction.** §2's inventory table (unchanged by this
   repair) already established `reports` (financial/operational) takes
   date ranges as caller-supplied parameters and pushes timezone
   responsibility to the caller, which is itself already correct. This
   repair did not touch any reports-module code, and no reports-module
   behavior was affected — confirmed by the diff touching only
   `app/core/utils/dates.py`, `app/modules/billing/service.py`, and
   `app/modules/notifications/gateway.py`, plus their respective
   models/tests.

**Summary: 5 of 7 items fully verified this pass (1, 2, 3, 5, 7); one
(6) verified by inspection against an already-correct, unchanged
pattern rather than independently re-tested, since this repair did not
touch any scheduled job; one (4) is a genuine, explicitly-tracked open
follow-up, not a silent omission.** Nothing above was declared complete
without stating which category it falls into.
