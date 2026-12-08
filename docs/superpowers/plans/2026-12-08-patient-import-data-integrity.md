# Patient Import and Data Integrity Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task, one task at a time, with a fresh reviewer after each task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make CSV/Excel patient import a safe, silent, professional data-migration path — no automatic patient-facing communications, no duplicate-creation races across any patient-creation path, canonical phone comparison that works against both newly-normalized and pre-existing records, Lebanese/international phone normalization reused from its one authoritative source, and a simple import UX with dry-run, column mapping, duplicate review, error-report download and minimal history.

**Architecture:** Fix the shared `PatientService.create_patient` chokepoint once (advisory lock + duplicate match + phone normalization + a `suppress_triggered_notifications` flag carried on the `patient.created` event payload) so every caller — manual creation, lead conversion, CSV import, migration_import — inherits the same concurrency guard, the same canonical-phone matching, and the same silent-bulk-import policy for free. Duplicate overrides are audited for free too, via `activity_journal`'s existing event-bus listener — no new audit code, just a richer `patient.created` payload. Extend `csv_import.py` (full-name column, server-side column mapping, `PatientImportLog`) without touching `migration_import`'s own, separate architecture — its mapper gets one new, explicit branch that turns a duplicate match into its existing `ImportWarning` row instead of failing the job. Excel support reuses the same validation pipeline behind a new parser, gated on a dependency the other terminal must approve and a security check that must pass first.

**Tech Stack:** FastAPI / SQLAlchemy 2.0 (async) / Alembic — backend. Nuxt 4 / Vue 3 / Nuxt UI / vue-i18n — frontend. `phonenumbers` (already a dependency). `openpyxl` (new dependency, gated — see Task 15).

**Spec:** This conversation's "Dentisflow — Patient Import and Data Integrity" authorization message (2026-12-08) and its follow-up corrections message (same date), building on the investigation already registered in `docs/technical/DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md` §Q.55–§Q.56 and the Outstanding Work artifact.

## Global Constraints

- **Commit policy (resolved explicitly with the product owner):** every "Commit" step in this plan runs **inside the isolated execution worktree only** — this is subagent-driven-development's own per-task review checkpoint, never a push, merge to `main`, or deploy, and needs no separate authorization. Merging the worktree's branch into `main`, pushing anywhere, or deploying still requires explicit authorization from the product owner at the end of this plan — do not do any of those three without asking first, regardless of how clean the final review is.
- Do not touch Nuxt config, `package.json`/`package-lock.json`, `pyproject.toml`/`uv.lock`, or any Vitest/test-environment config — another terminal owns dependency remediation. The one exception is `openpyxl` (Task 15), which must be security-checked, explicitly approved, and coordinated with the other terminal before it touches any manifest — never added unilaterally.
- Do not start Calendar privacy configurability, Calendar holiday expansion, or billing work.
- Preserve both existing import architectures (`patients/csv_import.py` vs. `migration_import`) — do not merge or rebuild either. `migration_import`'s own resolver-based idempotency (`ctx.resolver`) is untouched; it gets one new, additive branch for the new duplicate-detection contract (Task 6), not a replacement of its identity model.
- `suppress_triggered_notifications` is unconditional for every bulk path (CSV, Excel, migration) — no clinic setting, no opt-in flag, no override. It must never suppress the manual-creation or lead-conversion path.
- Never treat `phone` as a global or per-clinic unique identifier — family members may legitimately share one. Phone alone is never sufficient grounds to reject or silently skip a row; it only contributes to a duplicate *match* combined with name, and a differing explicit `national_id` on both sides of an otherwise-matching phone+name pair overrides the match (treat as two distinct people, not a duplicate).
- Canonical phone comparison must work against **existing** records too, not just newly-imported ones — matching normalizes both sides at comparison time rather than assuming every stored `Patient.phone` is already in E.164.
- A duplicate override (`allow_duplicate=True` where a match actually existed) must always be explicitly confirmed by a human action, gated by the same `patients.write` permission the creation itself already requires (no new permission is introduced — this codebase has no finer-grained tier for "override" actions elsewhere, and documenting that choice explicitly is this plan's answer to "permission-controlled", not silence), and audited — the audit trail is `activity_journal`'s existing event-bus listener, which already subscribes to `patient.created`; this plan only has to put the override's details into that event's payload.
- Dry-run preview and the actual commit must call the exact same matching function — never two independently-maintained implementations of "what counts as a duplicate."
- Never silently invent or corrupt a phone number. A value that cannot be normalized is reported as a row error for the importer to fix, not stored as-typed and not guessed into validity.
- Excel upload parsing must guard against decompression bombs (a tiny `.xlsx` zip expanding to gigabytes) and malformed files — stream rows, cap row count and byte size, never fully materialize an unbounded file.
- The downloadable error-report CSV must neutralize spreadsheet formula injection (a cell value starting with `=`, `+`, `-`, `@`) before it's written.
- Verification and documentation must not claim all six findings closed while Excel (Task 15) is still pending — there are two documentation checkpoints (Task 14, interim; Task 17, final) and the final one only happens after Task 16's Excel-inclusive verification passes.
- Full name + phone are the primary fields this whole feature exists to make easy; every other column (email, date_of_birth, national_id, notes, billing_*) stays optional, exactly as `csv_import.py`'s existing `COLUMN_MAP` already treats them. Nothing in this plan narrows that.
- Excel zip-bomb defense is per-entry-size, per-entry-compression-ratio, *and* total-uncompressed-size — row-count limits alone are not sufficient and must not be treated as the whole defense (Task 15).
- A numeric-typed Excel phone cell gets an explicit, always-shown ambiguity warning in the dry-run report, independent of whether it happened to normalize successfully — "it validated" is not the same as "it wasn't ambiguous," and the report must never imply otherwise (Task 15).
- A duplicate match skipped during full-practice migration must still resolve its `canonical_uuid` to the *matched* patient (not to nothing) so every dependent clinical/financial record for that legacy row attaches correctly — "skip" means "attach to the existing patient instead of creating a new one," never "drop" (Task 6).
- A column mapping is validated before it's applied: every target must be a real, recognized field, and no two source columns may be aimed at the same target (Task 11).
- Intra-file duplicate detection and database duplicate detection are the same function call, not two parallel rules that can drift (Task 2, Task 7).

## Review Focus

- An Excel phone cell stored as a number (Excel auto-converts "0470123456" → `470123456.0`) must not silently become a wrong/truncated phone number — detect it, normalize what's left, and if the normalized result doesn't validate, report a row error rather than inventing a leading zero. (Task 7, Task 15)
- Two concurrent requests creating the same patient (same clinic, same identity) — across *any* two creation paths, not just CSV-vs-CSV — must result in exactly one success and one clearly-reported duplicate, never two silent duplicate `Patient` rows, never a hang or 500. (Task 2, Task 16)
- A clinic with every notification type's `auto_send: true` *and* an active `integrations` webhook subscription to `patient.created` must still get **zero** `CommunicationMessage` rows and **zero** `WebhookDelivery` rows from a bulk import, CSV or Excel. (Task 3, Task 13, Task 16)
- A `full_name` column with a single word (no space) must produce a patient, not a validation crash or a blank `last_name` — use the migration_import precedent (`"—"` placeholder) for the missing half. (Task 7)
- A row whose phone is already in full international `+`-prefixed format for a *different* country than the clinic's configured default must normalize correctly (the `+` prefix must win over the clinic's default country). An existing `Patient` row whose stored phone predates this work (not yet in E.164) must still be found by the duplicate matcher when a new import carries the same number in a different-looking format. (Task 1, Task 2, Task 7)

---

## Task 1: Shared phone-normalization utility, with a validity-distinguishing variant

**Files:**
- Create: `backend/app/core/phone.py`
- Modify: `backend/app/modules/telephony/service.py:41-55` (delegate, keep public name and exact existing behavior)
- Test: `backend/tests/core/test_phone.py` (new)
- Test: `backend/tests/modules/telephony/test_service.py` (confirm no regression)

**Interfaces:**
- Produces:
  - `normalize_phone_number(raw: str | None, default_country: str) -> str | None` — **unchanged behavior**, moved verbatim from `telephony/service.py`: best-effort E.164, returns the stripped input unchanged when parsing/validation fails, never raises. `telephony` keeps using exactly this, unchanged. Used internally by `PatientService.create_patient` (Task 2) for every patient-creation path's stored value — lenient by design, so manual/lead/migration entry of an unusual-but-intentional phone still succeeds.
  - `normalize_phone_number_strict(raw: str | None, default_country: str) -> str | None` — returns the normalized E.164 string **only** when `phonenumbers` both parses and validates it; returns `None` (not the raw input) when it cannot. This is the distinguishing signal the import pipeline (Task 7, Task 15) needs to tell "successfully normalized" apart from "invalid — needs a row error," which `normalize_phone_number`'s always-return-something contract cannot express. Both functions share one private `_parse(raw, default_country) -> phonenumbers.PhoneNumber | None` helper — no duplicated parsing logic.

- [ ] **Step 1: Write the failing tests**

```python
# backend/tests/core/test_phone.py
from app.core.phone import normalize_phone_number, normalize_phone_number_strict

def test_normalizes_lebanese_local_number_to_e164():
    # Exact literal intentionally not pinned here — phonenumbers is the
    # authority on the correct E.164 string. Run this first, read the
    # actual value back, and only then decide if a tighter assertion is
    # worth adding; these shape invariants must hold regardless.
    result = normalize_phone_number("03123456", "LB")
    assert result is not None
    assert result.startswith("+961")
    assert result != "03123456"

def test_international_prefix_wins_over_default_country():
    assert normalize_phone_number("+33612345678", "LB") == "+33612345678"
    assert normalize_phone_number_strict("+33612345678", "LB") == "+33612345678"

def test_lenient_variant_preserves_input_when_unparseable():
    assert normalize_phone_number("not a phone", "LB") == "not a phone"

def test_strict_variant_returns_none_when_unparseable():
    assert normalize_phone_number_strict("not a phone", "LB") is None

def test_strict_variant_returns_none_for_a_parseable_but_invalid_number():
    # a number that parses structurally but phonenumbers.is_valid_number rejects
    assert normalize_phone_number_strict("0000000", "LB") is None

def test_none_in_none_out_both_variants():
    assert normalize_phone_number(None, "LB") is None
    assert normalize_phone_number_strict(None, "LB") is None

def test_strips_whitespace_before_parsing():
    assert normalize_phone_number("  03 123 456  ", "LB") != "  03 123 456  "
```

- [ ] **Step 2: Run to verify failure** — `cd backend && python -m pytest tests/core/test_phone.py -v` — expected: FAIL, `app.core.phone` not found.

- [ ] **Step 3: Create `backend/app/core/phone.py`** — extract the `phonenumbers.parse`/`is_valid_number` call into `_parse`; `normalize_phone_number` keeps today's exact body (best-effort, catch-all, return raw on any failure); `normalize_phone_number_strict` calls `_parse`, returns the formatted E.164 only when `_parse` returned a valid number, else `None`. Replace `telephony/service.py:41-55`'s body with:

