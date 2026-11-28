# Calendar Sync — Live OAuth Verification (Google + Microsoft Outlook)

Status: **in progress.** This document distinguishes, explicitly and
throughout, what was verified by direct, live execution from what was
verified only by code/configuration inspection or by the existing
mocked test suite. Nothing here claims live verification that didn't
actually happen. No real clinical appointments or unrelated personal
calendar events were touched — all testing uses a synthetic test
clinic/organization and, where appointments are involved, synthetic
appointment data created specifically for this verification.

**Credential rotation, confirmed**: the Google and Microsoft/Azure
credentials currently configured (`.env`, local-only, never committed —
confirmed gitignored) are not the ones originally pasted into this
conversation and flagged as exposed. Google: a new OAuth client,
confirmed by its own distinct creation timestamp. Microsoft: a new
Azure app registration (different Application ID/Object ID/Tenant ID
than any prior pasted values), with its account-type audience
corrected mid-session (confirmed by the user directly in the Azure
portal: "Any Entra ID Tenant + Personal Microsoft accounts") and
`MICROSOFT_CALENDAR_TENANT` set to `common` to match. Both pairs were
still typed into this chat, which is itself an exposure path
independent of anything done afterward — already disclosed once, not
re-litigated here, but the caveat stands for any future production use.

---

## 1. What's verified by direct execution, right now

- **Scope minimality** (explicitly requested): `backend/app/modules/
  calendar_sync/adapters/outlook.py`'s `SCOPE = "offline_access
  Calendars.ReadWrite"` — confirmed by reading the source, not
  assumed. The backend requests exactly these two scopes regardless of
  how many permissions are consented in the Azure app registration (the
  user confirmed 6 are configured there) — Azure's own consent list is
  a ceiling, not a request; the actual OAuth `scope` parameter the
  backend sends is this fixed, minimal string.
