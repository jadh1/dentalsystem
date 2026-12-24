# Staff Web Push — VAPID operational runbook

Covers production activation, key rotation, and diagnostics for the staff
arrival-notification Web Push channel (GitHub #59 and its staff-push-infra
follow-up). See `backend/app/modules/notifications/CLAUDE.md` and
`CHANGELOG.md` for the architecture; this document is deployment-facing
only.

## 1. What's required before this works in any real deployment

Nothing here is optional — without all three, every push attempt
resolves as an honest `skipped` row (never a silent failure, but never a
real delivery either):

1. **A VAPID key pair**, generated once per deployment (not per clinic —
   the key identifies the application server to the push service, same
   contract as every other WebPush deployment):

   ```bash
   python -c "
   from cryptography.hazmat.primitives.asymmetric import ec
   from cryptography.hazmat.primitives import serialization
   k = ec.generate_private_key(ec.SECP256R1())
   print(k.private_bytes(
       serialization.Encoding.PEM,
       serialization.PrivateFormat.PKCS8,
       serialization.NoEncryption(),
   ).decode())
   "
   ```

2. **`DENTISFLOW_VAPID_PRIVATE_KEY`** — the PEM output above, set as a
   real secret (env var only — **never commit this to the repository,
   never put it in frontend config, logs, test output, or a GitHub
   comment/PR description**). The public key served to browsers is
   derived from this at request time (`channels/vapid.py:vapid_public_key`)
   — only one secret to manage.

3. **`DENTISFLOW_VAPID_SUBJECT`** — a `mailto:` contact address push
   services may use to reach the deployment operator (standard VAPID
   claim, required by the protocol). Defaults to
   `mailto:admin@localhost` if unset — replace it for production.

Confirm activation: `GET /api/v1/notifications/push/staff-vapid-public-key`
(as any authenticated staff member) returns `200` with a `public_key`
once configured, `503` otherwise.

## 2. Status as of this change

- **Not configured in this development sandbox** — there is no
  `DENTISFLOW_VAPID_PRIVATE_KEY` set anywhere in this environment, by
  design (a real secret has no business existing in a shared dev
  sandbox). Every test in this program that exercises real delivery
  generates its own throwaway VAPID key pair per test
  (`test_push_channel.py`'s `vapid_env` fixture) — this proves the
  *pipeline* end to end, not that any specific deployment is configured.
- **Production activation is explicitly pending** — classify this as
  "implementation complete, production configuration not yet applied,"
  per root `CLAUDE.md`'s engineering standard. Generating and setting
  the real production key pair is an operator action with its own
  authorization, not something this change performs.

## 3. Key rotation

Rotating `DENTISFLOW_VAPID_PRIVATE_KEY` changes the public key every
previously-subscribed browser's `PushSubscription` was created against.
Web Push has no mechanism to silently re-key an existing subscription —
**every subscription created under the old key stops being deliverable
the moment the key rotates**, with no error raised at rotation time
(the break only surfaces the next time a push attempt resolves, where it
fails against the push service with a key mismatch).

Recovery procedure:

1. Rotate `DENTISFLOW_VAPID_PRIVATE_KEY`/`_SUBJECT` in the deployment's
   secret store.
2. Every subscription row created under the old key is now a dead
   endpoint; the adapter's existing 410/404 pruning (`PushAdapter.send`)
   cleans these up naturally on the next failed delivery attempt — no
   manual database cleanup needed, just time (bounded by how often
   arrivals happen at each affected clinic).
3. Affected staff see `state: "disabled"` (not `"enabled"`) the next
   time `useStaffPush().reconcile()` runs (page load) **only if** their
   browser-side `pushManager.getSubscription()` itself also failed —
   in practice the browser-side object often still "exists" even though
   the push service now rejects sends against it, so the UI may still
   show "enabled" until a send genuinely fails. There is no proactive
   client-side way to detect a rotated-out-from-under-you key without
   attempting a send.
4. **Recommended**: immediately after any rotation, prompt every staff
   member to click "Turn off" then "Enable browser notifications" again
   once (re-subscribes against the new key). The settings card's "send a
   test notification" button (`POST /notifications/push/test`) is the
   fastest way for an individual staff member to confirm their own
   subscription survived a rotation — a successful test proves the
   whole pipeline, not just that the subscribe step succeeded.

## 4. Diagnostics

| Symptom | Likely cause | Check |
|---|---|---|
| `GET .../staff-vapid-public-key` returns 503 | No key configured | `DENTISFLOW_VAPID_PRIVATE_KEY` unset/empty in this deployment's env |
| A staff member's alert always resolves `skipped`/`no_viable_channel` | No active subscription for them yet, or they were deactivated/reassigned | `PushSubscriptionService.list_for_user` (their own rows exist?) vs `active_for_user` (still active + still a clinic member?) |
| A staff member stopped getting push after being re-enabled/reassigned | Expected — re-subscribing is required; nothing resubscribes automatically on account reactivation | Ask them to toggle the settings card off/on once |
| Push "works" in a test but never anywhere else | `is_test_send=True` rows bypass the consent gate the real path doesn't | Confirm the real arrival handler path with a live, non-test check-in instead |

## 5. Browser/platform limitations (do not overpromise)

Web Push is an *additional* delivery mechanism, not the authoritative
record of an arrival — the persisted alert inbox (`GET /notifications/
my-alerts`) and the in-tab toast remain available regardless of push
support, permission, or delivery outcome. In particular:

- **Safari on macOS/iOS**: Web Push requires the site be added to the
  Home Screen (iOS/iPadOS) or, on macOS Safari, has historically required
  a native wrapper for reliable background delivery in older Safari
  versions — behavior varies by OS/Safari version and was not verified
  against a real Safari instance in this environment (no macOS/iOS
  device available here). Treat Safari support as unverified, not
  promised.
- **Firefox**: `ServiceWorkerRegistration.navigate()` (used by `sw.js`'s
  `notificationclick` handler to jump to the right appointment) has had
  inconsistent support across Firefox versions; the worker falls back to
  focusing the existing window without navigating rather than failing the
  click entirely.
- **Chrome/Edge (desktop and Android)**: full support expected; this is
  where development/manual testing in this program was actually
  exercised (see the PR's own test evidence for what was verified via a
  real browser vs. mocked).
- **No OS/browser guarantees background delivery.** A device that is
  fully offline, or a browser whose push service connection the OS has
  suspended (aggressive battery savers on some Android OEM skins, for
  example), may deliver late or not at all. This is a platform
  limitation Dentisflow cannot work around — it's the reason the
  persisted inbox and toast exist independently of push.
