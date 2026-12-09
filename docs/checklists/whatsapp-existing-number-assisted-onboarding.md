# WhatsApp: assisted onboarding for an existing number

For a clinic that already has a WhatsApp Business Platform (Cloud API) number live on
another provider, or an existing WhatsApp Business App number not going through the
`coexistence` connection type. **This is not a migration tool, and nothing here is
automated.** See `backend/app/modules/whatsapp_kapso/CLAUDE.md`'s "Onboarding lifecycle"
section for the full technical audit this checklist is based on.

## Why this exists

Kapso's multi-tenant setup-link API (`onboard_clinic`/`POST /onboard`) only supports two
connection types: `dedicated` and `coexistence`. Kapso's own documented WABA-preserving
migration from another BSP is a *different*, single-tenant, provider-initiated mechanism
("setup_links are explicitly for multi-tenant scenarios" — Kapso's own words) that this
centrally-managed architecture cannot reach. There is no code path that moves an existing
number onto Dentisflow's central Kapso project while preserving its templates, WABA, or
message history.

**Never describe this process to a doctor, or in any product copy, as "migration,"
"transfer," or "seamless."** It is a disconnect-and-reconnect, with real, visible
consequences below.

## What actually happens

1. The number is disconnected from its current provider (manual — requires direct access
   to Meta Business Settings / WhatsApp Manager for the Business Portfolio that owns the
   number, and the current provider's cooperation to revoke any WABA credit line it holds).
2. The number reconnects to Dentisflow's central Kapso project via the ordinary `dedicated`
   connection type — functionally identical to onboarding a brand-new number.
3. **A new WABA is created.** Existing templates do **not** carry over and must be
   recreated, then wait for Meta's review (Kapso's own docs: "usually within 24 hours," not
   guaranteed).
4. There is a messaging downtime window between step 1 and step 2's completion — the
   number cannot send or receive via either provider during that window.
5. Message history held by the old provider is not transferred (most BSPs, including the
   ones Kapso's own docs name, do not store exportable history).

## Required before attempting this for any real clinic

- [ ] **Explicit written authorization from the product owner** naming this specific
      clinic and number — this checklist's existence does not itself authorize the action.
- [ ] **Explicit, informed consent from the clinic**, having been told plainly: new WABA,
      template loss and re-approval wait, a downtime window, no guaranteed completion time.
- [ ] Confirmed who owns the number's current Business Portfolio and WABA, and that they
      can actually perform step 1 (revoke any credit line, remove the number from the old
      WABA) — if the clinic doesn't control this directly, get the current provider's
      cooperation confirmed *first*, not discovered mid-attempt.
- [ ] A dated, written **migration assessment** recording: the clinic's current provider,
      number, WABA id if known, which templates exist today and whether each is considered
      acceptable to lose/recreate, the agreed downtime window, and who signed off.
- [ ] Confirmed the **working production number this investigation already verified is
      never touched** by this process for any other clinic — this checklist applies
      per-number, one at a time, and must never risk an already-connected clinic's service.

## Never do, even with authorization

- Do not disconnect a number from its current provider programmatically from this
  codebase — there is no such automation, and none should be added without a separate,
  explicit decision (it would need the old provider's own API/credentials, not Kapso's).
- Do not delete the old provider's account/WABA on the clinic's behalf.
- Do not promise a specific completion time — Meta's template review and WABA
  reassociation timing are outside Dentisflow's and Kapso's control.