```python
from app.core.phone import normalize_phone_number as normalize_number
```

- [ ] **Step 4: Run tests** — `cd backend && python -m pytest tests/core/test_phone.py tests/modules/telephony/ -v` — expected: all PASS, no telephony regression.

- [ ] **Step 5: Commit** (worktree-local; see Global Constraints)

```bash
git add backend/app/core/phone.py backend/app/modules/telephony/service.py backend/tests/core/test_phone.py
git commit -m "refactor: extract phone normalization to a shared core utility, with a validity-distinguishing variant"
```

---

## Task 2: Duplicate-match + advisory-lock guard in `PatientService.create_patient` — the one authoritative chokepoint

Root-cause fix for the shared race condition *and* the single source of truth for "what counts as a duplicate," used identically by every creation path and by the dry-run preview.

**Files:**
- Modify: `backend/app/modules/patients/service.py:339-364` (`create_patient`)
- Modify: `backend/app/modules/patients/service.py` (new: `DuplicateMatch`, `DuplicatePatientError`, `find_potential_duplicate`)
- Test: `backend/tests/modules/patients/test_patient_duplicate_protection.py` (new)

**Interfaces:**
- Consumes: `normalize_phone_number` (Task 1), `app.database.async_session_maker` (for the real-concurrency test, same pattern as `backend/tests/test_admin_lockout_concurrency.py`), `app.core.events.activity_journal`-recognized actor key `user_id` (no import needed — just the payload key name, since `activity_journal` is a pure event-bus listener this module never imports).
- Produces:
  - `DuplicateMatch` — frozen dataclass: `patient_id: UUID`, `matched_on: Literal["national_id", "email+date_of_birth", "phone+name"]`.
  - `DuplicatePatientError(Exception)` — `self.match: DuplicateMatch`.
  - `PatientService.duplicate_match_reason(existing: Mapping[str, Any], incoming: Mapping[str, Any], *, default_country: str) -> Literal["national_id", "email+date_of_birth", "phone+name"] | None` — the **pure, DB-free** three-tier predicate (see Step 3 below) comparing two plain field-dicts (`national_id`, `email`, `date_of_birth`, `phone`, `first_name`, `last_name` keys). This is the single source of truth for "are these two the same person" — `find_potential_duplicate` calls it against DB-fetched candidates, and Task 7's intra-file check calls it directly against earlier rows in the same file, so a same-file repeat and a same-file-vs-database match are judged by the exact same rule, not two different ones.
  - `PatientService.find_potential_duplicate(db, clinic_id, *, national_id: str | None, email: str | None, date_of_birth: date | None, phone: str | None, first_name: str | None, last_name: str | None, default_country: str) -> DuplicateMatch | None` — fetches clinic-scoped, non-archived candidates (narrowed by name equality and/or national_id/email, same as before) and runs `duplicate_match_reason` against each. This is the **single** matching function Task 7's dry-run preview and every commit path both call; there is no second implementation anywhere.
  - `PatientService.create_patient(db, clinic_id, data, *, suppress_triggered_notifications: bool = False, allow_duplicate: bool = False, created_by_user_id: UUID | None = None) -> Patient` — existing positional signature and behavior unchanged for every caller that omits the new keyword-only params.

- [ ] **Step 1: Write the failing tests**

```python
# backend/tests/modules/patients/test_patient_duplicate_protection.py
import asyncio
import pytest
from app.database import async_session_maker
from app.modules.patients.service import PatientService, DuplicatePatientError

async def test_create_patient_raises_on_phone_and_name_match(db_session, clinic):
    await PatientService.create_patient(db_session, clinic.id, {
        "first_name": "Ana", "last_name": "Garcia", "phone": "+34600111222",
    })
    with pytest.raises(DuplicatePatientError) as exc:
        await PatientService.create_patient(db_session, clinic.id, {
            "first_name": "Ana", "last_name": "Garcia", "phone": "+34600111222",
        })
    assert exc.value.match.matched_on == "phone+name"

async def test_same_phone_different_name_is_not_a_duplicate(db_session, clinic):
    """Family members sharing a phone must both be creatable."""
    await PatientService.create_patient(db_session, clinic.id, {
        "first_name": "Ana", "last_name": "Garcia", "phone": "+34600111222",
    })
    patient = await PatientService.create_patient(db_session, clinic.id, {
        "first_name": "Luis", "last_name": "Garcia", "phone": "+34600111222",
    })
    assert patient.id is not None

async def test_phone_match_against_a_legacy_unnormalized_stored_number(db_session, clinic):
    """Existing records written before this work may not be in E.164 — the
    matcher must still find them, not just newly-normalized rows. Insert
    the "legacy" row directly via the ORM, bypassing create_patient
    entirely — calling create_patient here would normalize the phone on
    the way in (per this task's own new behavior) and defeat the point
    of the test, which is to prove the matcher tolerates a genuinely
    unnormalized stored value such as those already in production."""
    from app.modules.patients.models import Patient
    legacy = Patient(clinic_id=clinic.id, first_name="Ana", last_name="Garcia", phone="600 11 12 22")
    db_session.add(legacy)
    await db_session.flush()
    with pytest.raises(DuplicatePatientError) as exc:
        await PatientService.create_patient(db_session, clinic.id, {
            "first_name": "Ana", "last_name": "Garcia", "phone": "+34600111222",  # same number, E.164
        })
    assert exc.value.match.patient_id == legacy.id

async def test_differing_national_id_overrides_a_phone_and_name_match(db_session, clinic):
    """An explicit, differing national_id on both sides is evidence of two
    distinct people — must not be flagged a duplicate despite matching
    phone+name."""
    await PatientService.create_patient(db_session, clinic.id, {
        "first_name": "Ana", "last_name": "Garcia", "phone": "+34600111222", "national_id": "11111111A",
    })
    patient = await PatientService.create_patient(db_session, clinic.id, {
        "first_name": "Ana", "last_name": "Garcia", "phone": "+34600111222", "national_id": "22222222B",
    })
    assert patient.id is not None

async def test_allow_duplicate_bypasses_the_check_and_payload_carries_the_override(db_session, clinic, monkeypatch):
    """This module cannot import activity_journal (DAG direction — patients
    is foundational), so the end-to-end "a row actually lands in
    ActivityJournalEntry with the right actor" proof lives in Task 13
    (full HTTP stack, every module's handlers really registered), not
    here. This test only proves the half patients/service.py owns: the
    published event payload carries exactly what that listener needs."""
    existing = await PatientService.create_patient(db_session, clinic.id, {
        "first_name": "Ana", "last_name": "Garcia", "phone": "+34600111222",
    })
    from uuid import uuid4
    actor_id = uuid4()
    published = {}
    original_publish = event_bus.publish
    async def _capture(event_type, data, **kwargs):
        published.update(data)
        return await original_publish(event_type, data, **kwargs)
    monkeypatch.setattr(event_bus, "publish", _capture)

    patient = await PatientService.create_patient(db_session, clinic.id, {
        "first_name": "Ana", "last_name": "Garcia", "phone": "+34600111222",
    }, allow_duplicate=True, created_by_user_id=actor_id)

    assert patient.id is not None
    assert published["user_id"] == str(actor_id)
    assert published["duplicate_override_of"] == str(existing.id)
    assert published["duplicate_override_matched_on"] == "phone+name"

async def test_duplicate_match_is_clinic_scoped(db_session, clinic, other_clinic):
    await PatientService.create_patient(db_session, clinic.id, {
        "first_name": "Ana", "last_name": "Garcia", "phone": "+34600111222",
    })
    patient = await PatientService.create_patient(db_session, other_clinic.id, {
        "first_name": "Ana", "last_name": "Garcia", "phone": "+34600111222",
    })
    assert patient.id is not None

async def test_concurrent_identical_creates_yield_exactly_one_success(clinic_id):
    """Real independent connections, same shape as
    test_admin_lockout_concurrency.py — not asserted by inspection."""
    async def _create():
        async with async_session_maker() as db:
            try:
                p = await PatientService.create_patient(db, clinic_id, {
                    "first_name": "Ana", "last_name": "Garcia", "phone": "+34600111222",
                })
                await db.commit()
                return ("created", p.id)
            except DuplicatePatientError:
                return ("duplicate", None)

    results = await asyncio.gather(_create(), _create())
    outcomes = [r[0] for r in results]
    assert outcomes.count("created") == 1
    assert outcomes.count("duplicate") == 1
```

- [ ] **Step 2: Run to verify failure.**

