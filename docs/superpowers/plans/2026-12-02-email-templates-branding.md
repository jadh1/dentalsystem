# Email Templates, Branding & White-Label (SUB-F) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make clinic branding white-label-capable (parameterize the hardcoded "Powered by Dentisflow" footer), surface the already-existing template CRUD as preview/customize/restore-default, and close the plain-text-alternative gap across every maintained-locale template.

**Architecture:** Add one new boolean column to the existing `Clinic` model (core, not a module) that `base.html` reads to decide whether to render the platform footer block. No new template engine, no new settings system — reuses the existing Jinja2 environment, the existing `EmailTemplateCreate`/`Update`/`Response` CRUD already mounted at `/api/v1/notifications/templates`, and the existing `clinic_name`/`product_name` context-injection pattern already used by every handler.

**Tech Stack:** FastAPI, SQLAlchemy 2.0 (async), Alembic (core chain, no branch label), Jinja2, pytest.

**Spec:** Email Integration Plan (artifact, Dec 2 2026), §4 "Required backend changes", §6 "Required database migrations", §12 roadmap addendum in `docs/technical/BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md` (B17/B18 rows).

## Global Constraints

- Preserve every existing `en`/`fr`/`ar` translated string exactly — add missing content, never reword what exists.
- Do not touch the content of the 10 legacy locale directories (`de,es,hi,hu,it,pl,pt,pt-BR,ta,te`) — only `en`/`ar`/`fr` are maintained per this project's standing i18n policy.
- Jinja2 `autoescape=select_autoescape(["html","xml"])` stays as-is for `.html`; `.txt` files are plain text, never HTML-escaped.
- No push, deploy, release tag, or production activation. No commit without separate explicit authorization beyond this plan's approval.
- Cross-module FK/dependency rules from `CLAUDE.md` apply: a new column on `Clinic` (core, `backend/app/core/auth/models.py:77`) needs no `manifest.depends` entry anywhere since every module already depends on core implicitly; it lives in the core Alembic chain (`backend/alembic/versions/`, no `branch_labels`), following the exact precedent of `0004_clinic_legal_name.py`.
- RTL correctness (`base.html:2`'s `dir="{{ 'rtl' if locale == 'ar' else 'ltr' }}"`, and the RTL CSS block at `base.html:206-215`) must keep working after the footer change — verify, don't assume.

## Review Focus

- A clinic with `show_platform_footer=false` must still render a valid, non-empty footer area (its own `clinic_name`/`clinic_phone`/`clinic_address` block) — removing the platform line must not collapse the footer to nothing.
- An `ar`-locale email with the new conditional footer must still produce `dir="rtl"` output with the footer text right-aligned, not just "the English path still works."
- Restoring a template to default (`DELETE /templates/{id}`) when no custom override exists for that clinic must 404, not 204 — confirm the existing endpoint's actual behavior before assuming it already handles this.
- A new `.txt` sibling must render through the exact same `_render_template` fallback chain (`service.py:484-508`) as its `.html` counterpart — a typo in the locale directory name would silently fall back to `en` and ship the wrong language's plain-text body.
- Plain-text bodies must not leak raw Jinja/HTML artifacts (stray `{{ }}`, `<br>`, entity-encoded characters) — each new `.txt` file needs an actual rendered-output assertion, not just "file exists."

---

## Task 1: Add the white-label branding flag to `Clinic`

**Files:**
- Modify: `backend/app/core/auth/models.py` (`Clinic` class, ~line 77)
- Create: `backend/alembic/versions/<next_rev>_clinic_branding_flag.py` (follow `0004_clinic_legal_name.py`'s exact structure — down_revision chains onto the current head, `branch_labels = None`)
- Test: `backend/tests/test_clinic_branding_flag.py`

**Interfaces:**
- Produces: `Clinic.show_platform_footer: bool`, server default `true`, nullable `False`. Consumed by Task 2 (template rendering) and by SUB-G's frontend settings screen (out of scope here — SUB-G reads this field through whatever clinic-settings endpoint already serializes `Clinic`, not a new endpoint).

- [ ] **Step 1: Write the failing model/migration test**

```python
async def test_clinic_defaults_to_showing_platform_footer(db_session, make_clinic):
    clinic = await make_clinic(db_session)
    assert clinic.show_platform_footer is True

async def test_clinic_can_disable_platform_footer(db_session, make_clinic):
    clinic = await make_clinic(db_session, show_platform_footer=False)
    assert clinic.show_platform_footer is False
```

- [ ] **Step 2: Run to verify it fails**

Run: `docker-compose exec backend python -m pytest tests/test_clinic_branding_flag.py -v`
Expected: FAIL — `TypeError: 'show_platform_footer' is an invalid keyword argument` (column doesn't exist yet).

- [ ] **Step 3: Add the column and write the migration**

Add `show_platform_footer: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")` to `Clinic`, same style as the existing `legal_name` column added in `0004_clinic_legal_name.py` — read that file first for the exact `op.add_column`/downgrade shape to mirror. Determine the correct `down_revision` by running `alembic heads` against the core chain (no branch label) at implementation time — do not hardcode a guess now, the chain may have moved since this plan was written.

- [ ] **Step 4: Run migration, then the test**

Run: `docker-compose exec backend python -m app.cli db upgrade`
Run: `docker-compose exec backend python -m pytest tests/test_clinic_branding_flag.py -v`
Expected: PASS.

- [ ] **Step 5: Run the full migration round-trip check**

Run: `docker-compose exec backend python -m pytest tests/test_alembic_model_parity.py tests/test_alembic_roundtrip.py -v` (exact test file names per this project's existing convention — confirm the actual file names via `ls backend/tests/test_alembic*` if these don't match, this project already has this exact check per its own CLAUDE.md "fresh database installation / existing migration" testing culture).
Expected: PASS — new column round-trips upgrade/downgrade/re-upgrade cleanly.

- [ ] **Step 6: Commit** (local only, no push — hold per authorization boundary; stage the diff and stop, do not run `git commit` until the user separately authorizes it)

---

## Task 2: Make `base.html`'s footer conditional

**Files:**
- Modify: `backend/templates/email/base.html:264-266`
- Modify: `backend/app/core/email/service.py` (`send_templated`, ~line 401) — context injection
- Test: `backend/tests/test_email_template_rendering.py` (new, or add to existing template-rendering test file if the SUB-D/audit trail identifies one — check `test_email_template_parity.py` first; this is rendering behavior, not parity, so a separate file is likely correct)

**Interfaces:**
- Consumes: `Clinic.show_platform_footer` (Task 1).
- Consumes: `send_templated(..., db, clinic_id)` already has both `db` and `clinic_id` available at every call site that matters (every handler in `notifications/handlers.py` already passes both) — the one documented exception is password reset, which intentionally has neither; for that path the platform footer always renders (identity-level, never white-labeled), which is already correct default behavior and needs no special-casing.
- Produces: `context["show_platform_footer"]` (bool), injected the same way `context["product_name"]` already is (`service.py:401`) — a single authoritative injection point, not something every caller sets individually.

- [ ] **Step 1: Write the failing rendering tests**

```python
async def test_platform_footer_renders_by_default(email_service_with_template_env):
    html = await render("welcome", locale="en", clinic_name="Test Clinic", show_platform_footer=True)
    assert "Powered by" in html
    assert "dentisflow.com" in html

async def test_platform_footer_suppressed_for_white_label_clinic(email_service_with_template_env):
    html = await render("welcome", locale="en", clinic_name="Test Clinic", show_platform_footer=False)
    assert "Powered by" not in html
    # the clinic's own footer block must still render — not an empty footer
    assert "Test Clinic" in html

async def test_platform_footer_suppressed_still_renders_rtl_correctly(email_service_with_template_env):
    html = await render("welcome", locale="ar", clinic_name="عيادة", show_platform_footer=False)
    assert 'dir="rtl"' in html
    assert "Powered by" not in html
```

(Exact test helper signature — `render(...)` above is illustrative; the implementer should call `email_service.send_templated` against a test double provider the way the existing `test_email_template_parity.py` already does, matching that file's actual fixture pattern rather than inventing a new one.)

- [ ] **Step 2: Run to verify failure**

Run: `docker-compose exec backend python -m pytest tests/test_email_template_rendering.py -v`
Expected: FAIL — `show_platform_footer` not in context, template always shows the footer (first two tests), third test fails on the missing-context `UndefinedError` or similar.

- [ ] **Step 3: Implement**

In `service.py`'s `send_templated`, where `context = {"product_name": settings.DENTISFLOW_PRODUCT_NAME, **context}` already sits (~line 401), add a second authoritative default: `context.setdefault("show_platform_footer", True)` — callers that already resolved a `Clinic` row and want to pass the real flag set `context["show_platform_footer"]` themselves before calling; callers that don't (password reset) get the safe default of `True`. In `base.html`, wrap lines 264-266 in `{% if show_platform_footer | default(true) %}`. Add one new handler-side responsibility: wherever a handler already builds `clinic_name` from a loaded `Clinic` row (e.g. `notifications/handlers.py:133,229,334,...` per the existing pattern), add `"show_platform_footer": clinic.show_platform_footer if clinic else True` alongside it — do this at every one of those existing sites, not just one, since the Review Focus item above requires every clinic-triggered email to respect its own clinic's setting, not just the ones touched first.

- [ ] **Step 4: Run tests, verify pass**

Run: `docker-compose exec backend python -m pytest tests/test_email_template_rendering.py -v`
Expected: PASS.

- [ ] **Step 5: Run the full existing email/notifications suite for regressions**

Run: `docker-compose exec backend python -m pytest tests/test_notifications.py tests/test_notifications_gateway.py tests/test_email_template_parity.py tests/modules/notifications/ -v`
Expected: all previously-passing tests still pass (no behavior change for clinics that never set the new flag — default `True` preserves current output byte-for-byte except the new conditional wrapper).

- [ ] **Step 6: Commit** (stage only, hold per authorization boundary)

---

## Task 3: Inventory and author missing plain-text alternatives (en/ar/fr)

**Files:**
- Create: 51 new `.txt` files under `backend/templates/email/{en,ar,fr}/*.txt` — one per `(locale, template_key)` pair currently missing one. Exact list (re-confirm against the live tree at implementation time, this plan's inventory may drift if SUB-E lands new templates first — re-run the inventory command below before starting):

```bash
for loc in en ar fr; do
  for f in backend/templates/email/$loc/*.html; do
    base=$(basename "$f" .html)
    [ -f "backend/templates/email/$loc/$base.txt" ] || echo "$loc/$base"
  done
done
```
  As of this plan's writing: 17 template keys × 3 locales = 51 files (`appointment_cancelled, appointment_confirmation, appointment_reminder, appointment_reschedule, budget_accepted, budget_reminder, budget_sent, copilot_morning_digest, credit_note_issued, invoice_sent, lab_order_status_changed, payment_recorded, prescription_issued, recall_reminder, staff_task_created, treatment_completed, welcome`). `password_reset`, `verifactu_cert_expiry`, `verifactu_record_rejected` already have `.txt` siblings in these three locales — skip them.
- Test: `backend/tests/test_email_template_parity.py` (extend — add a new assertion, not a new file, since this is exactly what that file's existing parity-checking machinery is for)

**Interfaces:**
- Consumes: the existing `_render_template(..., extension="txt", ...)` fallback chain (`service.py:484-508`) — no code change needed here, only new content files.
- Produces: nothing new consumed by other tasks — this is a content-authoring task.

- [ ] **Step 1: Write the failing parity test**

Add to `test_email_template_parity.py`: a new test asserting that for every `template_key` in the en/ar/fr reference set (the ones that already have a `.html` file in all three), a `.txt` sibling also exists in all three — following that file's existing pattern for how it currently checks `.html` set-equality (read the file first; mirror its actual assertion style rather than inventing a different one).

- [ ] **Step 2: Run to verify it fails**

Run: `docker-compose exec backend python -m pytest tests/test_email_template_parity.py -v`
Expected: FAIL, listing the 51 missing files.

- [ ] **Step 3: Author each `.txt` file**

For each of the 17 template keys, write a plain-text equivalent of the corresponding `.html` body in each of the three locales — same information (greeting, key facts/variables, call-to-action as a plain URL instead of a button, sign-off, clinic contact line), same Jinja2 variable names as the `.html` sibling (so `_render_template` passes the identical context dict to both), no HTML tags, no markdown. Use `password_reset.txt` (already existing in all three locales) as the house style reference for tone and structure. This step produces the file content directly — there is no signature or test to derive it from; the implementer writes real plain-text copy per locale, not a stripped-tag transform of the HTML (stripping tags produces garbled output for tables/buttons and is explicitly not acceptable here).

- [ ] **Step 4: Run the parity test again**

Run: `docker-compose exec backend python -m pytest tests/test_email_template_parity.py -v`
Expected: PASS.

- [ ] **Step 5: Write and run a no-leaked-markup rendering check**

```python
@pytest.mark.parametrize("template_key", [...])  # the 17 keys
@pytest.mark.parametrize("locale", ["en", "ar", "fr"])
async def test_txt_template_renders_without_jinja_or_html_artifacts(template_key, locale):
    rendered = await render_txt(template_key, locale, **minimal_fake_context_for(template_key))
    assert "{{" not in rendered and "{%" not in rendered
    assert "<" not in rendered  # no stray HTML tags
```

Run: `docker-compose exec backend python -m pytest tests/test_email_template_rendering.py -k txt -v`
Expected: PASS for all 51 combinations. `minimal_fake_context_for` needs one small fixture per template key providing its required variables — build this once, reuse across all three locales per key.

- [ ] **Step 6: Commit** (stage only, hold per authorization boundary)

---

## Task 4: Frontend-facing contract check for template preview/customize/restore-default (backend verification only — SUB-G builds the UI)

**Files:**
- Modify: none (verification task)
- Test: `backend/tests/modules/notifications/test_template_crud_contract.py` (new)

**Interfaces:**
- Produces: a confirmed, tested contract that SUB-G's frontend plan can build against without re-verifying the backend itself: `GET/POST/PUT/DELETE /api/v1/notifications/templates[/{id}]` (already implemented, `router.py:54-172`), where `DELETE` on a clinic's custom override is the "restore default" action (falls back to the system template for that `template_key`+`locale`), and `is_system=true` templates reject `PUT`/`DELETE` with 403.

- [ ] **Step 1: Write the contract tests**

```python
async def test_delete_custom_template_restores_system_default(client, auth_headers, clinic_id):
    # create a custom override, confirm GET returns it, DELETE it, confirm
    # a subsequent send renders the system default again (not an error)
    ...

async def test_cannot_delete_a_template_that_has_no_custom_override(client, auth_headers):
    # DELETE on a template_id that is_system=true must 403, not 204
    ...

async def test_preview_endpoint_exists_or_is_composable_from_existing_endpoints(client, auth_headers):
    # If no dedicated /preview endpoint exists, confirm GET /templates/{id}
    # returns enough (html_content/text_content fields) for a frontend to
    # render a preview client-side without a new backend endpoint.
    ...
```

- [ ] **Step 2: Run against current code**

Run: `docker-compose exec backend python -m pytest tests/modules/notifications/test_template_crud_contract.py -v`
Expected: first two tests PASS against existing code (confirms the audit's "CRUD already exists" finding is accurate); the third test's outcome determines whether SUB-G needs a new backend `/preview` endpoint or can build preview purely from existing `GET` response fields — record the actual result in this plan's own completion note, don't assume.

- [ ] **Step 3: If the third test shows `html_content`/`text_content` are already returned by `GET`, no backend change is needed — mark this task complete with that finding.** If they are NOT returned (e.g. list/get responses omit body content for payload-size reasons), add a minimal `GET /templates/{id}/preview` endpoint returning the rendered HTML with fake/sample context substituted for required variables, reusing `EmailService._render_template` directly — do not duplicate template-resolution logic.

- [ ] **Step 4: Run tests, verify pass**

Run: `docker-compose exec backend python -m pytest tests/modules/notifications/test_template_crud_contract.py -v`
Expected: PASS.

- [ ] **Step 5: Commit** (stage only, hold per authorization boundary)

---

## Dependencies for other subsystems

- SUB-G (frontend completion) depends on Task 1 (the `show_platform_footer` field must be serialized somewhere the clinic-settings frontend can read/write it — SUB-G's own plan must specify which existing clinic-settings endpoint gains this field, or add one; not decided here) and Task 4's contract finding (whether a `/preview` endpoint exists).
- SUB-E (workflow coverage) will add new template keys; Task 3's `.txt` inventory step must be re-run before SUB-E is considered complete for any new workflow, since this plan's 51-file list is a snapshot, not a standing invariant enforced automatically until the parity test from Task 3 Step 1 is in place — once it is, any new template missing a `.txt` sibling in en/ar/fr fails CI automatically.

## Rollback

- Task 1's migration is additive (new nullable-with-default column) — downgrade drops the column, no data loss beyond the flag itself.
- Tasks 2-4 are template/content/test changes with no schema impact — revert via git, no migration needed.
