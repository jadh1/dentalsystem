# Stage 2 (Communications Repair Program) — Manual Acceptance Checklist

Scenario-by-scenario human sign-off for email template preview and test-send
(`POST /templates/preview`, `POST /templates/test-send`), per the Stage 2 brief.
Automated test evidence (400+ backend tests, including 4 real-Mailpit deliveries) is already
recorded in `docs/technical/DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md` §Q.81 — this
checklist is the separate, human, in-browser confirmation that same report classifies as
**Pending**. Do not mark Stage 2 "done" from this checklist alone until every row below has a
filled-in **Actual result** and a **Pass/Fail**.

## Setup (once, before any scenario below)

1. `docker compose up -d` (or confirm `backend`/`frontend`/`db`/`mailpit` are already running).
2. Open Mailpit's own UI in a browser tab and leave it open throughout:
   `http://localhost:8025` (adjust if `MAILPIT_UI_PORT` differs locally).
3. Confirm this dev environment's email provider actually reaches Mailpit. **Closed, 2026-12-15:**
   the seeded demo clinic's `clinic_smtp_settings` row had `provider='disabled'` — not a deliberate
   admin choice, but `NotificationService.get_or_create_smtp_settings`'s own default the first time
   anything lazily created the row (`created_at == updated_at` to the microsecond confirmed it was
   never touched again). Fixed by pointing the row at this deployment's own global SMTP config
   (`provider=smtp`, `host=mailpit`, `port=1025`, `is_verified=true`) — both in the live database and
   in `backend/scripts/seed_demo.py` (new `seed_email_settings`, called from `main()` right after
   `seed_clinic`), so a fresh `./scripts/reset-db.sh && ./scripts/seed-demo.sh` lands in the same
   working state. Live-verified end to end: `GET /api/v1/integrations/health`'s `email` row now
   reports `state: "ok"`, `configured: true`, `verified: true`; a real `POST
   /templates/test-send` (`welcome`, `qa-item10@example.com`) was queued, dispatched, and arrived in
   Mailpit with the correct rendered subject ("Welcome to Dentisflow") and sample patient name. No
   further action needed before running scenarios 6, 7, 8, 9, 10, 17, 19 below.
4. Log in as `admin@demo.clinic` / `demo1234` at the frontend (`http://localhost:3000`).
5. Navigate to **Settings → Communications → Email Templates**.

---

### 1. Default (system) template preview

**Prerequisites:** Setup above. A template key with no clinic override yet (any key showing a
"System" badge, e.g. `welcome`).

1. Locale selector top-right → select **English**.
2. Find the `welcome` row (System badge). Click **Preview**.
3. Observe the preview modal.

**Expected:** Modal opens; Subject field shows "Welcome to Dentisflow"; HTML tab shows a
rendered email with a real patient name (sample data), no literal `{{ }}`; no "missing
variables" warning; Plain text tab shows readable text, not empty.

**Actual result:** _______________________________________________ **Pass / Fail**

---

### 2. Customized (overridden) template preview

**Prerequisites:** Scenario 1 passed.

1. Click **Customize** (or **Edit**) on the `welcome` row.
2. Change the Subject field to `Custom QA subject {{ patient_name }}` and Save.
3. Click **Preview** on the now-"Custom"-badged row.

**Expected:** Preview shows the saved custom subject with `{{ patient_name }}` rendered to the
sample name, not the literal braces — confirming preview resolves the active override, not the
system default.

**Actual result:** _______________________________________________ **Pass / Fail**

---

### 3. Unsaved draft preview (never persists)

**Prerequisites:** Scenario 2's override still in place.

1. Open the edit modal for `welcome` again.
2. Change the HTML body field to contain the literal text `DRAFT-ONLY-MARKER` — do **not** click
   Save.
3. Click the **Preview** button *inside the edit modal* (not the row-level one).
4. Close the preview, close the edit modal **without saving** (Cancel).
5. Re-open the edit modal for `welcome` and check its HTML body field.

**Expected:** Step 3's preview shows `DRAFT-ONLY-MARKER`. Step 5's re-opened form shows the
Scenario 2 content again, **not** `DRAFT-ONLY-MARKER` — proving the draft preview never wrote
anything.

**Actual result:** _______________________________________________ **Pass / Fail**

---

### 4. English, French, and Arabic preview

**Prerequisites:** Setup above.

1. Locale selector → **English**. Preview `appointment_confirmation`. Confirm the text reads in
   English.