- [ ] **Step 3: Implement in `backend/app/modules/patients/service.py`**

  - `DuplicateMatch`/`DuplicatePatientError` — plain dataclass + exception, no DB access.
  - `duplicate_match_reason(existing, incoming, *, default_country)` — pure function, no DB, no SQLAlchemy model coupling (both arguments are plain `Mapping`s so the DB path can pass an ORM row's `__dict__`-like projection and the in-file path, added in Task 7, can pass a plain row dict unchanged):
    1. If both sides have a non-empty `national_id`: return `"national_id"` when equal case-insensitively, else **return `None` immediately — do not fall through to tiers 2/3.** An explicit, differing national ID is proof of two distinct people; it must veto a weaker signal, not just skip tier 3's own check. (This is a change from a tier-3-only override to a whole-function short-circuit — simpler to reason about and correct for the case where the two sides' *emails* also happened to collide despite different national IDs.)
    2. Else if both sides have a non-empty `email` and `date_of_birth`: return `"email+date_of_birth"` when both match (case-insensitive email), else continue to tier 3 (do not return `None` here — an email/dob mismatch is not itself proof of distinctness the way a national_id mismatch is, since email/dob can legitimately be blank or stale).
    3. Else if both sides have a non-empty `phone` and matching `first_name`+`last_name` (case-insensitive): normalize `existing["phone"]` with `normalize_phone_number(existing["phone"], default_country)` (the lenient variant — this is what makes the match work against a legacy, pre-this-work stored value that was never normalized) and compare to `incoming["phone"]` (already normalized by the caller); return `"phone+name"` on a match.
    4. Otherwise `None`.
  - `find_potential_duplicate(db, clinic_id, *, ..., default_country)`: fetch clinic-scoped, non-archived candidates (by `national_id`, by `email`, and by `lower(first_name)`+`lower(last_name)` — three narrow, indexed-or-selective queries, not a full scan) and run `duplicate_match_reason` against each, returning the first non-`None` result in tier order.
  - `create_patient` rewrite:
    1. Extend the existing `Clinic` lookup (currently `select(Clinic.organization_id)...`) to also select `Clinic.settings`, so the clinic's configured country (`clinic_settings.get("country") or "LB"`, same fallback `core/auth/router.py` already uses) is available without a second query.
    2. Normalize `data.get("phone")` in place with `normalize_phone_number` (the lenient variant — this path must never reject a manually-entered, unusual-but-intentional number) before anything else touches it, so the stored value and the duplicate check both see the canonical form going forward.
    3. Acquire `await db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"patient_create:{clinic_id}", 0))))` — same call shape as `backend/app/modules/budget/service.py:109`. Transaction-scoped, released on commit/rollback.
    4. Always call `find_potential_duplicate` (even when `allow_duplicate=True` — the result is needed either to raise or to audit the override, never to decide silently).
    5. If a match is found and `not allow_duplicate`: `raise DuplicatePatientError(match)` before `db.add`.
    6. Insert as before.
    7. Build the `event_bus.publish(EventType.PATIENT_CREATED, {...}, db=db)` payload with: `"suppress_triggered_notifications": suppress_triggered_notifications`; `"user_id": str(created_by_user_id)` when provided (this is the key `activity_journal/events.py`'s `_ACTOR_KEYS` already looks for first); and, only when a match was found and `allow_duplicate=True` was used to proceed anyway, `"duplicate_override_of": str(match.patient_id)` and `"duplicate_override_matched_on": match.matched_on` — these two extra keys are what make the override auditable through `activity_journal`'s existing listener with zero new code there (it stores the full JSONB payload verbatim).

- [ ] **Step 4: Run tests** — `cd backend && python -m pytest tests/modules/patients/test_patient_duplicate_protection.py tests/modules/patients/ -v` — expected: all PASS, including every pre-existing `test_patient_csv_import.py` test.

- [ ] **Step 5: Commit** (worktree-local)

```bash
git add backend/app/modules/patients/service.py backend/tests/modules/patients/test_patient_duplicate_protection.py
git commit -m "fix: close the shared patient-creation duplicate race with canonical, audited matching"
```

---

## Task 3: Notification and webhook suppression — re-verified, every consumer

**Files:**
- Modify: `backend/app/modules/notifications/handlers.py:433-483` (`on_patient_created`)
- Modify: `backend/app/modules/integrations/handlers.py:65-68` (`on_patient_created`)
- Test: wherever each module's `on_patient_created` is already tested — extend, don't duplicate.

**Interfaces:**
- Consumes: the `suppress_triggered_notifications` key Task 2 adds to the `patient.created` payload.

- [ ] **Step 1: Re-sweep the whole codebase for every direct or indirect `patient.created` consumer before trusting the 2026-12-08 investigation's finding** — `grep -rn "PATIENT_CREATED" backend/app/modules/*/__init__.py` and `grep -rln "patient\.created" backend/app/modules/*/handlers.py backend/app/modules/*/events.py` — confirm the result is still exactly `notifications`, `integrations`, and `activity_journal` (the last one is a pure append-only listener, not a send path, and needs no suppression check — see Task 2). If a new consumer has appeared since §Q.56, add it to this task's scope before writing any test.

- [ ] **Step 2: Write the failing tests**

```python
async def test_on_patient_created_skips_when_suppressed(db_session, clinic, patient):
    await NotificationHandlers.on_patient_created(
        {"clinic_id": str(clinic.id), "patient_id": str(patient.id), "suppress_triggered_notifications": True},
        db=db_session,
    )
    queued = (await db_session.execute(
        select(CommunicationMessage).where(CommunicationMessage.patient_id == patient.id)
    )).scalars().all()
    assert queued == []
```

```python
async def test_integrations_on_patient_created_skips_when_suppressed(db_session, clinic, patient, active_webhook_subscription):
    await IntegrationsHandlers.on_patient_created(
        {"clinic_id": str(clinic.id), "patient_id": str(patient.id), "suppress_triggered_notifications": True},
        db=db_session,
    )
    deliveries = (await db_session.execute(
        select(WebhookDelivery).where(WebhookDelivery.clinic_id == clinic.id)
    )).scalars().all()
    assert deliveries == []
```

- [ ] **Step 3: Run to verify failure.**

- [ ] **Step 4: Implement** — one line each, first statement inside the `try` (notifications) / start of the handler (integrations):

```python
if data.get("suppress_triggered_notifications"):
    return
```

- [ ] **Step 5: Run tests** — both new tests plus each module's existing `on_patient_created` tests (default/absent/`False` must still enqueue exactly as before).

- [ ] **Step 6: Commit** (worktree-local)

```bash
git add backend/app/modules/notifications/handlers.py backend/app/modules/integrations/handlers.py backend/tests/modules/notifications/ backend/tests/modules/integrations/
git commit -m "fix: honor suppress_triggered_notifications in both patient.created consumers"
```

---

## Task 4: Manual creation — duplicate review, permission-controlled, audited

**Files:**
- Modify: `backend/app/modules/patients/router.py:103-113` (`create_patient`)
- Modify: `backend/app/modules/patients/frontend/pages/patients/index.vue:230-259` (`createPatient`)
- Test: wherever `POST /patients` is already tested.

**Interfaces:**
- Consumes: `DuplicatePatientError` (Task 2).
- Produces: `POST /api/v1/patients?allow_duplicate=true` resubmission contract the frontend step relies on. Permission: unchanged `patients.write` gates both the normal create and the override — no new permission (see Global Constraints for why).

- [ ] **Step 1: Write the failing tests**

```python
async def test_create_patient_returns_409_on_duplicate(client, auth_headers, existing_patient):
    response = await client.post("/api/v1/patients", json={
        "first_name": existing_patient.first_name, "last_name": existing_patient.last_name,
        "phone": existing_patient.phone,
    }, headers=auth_headers)
    assert response.status_code == 409

async def test_create_patient_allow_duplicate_query_param_bypasses(client, auth_headers, existing_patient):
    response = await client.post(
        "/api/v1/patients?allow_duplicate=true",
        json={"first_name": existing_patient.first_name, "last_name": existing_patient.last_name, "phone": existing_patient.phone},
        headers=auth_headers,
    )
    assert response.status_code == 201

async def test_create_patient_without_write_permission_is_forbidden(client, auth_headers_without_write, existing_patient):
    response = await client.post("/api/v1/patients?allow_duplicate=true", json={...}, headers=auth_headers_without_write)
    assert response.status_code == 403
```

- [ ] **Step 2: Run to verify failure.**

- [ ] **Step 3: Implement in `router.py`** — add `allow_duplicate: bool = Query(default=False)`; pass `ctx.user_id` as `created_by_user_id` and `allow_duplicate` through to `PatientService.create_patient`; wrap the call:

```python
try:
    patient = await PatientService.create_patient(
        db, ctx.clinic_id, data.model_dump(exclude_unset=True),
        allow_duplicate=allow_duplicate, created_by_user_id=ctx.user_id,
    )
except DuplicatePatientError as exc:
    existing = await PatientService.get_patient(db, ctx.clinic_id, exc.match.patient_id)  # confirm this helper's exact name in service.py first
    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"A patient matching this name and phone already exists: {existing.full_name} (#{existing.patient_number}).")
```

Keep the message a plain string — the global `http_exception_handler` in `main.py:212-225` stringifies `detail`, and `frontend/app/utils/error.ts`'s `errorDetail` only reads a string `detail`; a dict would render as an unreadable Python repr on one side and get silently discarded on the other. Do not change either of those to work around this — the plain-string message already carries enough for a human to act on.

- [ ] **Step 4: Run tests.**

- [ ] **Step 5: Implement the frontend confirm-and-retry in `index.vue`** — in `createPatient`'s `catch` block, check `errorStatus(e) === 409`; show a confirm action (reuse this codebase's existing confirm pattern — check how e.g. `settings.departments.deleteConfirm` wires one before inventing a new mechanism) that resubmits with `allow_duplicate: true` added to the `api.post` call's `query`.

- [ ] **Step 6: Add the i18n keys this needs** (e.g. `patients.duplicateWarning`, `patients.createAnyway`) — fold into Task 12's locale-parity registration, don't register twice.

- [ ] **Step 7: Commit** (worktree-local)

```bash
git add backend/app/modules/patients/router.py backend/app/modules/patients/frontend/pages/patients/index.vue backend/tests/modules/patients/
git commit -m "feat: duplicate review (not rejection) on manual patient creation, audited via the event payload"
```

---

## Task 5: Lead conversion — same duplicate-review contract

**Files:**
- Modify: `backend/app/modules/leads/service.py:153-176` (`convert`)
- Modify: `backend/app/modules/leads/router.py:242-258` (`convert_lead`)
- Modify: `backend/app/modules/leads/frontend/components/leads/LeadConvertDrawer.vue`
- Test: wherever `LeadService.convert` / `POST /leads/{id}/convert` is already tested.

**Interfaces:**
- Consumes: `DuplicatePatientError` (Task 2). Same `allow_duplicate` contract as Task 4.

- [ ] **Step 1: Write the failing tests** — mirror Task 4's three tests against `POST /api/v1/leads/{id}/convert`.
- [ ] **Step 2: Run to verify failure.**
- [ ] **Step 3: Implement** — `LeadService.convert(db, clinic_id, lead, patient_data, *, allow_duplicate: bool = False, created_by_user_id: UUID | None = None)` passes both through to `create_patient`; `convert_lead` router gains the same `allow_duplicate` query param + `DuplicatePatientError` → 409 handling as Task 4, passing `ctx.user_id`.
- [ ] **Step 4: Run tests.**
- [ ] **Step 5: Wire `LeadConvertDrawer.vue`** with the same confirm-and-retry pattern Task 4 settled on — reuse it, don't reimplement.
- [ ] **Step 6: Commit** (worktree-local)

```bash
git add backend/app/modules/leads/ backend/tests/modules/leads/
git commit -m "fix: lead conversion inherits the shared duplicate-review contract"
```

---

## Task 6: migration_import — silence bulk sends, and give duplicate matches an explicit, non-fatal branch

**Files:**
- Modify: `backend/app/modules/migration_import/mappers/patient.py:266`
- Test: `backend/tests/modules/migration_import/` (whichever file covers the patient mapper)

**Interfaces:**
- Consumes: `suppress_triggered_notifications` (Task 2), `DuplicatePatientError` (Task 2), `ImportWarning` (existing model, `migration_import/models.py:201-218`).
- Preserves: the mapper's own `ctx.resolver`-based idempotency is completely untouched — this task only adds a branch for the *new* failure mode Task 2 introduces (a phone+name match against a *different* canonical record), which could not occur before this plan.

**Critical correctness requirement added in this revision**: `apply()`'s return value (the resolved `dentisflow_id` for this `canonical_uuid`) is what every *other* mapper in the job (treatments, payments, appointments, …) uses to attach its own records to the right patient, via `ctx.resolver`. Returning `None` on a duplicate match — as an earlier draft of this task did — would leave every dependent clinical/financial record for this legacy patient **unresolvable**: either silently dropped, or (worse) mis-associated if some other code path falls back to a wrong default. The correct behavior is the same one `apply()`'s own existing `if existing is not None: return existing` early-return already models for the ordinary re-run case: when a duplicate is found, resolve this `canonical_uuid` to the **matched, already-existing** patient, not to nothing.

