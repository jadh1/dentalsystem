# Changelog — whatsapp_webhook module

## Unreleased

- fix: UInput form-row consumers across this module now carry `class="w-full"`, closing the UInput width defect family (Stage A of the core-system-stabilization roadmap — same root cause as the already-fixed USelect/USelectMenu bug; see root `CLAUDE.md`'s "Form input/dropdown width convention" and master ledger §Q.41/§Q.46).

- feat(i18n): Hindi (`hi`) locale for the module's frontend layer.
- chore(#557): slot/settings permission gates now reference PERMISSIONS constants (no behavior change).

- feat(i18n): Telugu (`te`) locale for the module's frontend layer.
- feat(i18n): Arabic (`ar`) locale for the module's frontend layer.
- feat(#63): initial release — WhatsApp channel adapter delivering each
  notification as Stripe-style-signed JSON to a clinic-configured
  Zapier/Make/n8n hook. Settings page (URL, show-once signing secret with
  rotation, test delivery), SSRF-guarded target URL, own Alembic branch.
