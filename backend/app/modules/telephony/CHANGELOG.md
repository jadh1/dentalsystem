# Changelog — telephony module

## Unreleased

- feat: B24 unified cross-channel integration health view —
  `get_integration_health` owns the `telephony` entry (configured flag
  from `TelephonySettings` + a call-status breakdown from
  `telephony_call_logs` over 7 days). No message-delivery or
  "verified" concept applies to an inbound CTI gateway, so both stay
  `None`/call-count-based rather than borrowing the messaging shape.
- fix: an inbound call that "ends" without ever being answered now
  publishes `CALL_MISSED` (not `CALL_ENDED`) — the incoming event name
  and the actually-recorded status could silently disagree, hiding
  this exact, documented case from any `call.missed` subscriber.
- feat: Phase 5 missed-call follow-up — subscribes to its own
  `call.missed` event. A matched call creates an unassigned, claimable
  staff-board task, assigned to the clinic's longest-standing admin so
  the existing `staff_task.created` email wiring also fires. New
  `manifest.depends` on `staff_tasks`.

- feat: `/calls` migrated to the shared `DataListLayout` with a call-detail
  slideover (notes editing inline); `GET /calls` gained a `direction`
  filter (inbound/outbound) alongside the existing status filter;
  date/time rendering centralized in a frontend `callTime.ts` util
  (same-day/yesterday/older-day formatting, explicit clinic timezone to
  avoid SSR hydration mismatches).

- fix(#723): the paginated list query now ends its `order_by` on the primary key. Rows that tied on the sort column (same date, name or timestamp) were cut from different orderings on each page, so some appeared twice and others on no page.

- feat(i18n): Hindi (`hi`) locale for the module's frontend layer.
- chore(#557): slot/settings permission gates now reference PERMISSIONS constants (no behavior change).

- feat(i18n): Telugu (`te`) locale for the module's frontend layer.
- feat(i18n): Arabic (`ar`) locale for the module's frontend layer.
- fix(#64): the three post-merge review follow-ups from #349 — the first-event unique-constraint race adopts the winner's row via a savepoint instead of failing; the `callPop` poll is gated on a new cheap `GET /status` probe (10-min re-check) so unconfigured clinics don't pay the 15s cadence; the plugin's seen-ids set is capped at 200.

- feat(#64): initial release — phase 1 of the CTI design: HMAC-verified
  inbound event webhook (any PBX / Zapier), E.164 normalization,
  caller→patient matching, persistent call log with live view and
  polling screen-pop toast, `call.*` bus events, settings page with
  show-once signing secret.