- [ ] **Step 1: Write the failing tests** — a migration job whose source data contains two distinct legacy records sharing phone+name (not the same `canonical_uuid`) must: not abort the job; record exactly one `ImportWarning`; create only the first patient; and critically, **every dependent record for the second (duplicate) legacy record — e.g. a treatment or payment mapper that runs afterward and looks up this `canonical_uuid` via `ctx.resolver` — must resolve to the first (matched) patient's id, not fail to resolve and not attach to nothing.** Write this as an integration-style test that runs the patient mapper followed by at least one dependent mapper (e.g. the applied-treatment mapper) against fixture data referencing the duplicate's `canonical_uuid`, and asserts the resulting clinical record's `patient_id` equals the *first* patient's id. Also: run a migration job fixture against a clinic with `auto_send: true` + an active webhook subscription; assert zero `CommunicationMessage`/`WebhookDelivery` rows after the mapper runs.
- [ ] **Step 2: Run to verify failure.**
- [ ] **Step 3: Implement** — change line 266 to:

```python
try:
    patient = await PatientService.create_patient(
        ctx.db, ctx.clinic_id, data, suppress_triggered_notifications=True,
    )
    resolved_patient_id = patient.id
except DuplicatePatientError as exc:
    ctx.db.add(ImportWarning(
        job_id=ctx.job_id,
        entity_type="patient",
        source_id=source_id,
        severity="warning",
        code="patient.possible_duplicate",
        message=f"Posible paciente duplicado: este registro se ha asociado al paciente existente {exc.match.patient_id} ({exc.match.matched_on}) en lugar de crear uno nuevo.",
        raw_data={"matched_patient_id": str(exc.match.patient_id), "matched_on": exc.match.matched_on},
    ))
    resolved_patient_id = exc.match.patient_id
    patient = None  # no new Patient row — the rest of apply() below must not assume `patient` exists
```

(Same `ImportWarning(...)` shape `mappers/catalog.py:217-225` already uses.) The rest of `apply()` — the notes-absorption call and the final `ctx.resolver.set(...)` — must run unconditionally using `resolved_patient_id`, **not** only inside the success branch: `await ctx.resolver.set(entity_type="patient", canonical_uuid=canonical_uuid, source_system=source_system, dentisflow_table="patients", dentisflow_id=resolved_patient_id)`, then `return resolved_patient_id`. The notes-absorption call (`self._absorb_patient_notes(ctx, patient.id, ...)`) needs its argument changed to `resolved_patient_id` too — on a duplicate match, any free-text notes from the *duplicate* legacy record should still be absorbed onto the *matched* patient's chart rather than silently discarded, consistent with "never silently lose... dependent clinical... records."

