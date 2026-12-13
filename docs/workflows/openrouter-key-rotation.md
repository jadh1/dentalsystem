# Rotating the OpenRouter API key (SD-8)

This is a vendor-dashboard action — there is no API or MCP tool exposed to
an agent that can do this; a human with OpenRouter account access must
perform steps 1–3.

**Never paste the key itself into a chat, ticket, or Claude Code
session.** Steps below are written so the raw value never needs to be
typed anywhere but directly into the deployment's own env store.

## Steps

1. **Generate the replacement key.** In the OpenRouter dashboard
   (openrouter.ai → Keys), create a new key. Do not revoke the old one
   yet.
2. **Install the new key without exposing it.**
   - Update `OPENROUTER_API_KEY` directly in the production secret store
     (whatever mechanism holds `.env.prod` today — e.g. the Coolify
     environment-variable UI, or edited directly on the server via SSH
     if that is the actual deployment path) and redeploy/restart the
     backend so it picks up the new value.
   - Do **not** route the key through this conversation or a shared
     document; if a human needs to communicate it to another human, use
     the deployment platform's own secret-sharing feature, not plain
     text.
3. **Verify the new key before revoking the old one.** Confirm the
   Copilot responds to a real request post-redeploy (e.g. a controlled
   test chat turn in a non-production clinic, or `GET
   /api/v1/copilot/provider-usage` returning real figures instead of an
   `LLMConfigError`). Do not skip this check — revoking the old key
   before confirming the new one works risks an outage identical to the
   Stage 1 defect documented in
   `docs/technical/AI_OPENROUTER_CONFIGURATION_AND_BUDGET_INVESTIGATION.md`
   (every clinic's first chat turn raising `LLMConfigError`).
4. **Revoke the old key** in the OpenRouter dashboard only after step 3
   passes.
5. **Record the rotation date** (this file's own revision history, or
   wherever the deployment's own change log lives) — there is currently
   no automated reminder for periodic rotation; the next rotation is a
   manual decision, not scheduled by this document.

## Why no automated/API rotation exists today

OpenRouter does not expose a self-service "rotate this key programmatically"
endpoint that revokes-and-reissues atomically; the dashboard create/revoke
flow above is the only supported path as of this writing. If OpenRouter
later adds a key-rotation API, this runbook should be revisited rather
than assumed still accurate.

## References

- `backend/app/config.py` (`OPENROUTER_API_KEY` — read once at process
  start, no in-process reload; a redeploy/restart is required after
  changing it)
- Master ledger, item SD-8
