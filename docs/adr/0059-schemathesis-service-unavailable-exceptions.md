# 0059 — Accept 3 deliberate 503s as not real Schemathesis contract violations

- **Status:** Accepted, time-limited
- **Date:** 2026-12-24
- **Deciders:** Engineering (Schemathesis blocking-gate repair pass, PR #400)
- **Tags:** qa, schemathesis, exception, time-limited

## Context

PR #400 converts the `schemathesis` CI job from report-only to blocking
(`backend/scripts/check_schemathesis_exceptions.py`) and already triaged its
original baseline of 5 findings by fixing them directly — none were accepted
as exceptions (the script's own `ACCEPTED_EXCEPTIONS` docstring records this).
Since that baseline was taken, 3 more endpoints landed on `main` and now fail
the same gate on this PR's own rebased CI run:

| Operation | Response | Detail |
|---|---|---|
| `POST /api/v1/imaging_viewer/rvg/scan` | `503 Service Unavailable` | `RVG watch folder is not configured (DENTISFLOW_RVG_WATCH_DIR)` |
| `GET /api/v1/notifications/push/staff-vapid-public-key` | `503 Service Unavailable` | `WebPush is not configured (DENTISFLOW_VAPID_PRIVATE_KEY)` |
| `GET /api/v1/notifications/push/vapid-public-key` | `503 Service Unavailable` | `WebPush is not configured (DENTISFLOW_VAPID_PRIVATE_KEY)` |

Confirmed by reading each handler directly (`backend/app/modules/
imaging_viewer/router.py`, `backend/app/modules/notifications/router.py`):
all three are a hand-written, explicit guard clause —
`if not <config value>: raise HTTPException(status_code=503, detail="...")`
— naming the exact missing environment variable. None of the three is an
unhandled exception, a crash, or an undocumented failure mode; each is a
deliberate "this optional feature isn't configured in this environment" signal,
and the CI schemathesis job genuinely has neither `DENTISFLOW_VAPID_PRIVATE_KEY`
nor `DENTISFLOW_RVG_WATCH_DIR` set.

Schemathesis's `not_a_server_error` check treats any 5xx as a failure
unconditionally — it has no way to distinguish "the server crashed" from "the
server correctly reported its own optional dependency is unconfigured," which
is exactly the false-positive category `check_schemathesis_exceptions.py`'s own
docstring names as the only legitimate reason to except a finding here ("a
documented, intentional response Schemathesis can't be taught about any other
way").

## Decision

Accept all three as exceptions in `check_schemathesis_exceptions.py`'s
`ACCEPTED_EXCEPTIONS`, keyed by operation, pointing at this card — rather than
fixing "the bug," because there is no bug to fix: the 503 **is** the correct
behavior for an unconfigured optional feature. The alternative (returning 200
with a null/placeholder key, or silently swallowing the condition) would be
strictly worse — it would hide a real deployment misconfiguration from an
operator instead of reporting it.

## Consequences

### Good

- Unblocks the `schemathesis` gate on PR #400 (and every other PR rebased
  onto a `main` that includes these 3 endpoints) without weakening the gate
  itself or wrapping a real bug in a blanket exception.
- No functional change to any of the three endpoints — this card changes
  only what CI tolerates, not what the application does.

### Bad / accepted trade-offs

- If a genuine new bug is later introduced in one of these three specific
  handlers that also happens to raise a 503, this exception would mask it
  until the next scheduled review. Scoped as narrowly as possible (exact
  operation string, not a blanket "ignore all 503s" rule) to limit that
  window.
- These three operations get no further Schemathesis contract scrutiny until
  this card's review date.

### Residual risk (accepted, not eliminated)

- No regression test currently asserts these three handlers return 503 with
  this exact detail message when their env var is unset — a future refactor
  could silently change the status code or message without any test failing.
  Worth adding directly (`test_vapid_public_key_503_when_unconfigured`-shaped),
  but not required to close this specific CI-unblocking card; tracked here as
  a follow-up, not silently dropped.

### Exception expiration and review

- **Review date: 2027-03-24** (90 days, matching this program's other
  time-limited exception cards — ADR 0053, ADR 0057). Re-run the Schemathesis
  job and re-read all three handlers; if nothing has changed, re-authorize
  explicitly for another window — **this card does not silently self-renew.**
  If `DENTISFLOW_VAPID_PRIVATE_KEY`/`DENTISFLOW_RVG_WATCH_DIR` ever become
  mandatory (always configured in every environment including CI), retire
  this card immediately rather than waiting for the review date — the 503
  path would then be genuinely dead code worth removing, not just excepted.

## Alternatives considered

- **Configure `DENTISFLOW_VAPID_PRIVATE_KEY`/`DENTISFLOW_RVG_WATCH_DIR` in the
  CI environment** — rejected for this card's scope: both are genuinely
  optional, per-deployment configuration (a real VAPID keypair, a real
  filesystem path for a scanner folder); fabricating throwaway values for CI
  would make the contract test exercise the 200-success path instead, which
  is a legitimate thing to want eventually but is a test-fixture improvement,
  not a same-day CI-unblocking fix, and is out of scope for the PR this card
  supports.
- **Have the two endpoints return 200 with `public_key: null` instead of
  503** — rejected: changes real API behavior (a documented contract change,
  not a QA-infrastructure repair) and degrades the signal an operator gets
  when WebPush genuinely isn't configured.

## How to verify the rule still holds

- Re-read `backend/app/modules/imaging_viewer/router.py` (`rvg_scan`'s own
  `_rvg_watch_path` guard) and `backend/app/modules/notifications/router.py`
  (`get_vapid_public_key_for_staff`/`get_vapid_public_key`) — each should
  still be a single `if not <config>: raise HTTPException(503, ...)` guard,
  not a broader except-all-errors block that could also swallow a real bug.
- Re-run the `schemathesis` CI job and confirm these are still the only 3
  findings tied to this card (a 4th distinct failure on the same endpoint
  would mean something else broke and needs its own, separate triage).

## References

- `backend/scripts/check_schemathesis_exceptions.py`
- `backend/app/modules/imaging_viewer/router.py`
- `backend/app/modules/notifications/router.py`
- `docs/adr/0053-ecdsa-python-jose-vulnerability-exception.md` (precedent for
  this card's shape)
- `docs/adr/0057-pillow-imagemath-vulnerability-exception.md` (precedent for
  a time-limited, narrowly-scoped exception with a hard review date)