- [ ] **Step 4: Run tests** — this test plus the full existing migration_import patient-mapper suite (no other behavior changes). Also run a realistic multi-hundred-row migration job fixture end to end and confirm it still completes without a new failure or a measurable slowdown from the per-row advisory lock (migration_import already commits incrementally per batch, not in one giant transaction — confirm this assumption against `service.py`'s actual `execute_in_background` before trusting that the lock is held only briefly per row, not for the whole job).
- [ ] **Step 5: Commit** (worktree-local)

```bash
git add backend/app/modules/migration_import/mappers/patient.py backend/tests/modules/migration_import/
git commit -m "fix: full-practice migration never triggers patient-facing sends, and reports a duplicate match as a warning instead of failing the job"
```

---

## Task 7: CSV import — full-name column, canonical phone normalization, the one authoritative duplicate check, silent suppression

**Files:**
- Modify: `backend/app/modules/patients/csv_import.py` (whole file touched; see below)
- Modify: `backend/app/modules/patients/router.py:117-158` (`import_patients_csv`)
- Test: `backend/tests/modules/patients/test_patient_csv_import.py` (extend)

**Interfaces:**
- Consumes: `normalize_phone_number_strict` (Task 1), `PatientService.find_potential_duplicate` (Task 2, used **unmodified** for the dry-run preview — see Global Constraints), `PatientService.create_patient(..., suppress_triggered_notifications=True, allow_duplicate=..., created_by_user_id=...)` (Task 2).
- Produces: `import_patients(db, clinic_id, rows, *, allow_duplicates: bool, created_by_user_id: UUID) -> tuple[list[Patient], int]` — `(created, skipped_count)`, replacing the current `import_patients(db, clinic_id, rows) -> list[Patient]`. `validate_patient_csv` gains a `clinic_country: str` parameter.

- [ ] **Step 1: Write the failing tests**

```python
# in test_patient_csv_import.py

def test_full_name_column_splits_into_first_and_last():
    content = b"full_name,phone\nAna Garcia,+34600111222\n"
    valid, errors, total, lines = validate_patient_csv(content, clinic_country="LB")
    assert valid[0].first_name == "Ana"
    assert valid[0].last_name == "Garcia"

def test_full_name_single_word_uses_placeholder_last_name():
    content = b"full_name,phone\nMadonna,+34600111222\n"
    valid, errors, total, lines = validate_patient_csv(content, clinic_country="LB")
    assert valid[0].last_name == "—"  # same placeholder migration_import uses

def test_phone_normalized_at_ingest_using_clinic_country():
    from app.core.phone import normalize_phone_number_strict
    content = b"first_name,last_name,phone\nAna,Garcia,03123456\n"
    valid, *_ = validate_patient_csv(content, clinic_country="LB")
    assert valid[0].phone == normalize_phone_number_strict("03123456", "LB")

def test_unnormalizable_phone_is_a_row_error_not_a_stored_guess():
    content = b"first_name,last_name,phone\nAna,Garcia,not-a-number\n"
    valid, errors, total, lines = validate_patient_csv(content, clinic_country="LB")
    assert valid == []
    assert len(errors) == 1
    assert "phone" in errors[0]["message"].lower()

async def test_intra_file_phone_and_name_repeat_uses_the_same_rule_as_database_matching(db_session, clinic):
    """Two rows in the same file sharing phone+name must be caught by the
    exact same tier the database check uses — not a separate, weaker
    national_id/email-only same-file rule."""
    content = b"first_name,last_name,phone\nAna,Garcia,+34600111222\nAna,Garcia,+34600111222\n"
    valid, errors, total, lines = validate_patient_csv(content, clinic_country="LB")  # 4-tuple here; Task 11 widens this to 5 and updates every call site including this one
    duplicates = await find_duplicate_lines(db_session, clinic.id, valid, lines, default_country="LB")
    assert len(duplicates) == 1
    assert duplicates[0]["matched_on"] == "phone+name"
    assert duplicates[0]["patient_id"] is None  # repeats an earlier row, not a database row

async def test_dry_run_and_commit_agree_on_the_same_duplicate(db_session, clinic):
    """The exact scenario Global Constraints forbids drifting apart on:
    one call to the shared matcher, used by both phases."""
    await PatientService.create_patient(db_session, clinic.id, {"first_name": "Ana", "last_name": "Garcia", "phone": "+34600111222"})
    content = b"first_name,last_name,phone\nAna,Garcia,+34600111222\n"
    valid, errors, total, lines = validate_patient_csv(content, clinic_country="LB")
    duplicates = await find_duplicate_lines(db_session, clinic.id, valid, lines, default_country="LB")
    assert duplicates[0]["matched_on"] == "phone+name"
    created, skipped = await import_patients(db_session, clinic.id, valid, allow_duplicates=False, created_by_user_id=clinic.id)
    assert created == []
    assert skipped == 1  # create_patient's own check skipped it, not a pre-filter

async def test_import_never_queues_notifications_or_webhooks(db_session, clinic, active_webhook_subscription):
    content = b"first_name,last_name,phone\n" + b"\n".join(f"P{i},Test,0312345{i}".encode() for i in range(1000)) + b"\n"
    valid, errors, total, lines = validate_patient_csv(content, clinic_country="LB")
    created, skipped = await import_patients(db_session, clinic.id, valid, allow_duplicates=False, created_by_user_id=clinic.id)
    assert len(created) == 1000
    assert (await db_session.execute(select(CommunicationMessage))).scalars().all() == []
    assert (await db_session.execute(select(WebhookDelivery))).scalars().all() == []
```

(The last test doubles as the backbone of Task 13's full verification, which extends it through the real HTTP endpoint instead of calling module functions directly.)

- [ ] **Step 2: Run to verify failure.**

- [ ] **Step 3: Implement in `csv_import.py`**

  - Add `"full_name"` handling: before the per-row `COLUMN_MAP` loop, if a row has a non-empty `full_name` value and no `first_name`/`last_name` values, split it:
    ```python
    def _split_full_name(raw: str) -> tuple[str, str]:
        parts = raw.strip().split(maxsplit=1)
        return (parts[0], parts[1]) if len(parts) == 2 else (parts[0], "—")
    ```
    and set `data["first_name"], data["last_name"] = _split_full_name(value)`. Update the header-presence check: valid headers are now "(`first_name` and `last_name`) or `full_name`" rather than the flat `REQUIRED_COLUMNS` tuple — still raising the same `CsvImportError` shape when neither combination is present.
  - Phone: `validate_patient_csv` gains `clinic_country: str`. After building each row's `data` dict and before `PatientCreate.model_validate(data)`, if `data.get("phone")`: call `normalize_phone_number_strict(data["phone"], clinic_country)`; if it returns a value, use it; if it returns `None`, append a row error (`{"row": line_number, "message": "phone: could not be validated as a real number for the clinic's configured country"}`) and skip adding this row to `valid` — same shape every other per-row error already uses.
  - `find_duplicate_lines(db, clinic_id, valid, lines, *, default_country: str) -> list[dict]`: delete the existing bespoke batch SQL (`_existing_patient_keys` and the hand-rolled national_id/email matching) entirely, **including the old "same_file" repeat detection** — it only compared national_id/email and must not survive as a second, weaker rule once `duplicate_match_reason` exists. Replace the body with, for each row in file order: first compare it against every **earlier** row already accepted from this same file by calling `PatientService.duplicate_match_reason(earlier_row_dict, this_row_dict, default_country=default_country)` — on a hit, report `{"row": line_number, "patient_id": None, "matched_on": match}` (keep `matched_on` as whichever tier string the predicate returned — `"same_file"` as a separate label is gone; the report now says e.g. `"phone+name"` for an in-file repeat too, which is more informative, not less, and the frontend's `matchedOnLabel` needs a small update accordingly, see Task 7 Step 3's frontend note below). Only if no earlier row matches, call `PatientService.find_potential_duplicate` against the database. This makes a same-file repeat and a same-file-vs-database match literally the same rule, which is the whole point of this correction — accept the O(n²) worst case for the in-file comparisons (n ≤ 1000, and most rows differ on name alone, so this is nowhere near the full 1000² in practice) plus the per-row DB query cost already accepted in the previous revision of this plan.
  - Rewrite `import_patients`:
    ```python
    async def import_patients(
        db: AsyncSession, clinic_id: UUID, rows: list[PatientCreate], *,
        allow_duplicates: bool, created_by_user_id: UUID,
    ) -> tuple[list[Patient], int]:
        created: list[Patient] = []
        skipped = 0
        for row in rows:
            try:
                created.append(await PatientService.create_patient(
                    db, clinic_id, row.model_dump(exclude_unset=True),
                    suppress_triggered_notifications=True,
                    allow_duplicate=allow_duplicates,
                    created_by_user_id=created_by_user_id,
                ))
            except DuplicatePatientError:
                skipped += 1
        return created, skipped
    ```
  - Frontend: `import.vue`'s `matchedOnLabel` currently has a dedicated `"same_file"` branch — that literal value no longer exists (an in-file repeat now reports the real tier, e.g. `"phone+name"`, same as a database match). Change `matchedOnLabel` to branch on `dup.patient_id === null` *first* (meaning "repeats an earlier row in this file," regardless of which tier), falling back to the existing per-tier labels only when `patient_id` is set; update the `patients.import.matchedOn.sameFile` i18n key's usage accordingly (the key itself can stay, just reused as the "repeats an earlier row" prefix rather than a whole separate label) — fold this into Task 12's i18n pass rather than touching locale files twice.
  - In `router.py`'s `import_patients_csv`: pass `ctx.user_id` as `clinic_country`'s sibling param through to `validate_patient_csv` (read from `ctx.clinic.settings.get("country") or "LB"` — confirm `ctx` exposes the clinic row directly, or fetch it, matching whatever this router file's existing convention is for reading clinic settings) and drop the `to_create`/`dup_lines` pre-filter at commit time entirely — call `created, skipped = await import_patients(db, ctx.clinic_id, valid, allow_duplicates=allow_duplicates, created_by_user_id=ctx.user_id)` directly over every valid row when `not dry_run`. The dry-run branch still calls `find_duplicate_lines` to build the preview the user sees before confirming.

- [ ] **Step 4: Run tests** — `cd backend && python -m pytest tests/modules/patients/test_patient_csv_import.py -v` — all PASS, including every pre-existing test.

- [ ] **Step 5: Commit** (worktree-local)

```bash
git add backend/app/modules/patients/csv_import.py backend/app/modules/patients/router.py backend/tests/modules/patients/test_patient_csv_import.py
git commit -m "feat: full-name column, canonical phone normalization, one authoritative duplicate check, silent suppression in CSV import"
```

---

## Task 8: Minimal `PatientImportLog`

**Files:**
- Modify: `backend/app/modules/patients/models.py` (new `PatientImportLog`)
- Create: `backend/app/modules/patients/migrations/versions/pat_0006_patient_import_log.py` (`down_revision = "pat_0005"`)
- Modify: `backend/app/modules/patients/schemas.py` (new `PatientImportLogResponse`)
- Modify: `backend/app/modules/patients/router.py` (new `GET /import.csv/history`, write a row from `import_patients_csv` on every non-dry-run call)
- Test: `backend/tests/modules/patients/test_patient_csv_import.py` (extend)

**Interfaces:**
- Produces: `PatientImportLog` — `id: UUID`, `clinic_id: UUID` (indexed), `source: str` ("csv" | "xlsx"), `total_rows: int`, `created_count: int`, `skipped_count: int`, `error_count: int`, `performed_by_user_id: UUID`, `created_at` (from `TimestampMixin`). `GET /api/v1/patients/import.csv/history` — `patients.write`-gated, `PaginatedApiResponse[PatientImportLogResponse]`, newest first.

- [ ] **Step 1: Write the failing tests**

```python
async def test_commit_writes_an_import_log_row(client, auth_headers, db_session):
    # upload + commit a small valid CSV (dry_run=false)
    ...
    rows = (await db_session.execute(select(PatientImportLog))).scalars().all()
    assert len(rows) == 1
    assert rows[0].source == "csv"

async def test_dry_run_does_not_write_a_log_row(client, auth_headers, db_session):
    # same upload, dry_run=true (default)
    rows = (await db_session.execute(select(PatientImportLog))).scalars().all()
    assert rows == []

async def test_import_history_endpoint_returns_newest_first(client, auth_headers):
    response = await client.get("/api/v1/patients/import.csv/history", headers=auth_headers)
    assert response.status_code == 200

async def test_a_mid_batch_failure_rolls_back_both_patients_and_the_log_row(client, auth_headers, db_session, monkeypatch):
    """Transactional consistency: the created patients and the
    PatientImportLog row for one request must commit together or not at
    all — an unexpected failure partway through must never leave a
    PatientImportLog claiming N created while fewer than N (or a
    different N) are actually visible in Patient."""
    from app.modules.patients import service as patients_service
    calls = {"n": 0}
    original = patients_service.PatientService.create_patient
    async def _fail_on_third_row(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("simulated mid-batch failure")
        return await original(*args, **kwargs)
    monkeypatch.setattr(patients_service.PatientService, "create_patient", _fail_on_third_row)

    content = "first_name,last_name,phone\n" + "\n".join(f"P{i},Test,031234{i:03d}" for i in range(5)) + "\n"
    response = await client.post(
        "/api/v1/patients/import.csv?dry_run=false",
        files={"file": ("patients.csv", content.encode(), "text/csv")}, headers=auth_headers,
    )
    assert response.status_code >= 500  # the unhandled error must surface, not be silently swallowed
    assert (await db_session.execute(select(Patient).where(Patient.first_name.like("P%")))).scalars().all() == []
    assert (await db_session.execute(select(PatientImportLog))).scalars().all() == []
```

- [ ] **Step 2: Run to verify failure.**

- [ ] **Step 3: Implement** — model + migration (copy `pat_0005`'s structure for the revision header), schema, and in `import_patients_csv`, after a non-dry-run commit: `db.add(PatientImportLog(clinic_id=ctx.clinic_id, source="csv", total_rows=total, created_count=len(created), skipped_count=skipped, error_count=len(errors), performed_by_user_id=ctx.user_id))`. New `GET` route with `select(PatientImportLog).where(clinic_id=...).order_by(created_at.desc())`, same pagination convention as every other list endpoint in this file.

- [ ] **Step 4: Run migration + tests.** Before trusting the new mid-batch-failure test, confirm `get_db`'s own exception handling (`app/core/db.py` or wherever this app's `get_db` dependency lives) actually rolls back the session on an unhandled exception — this is almost certainly already the case (it is the standard shape for this kind of dependency, and this plan does not intend to change that contract), but confirm it directly rather than assuming, since this is the mechanism the whole test leans on.

- [ ] **Step 5: Commit** (worktree-local)

```bash
git add backend/app/modules/patients/models.py backend/app/modules/patients/migrations/versions/pat_0006_patient_import_log.py backend/app/modules/patients/schemas.py backend/app/modules/patients/router.py backend/tests/modules/patients/test_patient_csv_import.py
git commit -m "feat: minimal PatientImportLog + history endpoint"
```

---

## Task 9: Client-side error-report download, with formula-injection protection

No new backend endpoint — the dry-run report's `errors` array is already in the browser after `check()`; generate the CSV client-side, same pattern `csvImportTemplate()`/`downloadTemplate()` already use.

**Files:**
- Modify: `backend/app/modules/patients/frontend/composables/usePatientCsvImport.ts`
- Modify: `backend/app/modules/patients/frontend/pages/patients/import.vue`
- Test: `frontend/tests/patients/patientCsvImport.test.ts`

**Interfaces:**
- Produces: `errorReportCsv(report: PatientImportReport): string` — header `row,message`, one line per `report.errors` entry, formula-injection-safe.

- [ ] **Step 1: Write the failing tests**

```typescript
it('builds a downloadable CSV from the report errors', async () => {
  const { errorReportCsv } = await import('#module-layers/patients/frontend/composables/usePatientCsvImport')
  const csv = errorReportCsv({ total: 1, valid: 0, created: 0, skipped: 0, errors: [{ row: 2, message: 'first_name: required' }], duplicates: [] })
  expect(csv).toBe('row,message\n2,"first_name: required"\n')
})

it('neutralizes a formula-injection-looking message before writing it', async () => {
  const { errorReportCsv } = await import('#module-layers/patients/frontend/composables/usePatientCsvImport')
  const csv = errorReportCsv({ total: 1, valid: 0, created: 0, skipped: 0, errors: [{ row: 2, message: '=cmd|/C calc|' }], duplicates: [] })
  expect(csv).toContain("'=cmd")  // leading apostrophe defuses it in Excel/Sheets, same convention as every other CSV-export formula-injection fix
  expect(csv).not.toMatch(/^2,"=cmd/m)
})
```

- [ ] **Step 2: Run to verify failure.**
- [ ] **Step 3: Implement `errorReportCsv`** — quote-escape `message` (double any embedded `"`), and before quoting, if the message's first character is one of `= + - @` (or a tab, which some spreadsheet parsers also treat as a formula lead-in), prepend a single `'`.
- [ ] **Step 4: Wire a "Download error report" `UButton` in `import.vue`'s errors section**, visible when `report.errors.length`, calling the same Blob-download pattern `downloadTemplate()` already uses.
- [ ] **Step 5: Run tests.**
- [ ] **Step 6: Commit** (worktree-local)

```bash
git add backend/app/modules/patients/frontend/composables/usePatientCsvImport.ts backend/app/modules/patients/frontend/pages/patients/import.vue frontend/tests/patients/patientCsvImport.test.ts
git commit -m "feat: downloadable, formula-injection-safe error-report CSV"
```

---

## Task 10: Minimal import-history panel (frontend)

**Files:**
- Modify: `backend/app/modules/patients/frontend/composables/usePatientCsvImport.ts` (fetch history)
- Modify: `backend/app/modules/patients/frontend/pages/patients/import.vue` (render it)
- Test: `frontend/tests/patients/patientCsvImport.test.ts`

**Interfaces:**
- Consumes: `GET /api/v1/patients/import.csv/history` (Task 8).

- [ ] **Step 1: Write the failing test** — composable fetches the history endpoint, same paginated-list convention every other list composable in this codebase already uses (check `usePatients`'s own list-fetch before inventing a new shape).
- [ ] **Step 2: Run to verify failure.**
- [ ] **Step 3: Implement** — a small `history` ref + `fetchHistory()` in the composable; a collapsed `UCard`/table in `import.vue` below the upload card, showing date, source, created/skipped/error counts, newest first. Build it with the same `UCard`/grid components the rest of the page already uses so RTL and mobile layout are inherited for free — no fixed-direction (`ml-`/`mr-`) or fixed-width classes.
- [ ] **Step 4: Run tests.**
- [ ] **Step 5: Commit** (worktree-local)

```bash
git add backend/app/modules/patients/frontend/
git commit -m "feat: minimal import-history panel on the CSV import page"
```

---

## Task 11: Server-side column mapping — shared by CSV and (once Task 15 lands) Excel

Column mapping is implemented server-side, not as a client-side text rewrite — this is what lets Task 15 reuse it unchanged for a binary `.xlsx` file, where there is no "rewrite the header line" equivalent on the client.

**Files:**
- Modify: `backend/app/modules/patients/csv_import.py` (`validate_patient_csv` gains `column_mapping`; `PatientImportReport`-adjacent dry-run response gains `detected_headers`)
- Modify: `backend/app/modules/patients/router.py` (`import_patients_csv` accepts an optional `column_mapping` form field)
- Modify: `backend/app/modules/patients/frontend/composables/usePatientCsvImport.ts`
- Modify: `backend/app/modules/patients/frontend/pages/patients/import.vue`
- Test: `backend/tests/modules/patients/test_patient_csv_import.py`, `frontend/tests/patients/patientCsvImport.test.ts`

**Interfaces:**
- Produces: `validate_patient_csv(content, *, clinic_country, column_mapping: dict[str, str] | None = None) -> tuple[valid, errors, total, lines, detected_headers: list[str] | None]` — when `column_mapping` is `None` and the file's headers don't already satisfy the "known columns or full_name" contract, `detected_headers` carries the raw header list for the caller to show a mapping UI for, and `valid`/`errors` are empty (nothing can be validated yet). When `column_mapping` is supplied, headers are renamed via the mapping before the existing per-row logic runs, and `detected_headers` is `None`.

- [ ] **Step 1: Write the failing tests**

```python
def test_unmapped_headers_return_detected_headers_and_no_rows():
    content = b"Name,Phone\nAna Garcia,+34600111222\n"
    valid, errors, total, lines, detected = validate_patient_csv(content, clinic_country="LB")
    assert detected == ["Name", "Phone"]
    assert valid == []

def test_column_mapping_renames_headers_before_validation():
    content = b"Name,Phone\nAna Garcia,+34600111222\n"
    valid, errors, total, lines, detected = validate_patient_csv(
        content, clinic_country="LB", column_mapping={"Name": "full_name", "Phone": "phone"},
    )
    assert detected is None
    assert valid[0].first_name == "Ana"

def test_column_mapping_rejects_two_source_columns_aimed_at_the_same_target():
    """Prevents a silent overwrite: 'Phone1'->phone and 'Phone2'->phone
    would otherwise let whichever header csv.DictReader iterates last
    quietly win, discarding the other column's data with no signal."""
    content = b"Phone1,Phone2\n+34600111222,+34699888777\n"
    with pytest.raises(CsvImportError, match="Phone1.*Phone2|Phone2.*Phone1"):
        validate_patient_csv(content, clinic_country="LB", column_mapping={"Phone1": "phone", "Phone2": "phone"})

def test_column_mapping_rejects_an_unrecognized_target_field():
    content = b"Name\nAna Garcia\n"
    with pytest.raises(CsvImportError, match="not_a_real_field"):
        validate_patient_csv(content, clinic_country="LB", column_mapping={"Name": "not_a_real_field"})
```

```typescript
it('shows a mapping step when the server reports detected_headers', async () => {
  // check() response includes detected_headers → composable surfaces it, page renders the mapping UI
  ...
})
```

- [ ] **Step 2: Run to verify failure.**
- [ ] **Step 3: Implement** — in `validate_patient_csv`, after reading `headers`, check the existing "known columns or full_name" condition; if it fails and no `column_mapping` was given, return early with `detected_headers = headers` and empty `valid`/`errors`. If `column_mapping` is given, **validate it before applying it**: (a) every value must be one of `CSV_IMPORT_COLUMNS`/`COLUMN_MAP`'s keys plus `"full_name"` — raise `CsvImportError` naming the first unrecognized value otherwise; (b) `column_mapping`'s values must contain no duplicates (two source headers aimed at the same target field would silently let whichever one `dict`-comprehension processes last overwrite the other with zero signal) — raise `CsvImportError` naming both colliding source headers otherwise. Only once both checks pass, apply it to the raw row dict's keys (`{column_mapping.get(h, h): v for h, v in raw_row.items()}`) before the rest of the existing per-row loop, unchanged. Thread `detected_headers` through `PatientImportReport`'s dry-run response and the router's `dry_run` branch (`column_mapping` arrives as an optional JSON-encoded form field alongside `file`).

  Add `detected_headers` to the `PatientImportReport` schema/TS type as **optional** (`detected_headers?: string[] | null`, Pydantic `detected_headers: list[str] | None = None`) — Task 9's pre-existing report-shaped test literals must keep working untouched; only the function's positional tuple return is a hard, unavoidable breaking change (see below), the object-shaped report schema does not need to be.

  **`validate_patient_csv`'s return shape grows from a 4-tuple to a 5-tuple** (`valid, errors, total, lines, detected_headers`). Update every existing call site to unpack five values, not four — this includes every test Task 7 added (`test_full_name_column_splits_into_first_and_last`, `test_phone_normalized_at_ingest_using_clinic_country`, `test_unnormalizable_phone_is_a_row_error_not_a_stored_guess`, `test_intra_file_phone_and_name_repeat_uses_the_same_rule_as_database_matching`, `test_dry_run_and_commit_agree_on_the_same_duplicate`, `test_import_never_queues_notifications_or_webhooks`) and the router's own call in `import_patients_csv`. Do this as the first part of this step, before writing this task's own new tests, so the suite is green on the old shape's removal before adding the new behavior on top of it.
- [ ] **Step 4: Implement the frontend** — `check()` in the composable passes through an optional `columnMapping` param; `import.vue`, on seeing `detected_headers` in the response, renders one `USelect` per detected header (options = the known column names + "ignore this column") and a confirm action that re-calls `check()` with the chosen mapping. Same responsive/RTL note as Task 10.
- [ ] **Step 5: Run tests.**
- [ ] **Step 6: Commit** (worktree-local)

```bash
git add backend/app/modules/patients/csv_import.py backend/app/modules/patients/router.py backend/app/modules/patients/frontend/ backend/tests/modules/patients/ frontend/tests/patients/
git commit -m "feat: server-side column mapping for CSV import, reusable by Excel"
```

---

## Task 12: i18n — register every new string

**Files:**
- Modify: `frontend/i18n/locales/en.json`, `fr.json`, `ar.json` (new `patients.import.*`, `patients.duplicateWarning`, `patients.createAnyway` keys from Tasks 4, 9, 10, 11)
- Modify: `frontend/tests/i18n/locale-parity.test.ts`

**Interfaces:**
- Consumes: the exact key names Tasks 4/9/10/11 used in their `t(...)` calls — collect them before writing Step 2 rather than guessing.

- [ ] **Step 1: Confirm the locale-parity test currently passes** — `cd frontend && npx vitest run tests/i18n/locale-parity.test.ts` (baseline, before adding any key).
- [ ] **Step 2: Add every new key to `en.json`; write real French and Arabic (RTL-correct) translations in `fr.json`/`ar.json`** — same `patients.import.*` nesting the existing keys already use.
- [ ] **Step 3: Register a new exception set, same mechanism as every other batch in the file (e.g. `QUIET_HOURS_KEYS`)**:
  ```typescript
  const PATIENT_IMPORT_KEYS = new Set([
    'patients.duplicateWarning', 'patients.createAnyway',
    // ...every other new key from Tasks 4/9/10/11, listed exactly
  ])
  ```
  Append `PATIENT_IMPORT_KEYS` into every existing `union(...)` call for `host/de.json`, `host/es.json`, `host/hi.json`, `host/hu.json`, `host/it.json`, `host/pl.json`, `host/pt.json`, `host/ta.json`, `host/te.json` — do not create a new map entry.
- [ ] **Step 4: Run the full test** — `cd frontend && npx vitest run tests/i18n/locale-parity.test.ts` — expected: PASS.
- [ ] **Step 5: Commit** (worktree-local)

```bash
git add frontend/i18n/locales/en.json frontend/i18n/locales/fr.json frontend/i18n/locales/ar.json frontend/tests/i18n/locale-parity.test.ts
git commit -m "i18n: patient-import keys in en/fr/ar, registered as a translator-pending exception elsewhere"
```

---

## Task 13: Verification — non-Excel paths (Excel gets its own pass in Task 16)

**Files:**
- Test: `backend/tests/modules/patients/test_patient_import_verification.py` (new)

**Interfaces:**
- Consumes: Tasks 1–12. Exercises the real HTTP endpoint, not bare module functions.

- [ ] **Step 1: Write the failing tests**

```python
async def test_1000_row_import_sends_zero_external_communications(client, auth_headers, clinic, db_session, active_webhook_subscription):
    # Every notification type auto_send=True, deliberately — suppression must override this, not depend on it.
    for row in (await db_session.execute(select(NotificationSettings).where(...))).scalars().all():
        ...  # set every type's auto_send True via the existing settings service, not raw SQL
    content = "first_name,last_name,phone\n" + "\n".join(f"P{i},Test,0312345{i}" for i in range(1000)) + "\n"
    files = {"file": ("patients.csv", content.encode(), "text/csv")}
    response = await client.post("/api/v1/patients/import.csv?dry_run=false", files=files, headers=auth_headers)
    assert response.status_code == 200
    report = response.json()["data"]
    assert report["created"] == 1000
    assert (await db_session.execute(select(CommunicationMessage))).scalars().all() == []
    assert (await db_session.execute(select(WebhookDelivery))).scalars().all() == []
    patients = (await db_session.execute(select(Patient).where(Patient.clinic_id == clinic.id))).scalars().all()
    assert len(patients) == 1000  # internal processing still happened
    log = (await db_session.execute(select(PatientImportLog).where(PatientImportLog.clinic_id == clinic.id))).scalar_one()
    assert log.created_count == 1000

async def test_import_never_reports_another_clinics_patient_as_a_duplicate(client, auth_headers, other_clinic_patient):
    """Tenant isolation."""
    ...

async def test_import_requires_patients_write_permission(client, auth_headers_without_write):
    response = await client.post("/api/v1/patients/import.csv", files={...}, headers=auth_headers_without_write)
    assert response.status_code == 403

async def test_duplicate_override_is_actually_persisted_in_the_activity_journal_with_the_real_actor(client, auth_headers, authenticated_user, existing_patient):
    """End-to-end proof of the "audited" requirement: this runs through
    the real app, so activity_journal's own event-bus subscription is
    really registered (unlike the unit test in Task 2, which only proves
    the payload shape) — a row must actually land in its table."""
    response = await client.post(
        "/api/v1/patients?allow_duplicate=true",
        json={"first_name": existing_patient.first_name, "last_name": existing_patient.last_name, "phone": existing_patient.phone},
        headers=auth_headers,
    )
    assert response.status_code == 201
    new_patient_id = response.json()["data"]["id"]
    # Confirm the exact query param names GET /activity_journal supports
    # (router.py) before finalizing this call — event_type/patient_id are
    # this plan's best guess from its CLAUDE.md, not verified against the
    # router's actual Query() parameters. activity_journal.read defaults
    # to admin-only, so auth_headers here must belong to an admin fixture.
    journal_response = await client.get(
        f"/api/v1/activity_journal?event_type=patient.created&patient_id={new_patient_id}",
        headers=auth_headers,
    )
    entries = journal_response.json()["data"]
    assert len(entries) == 1
    assert entries[0]["actor_id"] == str(authenticated_user.id)
    assert entries[0]["payload"]["duplicate_override_of"] == str(existing_patient.id)

async def test_manual_and_csv_creation_race_on_the_same_identity(clinic_id):
    """Cross-path concurrency, not just CSV-vs-CSV: a manual create and a
    one-row CSV commit for the same identity, run concurrently via real
    independent connections (same pattern as Task 2's own concurrency
    test) — exactly one must succeed."""
    ...
```

- [ ] **Step 2: Run to verify failure** (should already pass if Tasks 1–12 are correctly implemented — this task is verification, not new production code; a failure here means a gap in an earlier task, not something to patch around in this file).
- [ ] **Step 3: If it fails, return to the specific earlier task whose behavior the failing assertion covers.**
- [ ] **Step 4: Run the full backend suite once** — `docker-compose exec backend python -m pytest -v` — confirm zero regressions anywhere else.
- [ ] **Step 5: Commit** (worktree-local)

```bash
git add backend/tests/modules/patients/test_patient_import_verification.py
git commit -m "test: verification — 1000-row import, zero external sends, cross-path concurrency, tenant isolation, authorization (non-Excel paths)"
```

---

## Task 14: Interim documentation — five of six implemented; Excel explicitly still pending

**Do not describe all six findings as closed in this task — Excel (Task 15) has not landed yet.**

**Files:**
- Modify: `backend/app/modules/patients/CLAUDE.md`, `backend/app/modules/migration_import/CLAUDE.md`, `backend/app/modules/notifications/CLAUDE.md`, `backend/app/modules/integrations/CLAUDE.md`, `backend/app/modules/telephony/CLAUDE.md`, `backend/app/modules/leads/CLAUDE.md` (if it documents `convert`'s contract)
- Modify: `docs/technical/DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md` (new `§Q.57`)
- Republish: the Outstanding Work artifact (via the `Artifact` tool, same file path)

**Interfaces:** none — prose only, after Tasks 1–13 are verified.

- [ ] **Step 1:** For each CLAUDE.md file, replace its "Known gaps, pending authorization" section (2026-12-08, §Q.56) with what shipped — file/line references to the real implementation. **Also correct `patients/CLAUDE.md`'s "Events emitted" table**, which still lists `patient.created`'s payload as only `patient_id`, `clinic_id` — Task 2 added `suppress_triggered_notifications`, `user_id` (when provided), and, on an override, `duplicate_override_of`/`duplicate_override_matched_on`. (Found during Task 2's review — ledgered as deferred to this step rather than fixed per-task.)
- [ ] **Step 2: Re-read `docs/technical/DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md` immediately before writing, not from memory of an earlier read** — the other terminal is actively working in this same repository and may have appended its own `§Q.5x` entry since this plan was written; append after whatever is currently there, under the next free number, rather than risk overwriting or renumbering a concurrent addition. Append `§Q.5x` (whatever that number turns out to be) to the report: five of the six findings implemented and verified (cite Task 13's tests); the sixth (Excel/`.xlsx` support) explicitly still pending — dependency security check + coordination with the other terminal, tracked as Task 15/16/17 of this plan, not yet started or not yet landed at the time this step runs.
- [ ] **Step 3:** Republish the Outstanding Work artifact with five of the six rows flipped to `implemented, verified`; leave the Excel row `pending` with a note pointing at this plan's Task 15.
- [ ] **Step 4: Report status to the product owner. Do not commit this task's doc changes without checking whether they want documentation committed separately from code** — documentation changes land outside the execution worktree's per-task review flow; confirm before adding them to any commit.

---

## Task 15: Excel (.xlsx) support — GATED on security check + coordination

**STOP before Step 0.** Two separate gates, both required:
1. **Dependency security check**: before proposing `openpyxl` to the other terminal, check its current PyPI release for known advisories (e.g. via `pip-audit`'s own advisory database, or the OSV API, run against the exact pinned version you intend to propose) — report the result, clean or not, as part of the coordination ask. Do not skip this because the package is "pure Python" — that is not the same as "no known vulnerabilities."
2. **Explicit coordination**: get the other terminal's/product owner's sign-off on both the dependency itself and the timing of the `pyproject.toml`/`uv.lock` write (so it doesn't land mid-conflict with their own remediation work) before touching either file.

**Files:**
- Modify: `backend/pyproject.toml`, `backend/uv.lock` (only after both gates clear)
- Modify: `backend/app/modules/patients/csv_import.py` (new `_parse_xlsx_rows`, dispatch by filename extension; refactor the per-row validation loop out of `validate_patient_csv` so both CSV and xlsx parsers feed the same loop)
- Modify: `backend/app/modules/patients/router.py` (accept `.xlsx` uploads on the same endpoint, with its own byte cap)
- Modify: `backend/app/modules/patients/frontend/composables/usePatientCsvImport.ts` / `import.vue` (`accept=".csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"`)
- Test: `backend/tests/modules/patients/test_patient_xlsx_import.py` (new)

**Interfaces:**
- Consumes: Task 11's `column_mapping`/`detected_headers` contract, Task 7's `normalize_phone_number_strict`, Task 2's `find_potential_duplicate` — all unchanged, all reused because the xlsx parser feeds the exact same `dict[str, str]` row shape CSV already produces. No separate column-mapping, duplicate-review, suppression, or import-history implementation for Excel — that would violate "preserve existing architecture" by creating a second one.
- Produces: `validate_patient_file(content: bytes, *, filename: str, clinic_country: str, column_mapping: dict[str, str] | None = None) -> tuple[valid, errors, total, lines, detected_headers, phone_format_warnings]` — same shape as Task 11's `validate_patient_csv` plus one new field: `phone_format_warnings: list[dict]` (`{"row": int, "message": str}`), populated **only** by the xlsx path (CSV text cells carry no such ambiguity) — see Step 3. `validate_patient_csv` itself grows a `phone_format_warnings` return slot too (always empty for CSV), so both functions share one return shape and the router/frontend don't need a format-specific branch.

**`PatientImportReport` (schema + frontend type) grows a `phone_format_warnings: list[CsvRowError]` field**, surfaced in the dry-run report the same way `errors`/`duplicates` already are — never blocking, never auto-rejected, just visible, because a numeric Excel phone cell that *does* normalize to something valid is still inherently ambiguous (Excel's own numeric typing may have already dropped a leading zero before this code ever sees the value, and there is no way to detect that after the fact) and must not be silently trusted as if it came from a text cell. **Add this field as optional (`phone_format_warnings?: CsvRowError[]`, Pydantic `phone_format_warnings: list[CsvRowError] = []`) specifically so Task 9's pre-existing `PatientImportReport`-shaped test literals keep typechecking/validating without being touched again** — the same reasoning Task 11's `detected_headers` field already follows, make both optional with an empty/`None` default.

**`validate_patient_csv`'s own return grows from the 5-tuple Task 11 left it at to a 6-tuple** (`..., detected_headers, phone_format_warnings`), since CSV rows now also flow through the one shared per-row loop this task factors out. **Update every call site Task 11 already updated to 5 values, one more time, to 6** — Task 7's five tests plus Task 11's two, plus `router.py`'s own call. Do this first, before writing this task's own new tests, same discipline Task 11 Step 3 used for its own tuple growth.

- [ ] **Step 0: Complete both gates above. Report the security-check result and the coordination outcome explicitly before writing any code.**

- [ ] **Step 1: Write the failing tests**

```python
MAX_XLSX_BYTES = 5 * 1024 * 1024  # spreadsheets compress; CSV's 1 MiB cap doesn't apply as-is — size this deliberately, document why, don't just reuse MAX_CSV_BYTES
MAX_XLSX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024  # total, across every entry in the zip
MAX_XLSX_ENTRY_UNCOMPRESSED_BYTES = 20 * 1024 * 1024  # any single entry
MAX_XLSX_COMPRESSION_RATIO = 100  # uncompressed:compressed, per entry — a legitimate spreadsheet's XML is nowhere near this; a zip bomb is

def test_xlsx_numeric_phone_cell_strips_trailing_zero_decimal_and_is_flagged_ambiguous():
    wb = _build_test_xlsx(headers=["first_name", "last_name", "phone"], rows=[["Ana", "Garcia", 34600111222]])
    valid, errors, total, lines, detected, warnings = validate_patient_file(wb.getvalue(), filename="patients.xlsx", clinic_country="LB")
    assert valid[0].phone  # normalized, not "34600111222.0"
    assert len(warnings) == 1  # numeric-typed cell — ambiguous regardless of whether it happened to validate

def test_xlsx_unnormalizable_numeric_phone_is_a_row_error_not_a_guess():
    wb = _build_test_xlsx(headers=["first_name", "last_name", "phone"], rows=[["Ana", "Garcia", 12]])
    valid, errors, total, lines, detected, warnings = validate_patient_file(wb.getvalue(), filename="patients.xlsx", clinic_country="LB")
    assert len(errors) == 1

def test_xlsx_text_typed_phone_cell_gets_no_ambiguity_warning():
    # a phone cell saved as text (e.g. "0470123456") carries no leading-
    # zero ambiguity — only numeric-typed cells do.
    wb = _build_test_xlsx(headers=["first_name", "last_name", "phone"], rows=[["Ana", "Garcia", "0470123456"]], phone_cell_type="text")
    valid, errors, total, lines, detected, warnings = validate_patient_file(wb.getvalue(), filename="patients.xlsx", clinic_country="LB")
    assert warnings == []

def test_xlsx_column_mapping_and_duplicate_review_match_csv_behavior():
    # same assertions as Task 11's CSV mapping test and Task 7's dry-run-vs-commit test, run against an .xlsx file
    ...

def test_xlsx_and_csv_share_the_same_suppression_behavior():
    # same assertions as Task 7's suppression test, run against an .xlsx file
    ...

def test_oversized_xlsx_upload_is_rejected_before_full_parse():
    huge = b"PK" + b"\x00" * (MAX_XLSX_BYTES + 1)
    with pytest.raises(CsvImportError):
        validate_patient_file(huge, filename="patients.xlsx", clinic_country="LB")

def test_malformed_xlsx_is_rejected_cleanly_not_a_500():
    with pytest.raises(CsvImportError):
        validate_patient_file(b"not actually a zip", filename="patients.xlsx", clinic_country="LB")

def test_xlsx_with_one_oversized_zip_entry_is_rejected_before_openpyxl_touches_it():
    bomb = _build_zip_with_one_entry_claiming_uncompressed_size(MAX_XLSX_ENTRY_UNCOMPRESSED_BYTES + 1)
    with pytest.raises(CsvImportError):
        validate_patient_file(bomb, filename="patients.xlsx", clinic_country="LB")

def test_xlsx_with_excessive_compression_ratio_is_rejected():
    # a small compressed payload claiming a huge uncompressed size —
    # the classic zip-bomb signature, caught by ratio alone even when
    # the claimed uncompressed size is under MAX_XLSX_ENTRY_UNCOMPRESSED_BYTES
    bomb = _build_zip_with_compression_ratio(MAX_XLSX_COMPRESSION_RATIO + 1)
    with pytest.raises(CsvImportError):
        validate_patient_file(bomb, filename="patients.xlsx", clinic_country="LB")

def test_xlsx_with_excessive_total_uncompressed_size_across_many_small_entries_is_rejected():
    # many entries, each individually under the per-entry cap, summing past the total cap
    bomb = _build_zip_with_many_entries(count=1000, each_uncompressed=MAX_XLSX_ENTRY_UNCOMPRESSED_BYTES // 10)
    with pytest.raises(CsvImportError):
        validate_patient_file(bomb, filename="patients.xlsx", clinic_country="LB")
```

- [ ] **Step 2: Run to verify failure.**

- [ ] **Step 3: Implement** — add `openpyxl` to `pyproject.toml` (coordinate the exact `uv lock` invocation timing with the other terminal). Refactor `validate_patient_csv`'s per-row validation loop out into a shared private function both `_parse_csv_rows` (today's `csv.DictReader`, extracted verbatim) and a new `_parse_xlsx_rows` feed into.

  **Zip-level safety check, run before `openpyxl` ever touches the file** — row limits alone are not a decompression-bomb defense (a malicious file can pack enormous rows well under any row-count cap), so inspect the zip container directly first:
  ```python
  import zipfile

  def _validate_xlsx_zip_safety(content: bytes) -> None:
      """Raises CsvImportError on anything that looks like a decompression
      bomb, before openpyxl (or anything else) decompresses a single byte
      beyond what this function itself reads to make that call."""
      try:
          zf = zipfile.ZipFile(io.BytesIO(content))
      except zipfile.BadZipFile:
          raise CsvImportError("File is not a valid .xlsx file")
      total_uncompressed = 0
      for info in zf.infolist():
          if info.file_size > MAX_XLSX_ENTRY_UNCOMPRESSED_BYTES:
              raise CsvImportError(f"'.xlsx' entry '{info.filename}' is larger than allowed when uncompressed")
          if info.compress_size > 0 and info.file_size / info.compress_size > MAX_XLSX_COMPRESSION_RATIO:
              raise CsvImportError(f"'.xlsx' entry '{info.filename}' has a suspicious compression ratio")
          total_uncompressed += info.file_size
          if total_uncompressed > MAX_XLSX_UNCOMPRESSED_BYTES:
              raise CsvImportError("'.xlsx' file is larger than allowed when uncompressed")
  ```
  `_parse_xlsx_rows(content: bytes) -> Iterator[tuple[dict[str, str], list[str]]]` (the second element of each yielded pair lists which column names in that row came from a numeric-typed cell, feeding the ambiguity-warning logic below):
  - Enforce the raw byte-size cap (`MAX_XLSX_BYTES`) first — cheapest check, rejects an absurdly large upload before even opening it as a zip.
  - Call `_validate_xlsx_zip_safety(content)` next — rejects a decompression bomb before `openpyxl` opens the workbook.
  - Only then `openpyxl.load_workbook(BytesIO(content), read_only=True, data_only=True)` (streaming, not a full in-memory tree) and abort (raise `CsvImportError`) as soon as the row count exceeds `MAX_CSV_ROWS` — a second, independent bound, kept in addition to the zip-level checks above, not instead of them.
  - Wrap the whole parse in a broad `except` that re-raises as `CsvImportError` — a corrupted/non-zip file must 422, not 500.
  - For each cell, track whether its openpyxl-reported type is numeric before stringifying:
    ```python
    def _xlsx_cell_to_str(value: object) -> tuple[str, bool]:
        """Returns (string_value, was_numeric_cell)."""
        if value is None:
            return "", False
        if isinstance(value, (int, float)):
            return (str(int(value)) if isinstance(value, int) or value.is_integer() else repr(value)), True
        return str(value).strip(), False
    ```
  - When the `phone` column's cell for a row `was_numeric_cell`, record `{"row": line_number, "message": "phone: stored as a number in the spreadsheet — leading digits may have been lost; please confirm this number is correct"}` into `phone_format_warnings`, **unconditionally** — whether or not the value goes on to normalize successfully. This is the "never silently accept ambiguous numeric phone values" requirement: successful normalization does not prove the leading-zero-loss didn't happen, so the warning is not gated on validity.

  `validate_patient_file(content, *, filename, clinic_country, column_mapping=None)` dispatches on `filename`'s extension to `_parse_csv_rows` (which always yields `was_numeric_cell=False`) or `_parse_xlsx_rows`, then runs the one shared validation loop (full-name split, phone normalization via `normalize_phone_number_strict`, column mapping) — identical code path for both formats from that point on, returning `phone_format_warnings` alongside the existing `valid, errors, total, lines, detected_headers`.

- [ ] **Step 4: Run tests** — including the full existing CSV suite, unchanged.

- [ ] **Step 5: Frontend** — widen the file input `accept`; add `phone_format_warnings` to the `PatientImportReport` TypeScript interface in `usePatientCsvImport.ts` and render it in `import.vue`'s report card as a distinct, non-blocking notice (visually different from `errors` — these rows *did* import, they just need a human glance), same list style as the existing errors/duplicates sections. No other new client logic, since column mapping (Task 11) already works server-side.

- [ ] **Step 6: i18n** — add the one or two new strings (e.g. "CSV or Excel file") through Task 12's mechanism.

- [ ] **Step 7: Commit** (worktree-local — still requires the product owner's separate go-ahead on the dependency-manifest change itself before this task even starts, per Step 0)

```bash
git add backend/pyproject.toml backend/uv.lock backend/app/modules/patients/ backend/tests/modules/patients/test_patient_xlsx_import.py frontend/i18n/locales/
git commit -m "feat: Excel (.xlsx) patient import, sharing the CSV pipeline's validation, column mapping, duplicate review and suppression logic"
```

---

## Task 16: Comprehensive final verification — all six findings, Excel included

**Files:**
- Test: `backend/tests/modules/patients/test_patient_import_verification.py` (extend — don't fork a second verification file)

**Interfaces:** Consumes Task 15. Re-runs Task 13's scenarios against `.xlsx` uploads, plus Excel-specific cases.

- [ ] **Step 1: Write the failing tests** — the `.xlsx` equivalents of Task 13's four tests (1000-row zero-external-comms, tenant isolation, authorization, cross-path concurrency), plus:
  ```python
  async def test_xlsx_zip_bomb_upload_is_rejected_by_the_real_endpoint(client, auth_headers):
      response = await client.post("/api/v1/patients/import.csv", files={"file": ("patients.xlsx", _zip_bomb_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}, headers=auth_headers)
      assert response.status_code == 422
  ```
- [ ] **Step 2: Run to verify failure** — same expectation as Task 13: a failure here means a gap in Task 15, return there rather than patching in this file.
- [ ] **Step 3: Run the full backend suite once more** — `docker-compose exec backend python -m pytest -v` — zero regressions, including every test from every earlier task in this plan, and specifically re-run (not just trust from earlier tasks) the real-concurrency tests from Task 2 and Task 13 (`test_concurrent_identical_creates_yield_exactly_one_success`, `test_manual_and_csv_creation_race_on_the_same_identity`) — these are exactly the tests a flaky rerun would catch and a "trust it passed once" approach would miss.

- [ ] **Step 4: Frontend acceptance — typecheck, build, and (honestly reported) browser verification.**
  - `cd frontend && npx vue-tsc --noEmit` (direct invocation, not the `npm run typecheck` wrapper — root CLAUDE.md already documents that wrapper's unrelated, pre-existing module-resolution quirk against `/module_layers`) — zero new type errors introduced by this plan's frontend changes. Pre-existing unrelated errors, if any, are not this plan's to fix — note them, don't silently absorb them into this task's scope either.
  - A production build: run whatever this repo's actual Nuxt production build command is (check `frontend/package.json`'s `scripts` — likely `nuxt build` or `npm run build`) and confirm it completes without error, including the `patients` module layer.
  - Browser verification: start the dev server and actually exercise the import page (upload a small CSV, see the dry-run report, confirm, see the result; trigger the column-mapping step with a mismatched header; trigger the duplicate-review step) per this project's standing UI-verification policy. If no headless browser is available in this environment (the pre-existing, already-documented Playwright/Chromium limitation — root CLAUDE.md, calendar_sync/CLAUDE.md, etc. — not a defect introduced by this plan), say so explicitly rather than claiming a check that didn't happen, and fall back to the strongest available evidence (direct `curl`/API-level checks of the same endpoints, matching the precedent those other CLAUDE.md sections already set for this exact limitation).
  - Run the full frontend test suite — `cd frontend && npx vitest run` — zero regressions, locale-parity included.

- [ ] **Step 5: Representative performance measurement.** Time a 1000-row CSV import and a 1000-row `.xlsx` import against this task's test fixtures (wall-clock around the existing `test_1000_row_import_sends_zero_external_communications`-style test and its `.xlsx` twin) and record the actual measured duration in this task's report. Compare against the ~8s baseline root CLAUDE.md already documents for 1000 rows pre-this-plan — the per-row advisory lock, the per-row duplicate check (now including intra-file comparisons), and phone normalization all add work per row, so some increase is expected; the point of this step is to know the real number, not to hit an arbitrary target. Flag it to the product owner if the measured time looks like it would meaningfully degrade the real-world experience of importing a large file (e.g. minutes, not single-digit seconds) rather than silently accepting it.

- [ ] **Step 6: Commit** (worktree-local)

```bash
git add backend/tests/modules/patients/test_patient_import_verification.py
git commit -m "test: comprehensive final verification across all six patient-import findings, including Excel"
```

---

## Task 17: Final documentation closure — all six findings, only after Task 16 passes

**Files:** same set as Task 14, plus whatever Task 15 touched.

- [ ] **Step 1:** Update every CLAUDE.md file touched in Task 15 the same way Task 14 updated the rest.
- [ ] **Step 2: Re-read the master reconciliation report fresh at this point too, same reason as Task 14 Step 2** — append the next free `§Q.5x` after Task 14's own entry and anything the other terminal has added since (not a rewrite of Task 14's entry): all six findings implemented and verified, Excel included, citing Task 16's tests specifically. State plainly that this is the first point in the whole effort where all six are closed — Task 14's entry explicitly was not that point, and should not be read as having claimed it.
- [ ] **Step 3:** Republish the Outstanding Work artifact with the sixth row flipped to `implemented, verified` too.
- [ ] **Step 4: Report final status to the product owner, including the worktree branch and its full commit list, and explicitly ask before merging to `main`, pushing, or deploying anything.** Do not take any of those three actions on your own initiative, regardless of how clean the final review was.