- **Connect URL generation**, both providers, via a live `GET
  /api/v1/calendar_sync/{provider}/connect` against the running backend
  (synthetic test clinic, synthetic admin user):
  - **Google**: `307` to `accounts.google.com/o/oauth2/v2/auth` with
    `client_id` matching the configured value exactly, `redirect_uri`
    URL-encoded to exactly `http://localhost:8000/api/v1/calendar_sync/
    google/callback`, `scope=calendar.events+calendar.calendarlist.
    readonly`, `access_type=offline&prompt=consent` (forces a refresh
    token on every connect, including reconnects — matches the
    documented "Google only returns a refresh token on first-ever
    consent" gotcha), and a signed JWT `state` parameter embedding
    `clinic_id`/`user_id`/`provider`/an expiry.
  - **Microsoft**: `307` to `login.microsoftonline.com/common/oauth2/
    v2.0/authorize` — `common` in the URL path itself confirms
    `MICROSOFT_CALENDAR_TENANT=common` took effect — with `client_id`
    matching exactly, `redirect_uri` exactly `http://localhost:8000/
    api/v1/calendar_sync/microsoft/callback`, `scope=offline_access
    Calendars.ReadWrite`, and the same shape of signed `state` JWT.
- **Settings/configured projection**: `GET /calendar_sync/settings`
  returns `configured: true` for both providers (both have real
  `CLIENT_ID`s set), `connection: null` for both (no connection yet) —
  confirms the "configured" classification reads from environment
  presence, not from registration having happened yet, before any
  connection exists at all.
- **Callback error handling** (does not require a successful OAuth
  exchange to test):
  - `GET .../google/callback?error=access_denied` (simulates a user
    declining consent) → `401`, not a crash.
  - `GET .../google/callback?code=fake&state=garbage` (simulates a
    forged/tampered state parameter) → `401` — confirms the signed
    state JWT is actually verified server-side, not merely present
    decoratively.
- **Disconnect with no existing connection**: `DELETE .../google/
  connection` → a clean `"not connected"` error, not a crash, not a
  500.

## 2. What requires a human to complete, and why

Every remaining item below — the actual OAuth code exchange, a real
connected calendar, real event create/modify/cancel/refresh — requires
a human to open the `/connect` URL in a real browser, authenticate as a
real Google/Microsoft account, and click "Allow." This is not a gap in
this verification's thoroughness — it is what OAuth 2.0's
authorization-code grant is *for*: proving a real human, not an
automated agent, consented. No amount of code reading, mocked testing,
or server-side inspection substitutes for it, and attempting to
script around it would defeat the exact security property being
tested. The user is completing this step directly; results below are
filled in once they confirm.

---

## 3. Live connection results

*(Pending — filled in once the user confirms both providers are
connected through the real browser flow.)*

### 3.1 Google Calendar

- [ ] Connection established (real consent, real test-user Google
  account restricted by the app's own OAuth consent screen).
- [ ] `CalendarConnection` row confirmed `status="connected"` only
  after the documented "code exchange *and* a live `list_calendars`
  call both succeed" condition (`calendar_sync/CLAUDE.md`'s "Honest
  status" section) — not assumed from the redirect alone.
- [ ] Refresh token present and stored (Fernet-encrypted) — the
  documented "only returned on first-ever consent" behavior confirmed
  or not, as actually observed.

### 3.2 Microsoft Outlook Calendar

- [ ] Connection established (real consent, personal or work/school
  Microsoft account — confirmed which).
- [ ] `CalendarConnection` row confirmed `status="connected"` under the
  same live-verification condition as Google.
- [ ] Refresh token present and stored.

---

## 4. Live workflow verification

*(Pending — to be executed against a synthetic appointment, once both
connections above are confirmed.)*

| Test | Google | Microsoft | Notes |
|---|---|---|---|
| Account identity confirmed (whose calendar) | ☐ | ☐ | Read back via `list_calendars`, not assumed from the login screen alone |
| Calendar discovery | ☐ | ☐ | |
| Appointment creation syncs | ☐ | ☐ | Synthetic appointment only |
| Appointment modification syncs | ☐ | ☐ | |
| Appointment cancellation syncs (event deleted or marked, per the one-way design) | ☐ | ☐ | |
| Token refresh | ☐ | ☐ | May require forcing an expiry or waiting; noted if simulated vs. naturally observed |
| Duplicate prevention | ☐ | ☐ | Google: caller-chosen event ID; Microsoft: `transactionId` — see §5 |
| Calendar-selection change | ☐ | N/A | Only if the corresponding frontend/backend workflow actually exists today — **not yet built** per the Section 8 authorization's own note (reconciliation logic exists, the user-facing "change calendar" flow does not) — will be marked "not applicable, feature not implemented" rather than skipped silently if that's still the case |
| Disconnection | ☐ | ☐ | |
| Error handling (e.g. revoked access) | ☐ | ☐ | |
| Organization/clinic isolation | ☐ | ☐ | A second synthetic clinic's connection (if tested) must not see or affect the first's |

## 5. Microsoft Graph `transactionId` — live reproducibility

The Phase 1 implementation (`adapters/outlook.py`) sets `transactionId`
on event creation per Microsoft's own documented client-retry-dedup
contract. Whether this is *safely* reproducible live (i.e., deliberately
retrying a create to observe Graph's dedup behavior without leaving
duplicate or orphaned events in a real calendar) depends on what the
connected test account/calendar can tolerate — assessed once a real
connection exists, not assumed safe in advance. If reproducing it live
risks leaving test artifacts in a real calendar the user cares about,
this will be explicitly flagged rather than attempted silently.

---

## 6. Distinguishing live from mocked, explicitly

- **Live, this document**: connect URL generation, callback error
  handling, settings projection (§1) — real HTTP calls against the
  running backend. Sections 3–5 — real OAuth consent and real
  provider API calls, once completed.
- **Mocked only, elsewhere**: `calendar_sync`'s own test suite
  (`backend/tests/modules/calendar_sync/`) — unit/integration tests
  against mocked HTTP, never a real network call, as that module's own
  `CLAUDE.md` already states. Nothing in this document claims those
  tests constitute live verification — they don't, and were never
  represented as such.

---

## 7. Blockers / product decisions surfaced

- None yet from this section specifically. (See the final verification
  report for the complete, cross-cutting list.)