2. Locale selector → **Français**. Preview `appointment_confirmation`. Confirm the text reads in
   French (e.g. "Confirmation de rendez-vous").
3. Locale selector → **العربية**. Preview `appointment_confirmation`. Confirm the text reads in
   Arabic.

**Expected:** All three render real, grammatically-sensible localized content — not the same
English text three times, not raw template keys.

**Actual result:** _______________________________________________ **Pass / Fail**

---

### 5. Arabic RTL rendering

**Prerequisites:** Scenario 4's Arabic preview.

1. With the **UI language still set to English** (do not switch the app's own language), open
   the Email Templates page, set the locale selector to **العربية**, and preview `welcome`.
2. Observe the preview pane's text direction.

**Expected:** The preview pane itself renders right-to-left (Arabic text flows right-to-left,
layout mirrors accordingly) even though the surrounding admin UI chrome stays left-to-right —
confirming the preview sets `dir` from the *template's* locale, not the admin's own UI language.

**Actual result:** _______________________________________________ **Pass / Fail**

---

### 6. HTML and plaintext template parity

**Prerequisites:** Setup above.

1. Preview any template (e.g. `invoice_sent`).
2. Switch from the HTML tab to the **Plain text** tab in the preview modal.

**Expected:** Plain-text tab shows real, readable content derived from the same data (patient
name, amounts) — not empty, not raw HTML tags.

**Actual result:** _______________________________________________ **Pass / Fail**

---

### 7. Clinic branding in preview

**Prerequisites:** The logged-in clinic has a logo and/or brand color configured under
**Settings → Clinic info** (set one now if not already present).

1. Preview any patient-facing template (e.g. `welcome`).

**Expected:** The rendered HTML includes the clinic's own logo and brand color, not the generic
Dentisflow wordmark/default color.

**Actual result:** _______________________________________________ **Pass / Fail**

---

### 8. Financial currency rendering

**Prerequisites:** Set the clinic's currency to something other than USD/EUR under
**Settings → Clinic info** (e.g. LBP), if not already.

1. Preview `invoice_sent`.

**Expected:** All monetary amounts in the preview show the clinic's actual configured currency
symbol/code (e.g. "LBP 150,000"), never a hardcoded €/$ regardless of this clinic's setting.

**Actual result:** _______________________________________________ **Pass / Fail**

---

### 9. Calendar attachment on appointment templates

**Prerequisites:** Setup above; completed Scenario 3's Setup step 3 (working email provider).

1. Send a test (Scenario 10 below) of `appointment_confirmation`.
2. In Mailpit's UI, open the delivered message.

**Expected:** The message carries a real `.ics` attachment (downloadable/openable), and the HTML
body shows "Google Calendar"/"Outlook.com" links.

**Actual result:** _______________________________________________ **Pass / Fail**

---

### 10. Test-send delivery through Mailpit

**Prerequisites:** Setup step 3 (working email provider → Mailpit) completed.

1. On any template row, click **Send test**.
2. Enter a recipient, e.g. `qa-manual-check@example.com`.
3. Click **Send**.
4. Watch for the success toast.
5. Switch to the Mailpit UI tab and refresh.

**Expected:** Success toast appears ("Test email queued for delivery" / localized equivalent).
Within a few seconds to ~1 minute, the message appears in Mailpit addressed to the entered
recipient, with the real rendered subject/body matching the template just sent.

**Actual result:** _______________________________________________ **Pass / Fail**

---

### 11. Delivery history shows test-sends, clearly identified

**Prerequisites:** Scenario 10 completed at least once.

1. Navigate to **Settings → Communications → Delivery log**.
2. Locate the row matching Scenario 10's send (by recipient/time/template).

**Expected:** The row appears in the real delivery log and is visibly distinguishable as a test
send (a "Test" badge or equivalent) — not indistinguishable from a real patient/staff
notification.

**Actual result:** _______________________________________________ **Pass / Fail**

---

### 12. Test-sends excluded from clinic/organization quota

**Prerequisites:** A clinic/organization with a low email quota, or a way to read the current
quota usage (platform admin / organization settings page, if accessible to this login).

1. Note the clinic's/organization's current email usage count (if visible in the UI; otherwise
   skip the before/after comparison and note that only the absence of a quota-exceeded error was
   observed).
2. Send several test emails (Scenario 10, repeated 3–5 times, respecting Scenario 13's rate
   limit).
3. Re-check the usage count, if visible.

**Expected:** Test-sends succeed regardless of quota state and do not move any visible
"emails sent this period" counter.

**Actual result:** _______________________________________________ **Pass / Fail**

---

### 13. Test-send rate limiting

**Prerequisites:** None beyond Setup.

1. Click **Send test** and submit it in quick succession more than 10 times within the same
   hour, for any template/recipient.

**Expected:** After some number of successful sends, further attempts show a clear "too many
test sends, try again later" error (not a generic/unlabeled failure, not a silent success).

**Actual result:** _______________________________________________ **Pass / Fail**

---

### 14. Invalid recipient is rejected

**Prerequisites:** None beyond Setup.

1. Click **Send test**.
2. Enter a malformed address, e.g. `not-an-email`.
3. Attempt to submit.

**Expected:** The form itself blocks submission (native/UI email validation) or the server
rejects it with a clear validation error — never silently "succeeds" with a bad address.

**Actual result:** _______________________________________________ **Pass / Fail**

---

### 15. Permission restrictions

**Prerequisites:** A second staff login whose role lacks `notifications.templates.write` (e.g. a
plain receptionist/hygienist account, or a custom role with only `notifications.templates.read`).

1. Log in as that restricted user.
2. Navigate to Email Templates. Confirm **Preview** is still available.
3. Attempt **Send test**.

**Expected:** Preview works (read-only capability). Send-test is either hidden/disabled for this
role, or the server rejects the attempt with a 403 surfaced as a clear error — never silently
allowed for a role that shouldn't have it.

**Actual result:** _______________________________________________ **Pass / Fail**

---

### 16. Cross-clinic isolation

**Prerequisites:** A second clinic with its own admin login and its own override for some
template key (create one if needed, e.g. override `budget_accepted` with distinctive text).

1. Log in as Clinic A's admin (the original demo clinic).
2. Preview `budget_accepted`.

**Expected:** Clinic A's preview never shows Clinic B's override text — resolves to Clinic A's
own override or the system default only.

**Actual result:** _______________________________________________ **Pass / Fail**

---

### 17. Provider failure handling

**Prerequisites:** Ability to temporarily misconfigure the email provider (e.g. stop the Mailpit
container, or point `EMAIL_SMTP_HOST` at an unreachable host) — **coordinate before doing this,
it affects shared dev infrastructure.**

1. With the provider broken, click **Send test** on any template.
2. Observe the result immediately, and the delivery log afterward.

**Expected:** The send attempt is clearly reported as queued, not falsely reported as
"delivered." The delivery log shows the row eventually as `failed` (or retried per the existing
retry policy), with a real error message — never a silent/invisible failure, and never a crash of
the settings page itself.

**Actual result:** _______________________________________________ **Pass / Fail**

---

### 18. Restoring a template to its system default

**Prerequisites:** Scenario 2's override on `welcome` still exists.

1. Click **Revert to system** (or equivalent) on the `welcome` row.
2. Preview `welcome` again.

**Expected:** Preview now shows the original system default content again (the custom subject
from Scenario 2 is gone); the row's badge returns to "System."

**Actual result:** _______________________________________________ **Pass / Fail**

---

### 19. Operational email rendering parity

**Prerequisites:** Ability to trigger one real operational notification (e.g. create a new
appointment to trigger `appointment_confirmation`, or create a new patient to trigger `welcome`)
for a patient whose email you control, plus Scenario 3's setup (working Mailpit delivery).

1. Preview the relevant template for the real patient/clinic context if possible, noting the
   rendered subject/currency/branding.
2. Trigger the real operational action (new appointment / new patient).
3. Check Mailpit for the resulting real (non-test) email.

**Expected:** The real operational email's subject, branding, currency, and overall content
match what preview showed for the same template/clinic/locale — proving preview, test-send, and
real operational delivery all render identically, per the one-shared-seam design.

**Actual result:** _______________________________________________ **Pass / Fail**

---

## Sign-off

| Scenario | Pass/Fail | Notes | Signed off by | Date |
|---|---|---|---|---|
| 1–19 | | | | |

Stage 2 may only be reclassified from **NEEDS TESTING** once every row above is filled in and
passing (or has an explicitly accepted, documented exception) — see
`docs/technical/DENTISFLOW_MASTER_SYSTEM_RECONCILIATION_REPORT.md` §Q.81.
