export default defineAppConfig({
  ui: {
    colors: {
      primary: 'sky',
      neutral: 'stone',
      success: 'green',
      info: 'sky',
      warning: 'amber',
      error: 'red',
      // SA-10 full-catalog pass (2026-12-12): 'secondary' was already
      // in real use (UsersPage's custom-RBAC-role badge, the plan-note
      // type chip and "add plan note" button, each deliberately
      // reaching for a 6th color distinct from the 5 above — see their
      // own comments) but was never added here, so Nuxt UI fell back to
      // its own stock, unthemed default blue for every one of them —
      // bypassing every compoundVariants contrast fix below in one shot
      // (axe measured 3.6:1 on /patients/:id's note-type filter chip).
      // 'violet' is otherwise unused in this palette.
      secondary: 'violet'
    },
    button: {
      defaultVariants: {
        size: 'sm',
        color: 'neutral',
        variant: 'soft'
      },
      // SA-10 a11y sweep (2026-12-11): Nuxt UI's own `soft` recipe for
      // `color: primary` is `text-primary bg-primary/10` — measured
      // 2.44:1 (axe-core, login page's submit button) against this
      // deployment's `primary: 'sky'`, well under WCAG AA's 4.5:1 floor.
      // This is Nuxt UI's stock theme, not something this app wrote —
      // narrowly overridden here to this app's own already-audited
      // --color-primary-soft-text token (same fix as .text-primary-accent
      // in typography.css) rather than retuning --ui-primary globally,
      // which would also re-color every solid button, badge, and focus
      // ring using `primary` — out of scope for an a11y fix.
      // SA-10 a11y sweep (2026-12-11, continued): Nuxt UI's `solid` recipe
      // for `color: primary` is `text-inverted bg-primary` — `text-inverted`
      // is `#fff` (light) / neutral-900 (dark), a token shared by every
      // solid-variant color, not just primary. Against this deployment's
      // `--color-primary` that measures 2.77:1 (sky-500) / 2.14:1 (sky-400,
      // dark) — both well under WCAG AA's 4.5:1 floor (the "New appointment"
      // CTA on the dashboard, flagged by the original a11y sweep). Fixed by
      // overriding the TEXT colour to a dark, near-black token instead of
      // darkening `--color-primary` itself: the brand's sky-blue CTA stays
      // exactly the same background colour in both themes (no product/
      // design-system decision needed), and the dark text clears AA with
      // room to spare (6.81:1 light, 8.81:1 dark). Scoped to `color:primary
      // + variant:solid` only, same reasoning as the `soft` fix above —
      // overriding `--ui-text-inverted` globally would also re-text every
      // other solid-variant color (secondary/success/info/warning/error)
      // and every solid badge/alert, none of which are known to fail.
      compoundVariants: [
        {
          color: 'primary',
          variant: 'soft',
          class: 'text-[var(--color-primary-soft-text)] bg-primary/10 hover:bg-primary/15 active:bg-primary/15 focus:outline-none focus-visible:bg-primary/15 disabled:bg-primary/10 aria-disabled:bg-primary/10'
        },
        {
          color: 'primary',
          variant: 'solid',
          class: 'text-[var(--color-primary-solid-text)] bg-primary hover:bg-primary/75 active:bg-primary/75 disabled:bg-primary aria-disabled:bg-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary'
        },
        // SA-10 final closure (2026-12-13): `EntityActionBar` defaults any
        // primary action with no explicit `variant` to `solid` — the
        // "Record Payment" action (`color: 'success'`) on the invoice
        // detail page hit exactly the primary/warning/info bug above,
        // just never measured until the full-catalog run exercised
        // /invoices/:id: white `text-inverted` on `bg-success` (green-500,
        // `#00c950`) measures 2.21:1. Computed every other solid-variant
        // colour against the same dark token rather than waiting for the
        // next route to surface each one: `error` (red-500, `#fb2c36`)
        // also fails at 3.81:1 — clears 4.96:1 with this token, still
        // comfortably AA. `secondary` is excluded: already verified
        // passing with the default white text (alert's `secondary`
        // comment below has the computed number).
        {
          color: 'success',
          variant: 'solid',
          class: 'text-[var(--color-primary-solid-text)] bg-success hover:bg-success/75 active:bg-success/75 disabled:bg-success aria-disabled:bg-success focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-success'
        },
        {
          color: 'error',
          variant: 'solid',
          class: 'text-[var(--color-primary-solid-text)] bg-error hover:bg-error/75 active:bg-error/75 disabled:bg-error aria-disabled:bg-error focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-error'
        },
        // SA-10 a11y sweep (2026-12-11, continued): the same under-
        // contrast-text-on-tinted-background bug as the `primary` soft
        // fix above, found on an `error`-colour "Retry" button
        // (/reports/organization, 2.78:1) — Nuxt UI's stock `subtle`/
        // `soft`/`outline` recipes for any non-neutral colour render
        // `text-{color}` (the raw accent) on a light tint, not a text
        // colour chosen for contrast against that tint. Same fix as
        // `badge` below: swap only the text colour to this app's
        // already-audited --color-danger-text/--color-info-text.
        { color: 'error', variant: 'subtle', class: 'text-[var(--color-danger-text)]' },
        { color: 'error', variant: 'soft', class: 'text-[var(--color-danger-text)]' },
        { color: 'error', variant: 'outline', class: 'text-[var(--color-danger-text)]' },
        { color: 'info', variant: 'subtle', class: 'text-[var(--color-info-text)]' },
        { color: 'info', variant: 'soft', class: 'text-[var(--color-info-text)]' },
        { color: 'info', variant: 'outline', class: 'text-[var(--color-info-text)]' },
        // SA-10 full-catalog pass (2026-12-12): `ghost` wasn't in the
        // original variant list above — it renders `text-{color}` at
        // rest (not just on hover), the identical bug, just not one of
        // the three variants the original sweep happened to measure.
        // Found on /procurement/items' per-row delete button
        // (`color="error" variant="ghost"`, repeated 20×). Same fix,
        // every color this app actually uses so the next ghost button
        // in a new color doesn't reopen this.
        { color: 'error', variant: 'ghost', class: 'text-[var(--color-danger-text)]' },
        { color: 'info', variant: 'ghost', class: 'text-[var(--color-info-text)]' },
        { color: 'primary', variant: 'ghost', class: 'text-[var(--color-primary-soft-text)]' },
        { color: 'success', variant: 'ghost', class: 'text-[var(--color-success-text)]' },
        { color: 'warning', variant: 'ghost', class: 'text-[var(--color-warning-text)]' },
        // GitHub #153 close-out (2026-12-22): `outline`/`subtle`/`link`
        // were never added alongside `ghost` above — same bug (raw
        // `text-primary`, no fill behind it), just not one of the
        // variants the original sweep happened to measure. Verified in
        // real use across dozens of modules (`color="primary"` paired
        // with each of these three). Now exploitable by *any* clinic
        // accent, not just this deployment's own sky-500 — see
        // colorAccent.ts's `deriveAccent` docstring for why
        // `--color-primary-soft-text` is now mode-aware rather than a
        // fixed pick.
        { color: 'primary', variant: 'outline', class: 'text-[var(--color-primary-soft-text)]' },
        { color: 'primary', variant: 'subtle', class: 'text-[var(--color-primary-soft-text)]' },
        { color: 'primary', variant: 'link', class: 'text-[var(--color-primary-soft-text)]' },
        // 'secondary' added to ui.colors alongside this pass (see that
        // comment) — same recipe, same fix, up front this time instead
        // of waiting for a route to surface it.
        { color: 'secondary', variant: 'subtle', class: 'text-[var(--color-secondary-text)]' },
        { color: 'secondary', variant: 'soft', class: 'text-[var(--color-secondary-text)]' },
        { color: 'secondary', variant: 'outline', class: 'text-[var(--color-secondary-text)]' },
        { color: 'secondary', variant: 'ghost', class: 'text-[var(--color-secondary-text)]' }
      ]
    },
    alert: {
      // SA-10 a11y sweep (2026-12-11): identical bug to `badge`/`button`
      // above, on the third Nuxt UI component sharing this recipe shape
      // — found live on /reports/organization (3.16:1), an `UAlert
      // color="error"`. Same fix: swap only the text colour. Unlike
      // `badge`/`button` (single `base` slot — a plain string `class`
      // resolves there), `UAlert` is multi-slot (root/title/description/
      // icon/…) and its own stock theme sets `text-{color}` only on
      // `root`, letting `title`/`description` inherit it via CSS
      // `currentColor` — so the override has to target `root` by name
      // too, or tailwind-variants has no slot to apply a bare string to.
      compoundVariants: [
        { color: 'error', variant: 'subtle', class: { root: 'text-[var(--color-danger-text)]' } },
        { color: 'error', variant: 'soft', class: { root: 'text-[var(--color-danger-text)]' } },
        { color: 'error', variant: 'outline', class: { root: 'text-[var(--color-danger-text)]' } },
        { color: 'info', variant: 'subtle', class: { root: 'text-[var(--color-info-text)]' } },
        { color: 'info', variant: 'soft', class: { root: 'text-[var(--color-info-text)]' } },
        { color: 'info', variant: 'outline', class: { root: 'text-[var(--color-info-text)]' } },
        // SA-10 full-catalog pass (2026-12-12): the `solid` variant this
        // section's own comment flagged as "not found failing anywhere
        // in the sweep — left alone rather than fixed speculatively" now
        // has evidence: `UAlert color="warning"` (no explicit variant,
        // defaults to solid) measured 2.13:1 — white text on this
        // deployment's amber-500 — on /settings/integrations/sms-gateway.
        // Same remedy as the `button` `solid`/`primary` fix above: a
        // dark, near-black text colour clears AA against any bright
        // solid background without touching the background colour
        // itself (reusing that same token — it was never primary-
        // specific, just "dark text for a bright solid fill").
        { color: 'warning', variant: 'solid', class: { root: 'text-[var(--color-primary-solid-text)]' } },
        // Same evidence for `info` + solid (no explicit variant):
        // `UAlert color="info"` on /imaging — 2.44-2.7:1 against this
        // deployment's sky-500.
        { color: 'info', variant: 'solid', class: { root: 'text-[var(--color-primary-solid-text)]' } },
        // No `solid` entry for `secondary`: unlike sky/amber above,
        // violet-600's own luminance is low enough that the *default*
        // white `text-inverted` already clears AA (computed 5.70:1) —
        // near-black would actually fail here (3.31:1). Verified by
        // computing both, not assumed from the other three.
        { color: 'secondary', variant: 'subtle', class: { root: 'text-[var(--color-secondary-text)]' } },
        { color: 'secondary', variant: 'soft', class: { root: 'text-[var(--color-secondary-text)]' } },
        { color: 'secondary', variant: 'outline', class: { root: 'text-[var(--color-secondary-text)]' } },
        // SA-10 final closure (2026-12-13): same `solid` gap as `button`/
        // `badge` above, never exercised on this component either until
        // now. Same dark token, same measured evidence.
        { color: 'success', variant: 'solid', class: { root: 'text-[var(--color-primary-solid-text)]' } },
        { color: 'error', variant: 'solid', class: { root: 'text-[var(--color-primary-solid-text)]' } }
      ]
    },
    badge: {
      defaultVariants: {
        variant: 'subtle',
        size: 'sm'
      },
      // SA-10 a11y sweep (2026-12-11): Nuxt UI's `subtle`/`soft`/`outline`
      // badge recipes for `color: error`/`info` all render `text-error`/
      // `text-info` — the raw accent colour — on a light `bg-{color}/10`
      // (or transparent, for `outline`) background. Measured live
      // (axe-core): error text 2.78-3.3:1 on /invoices, /settings/catalog,
      // /settings/modules, /reports/payments, /reports/organization,
      // /reports/budgets; info text 2.44:1 on /settings/modules, /recalls
      // — both well under WCAG AA's 4.5:1. Fixed the same way as the
      // `button` recipe above: override only the text colour to this
      // app's own already-audited --color-danger-text/--color-info-text
      // (≥6:1 against every background measured), background unchanged.
      // `solid` (bg-error/bg-info + text-inverted) shares the same
      // category of bug but was not found failing anywhere in the
      // sweep — left alone rather than fixed speculatively.
      // SA-10 full-catalog pass (2026-12-12): the same recipe shape with
      // `color: primary` was still exposed — a category-tag badge (e.g.
      // the recall-type chip on /recalls, "Hygiene") measured 2.44:1
      // (`text-primary` on `bg-primary/10`), the exact bug this entry's
      // error/info fix above describes, just never extended to `primary`
      // even though `button`'s own `soft`/`solid` compound variants
      // already cover it. Same fix, this component's already-audited
      // --color-primary-soft-text token (used by `button`'s `soft`
      // variant and `.text-primary-accent` already). `success`/`warning`
      // share the identical stock recipe and would fail the same way the
      // moment either color is used on a badge — fixed here too rather
      // than waiting for the next route to surface it one at a time.
      compoundVariants: [
        { color: 'error', variant: 'subtle', class: 'text-[var(--color-danger-text)]' },
        { color: 'error', variant: 'soft', class: 'text-[var(--color-danger-text)]' },
        { color: 'error', variant: 'outline', class: 'text-[var(--color-danger-text)]' },
        { color: 'info', variant: 'subtle', class: 'text-[var(--color-info-text)]' },
        { color: 'info', variant: 'soft', class: 'text-[var(--color-info-text)]' },
        { color: 'info', variant: 'outline', class: 'text-[var(--color-info-text)]' },
        { color: 'primary', variant: 'subtle', class: 'text-[var(--color-primary-soft-text)]' },
        { color: 'primary', variant: 'soft', class: 'text-[var(--color-primary-soft-text)]' },
        { color: 'primary', variant: 'outline', class: 'text-[var(--color-primary-soft-text)]' },
        { color: 'success', variant: 'subtle', class: 'text-[var(--color-success-text)]' },
        { color: 'success', variant: 'soft', class: 'text-[var(--color-success-text)]' },
        { color: 'success', variant: 'outline', class: 'text-[var(--color-success-text)]' },
        { color: 'warning', variant: 'subtle', class: 'text-[var(--color-warning-text)]' },
        { color: 'warning', variant: 'soft', class: 'text-[var(--color-warning-text)]' },
        { color: 'warning', variant: 'outline', class: 'text-[var(--color-warning-text)]' },
        { color: 'secondary', variant: 'subtle', class: 'text-[var(--color-secondary-text)]' },
        { color: 'secondary', variant: 'soft', class: 'text-[var(--color-secondary-text)]' },
        { color: 'secondary', variant: 'outline', class: 'text-[var(--color-secondary-text)]' },
        // SA-10 final closure (2026-12-13): same evidence as `button`'s
        // `success`/`error` + `solid` entries above — this component's
        // own `solid` variant was never actually exercised until the
        // "Record Payment" action rendered one. Reusing the already-
        // audited dark token rather than inventing a badge-specific one.
        { color: 'success', variant: 'solid', class: 'text-[var(--color-primary-solid-text)]' },
        { color: 'error', variant: 'solid', class: 'text-[var(--color-primary-solid-text)]' }
      ]
    },
    // GitHub #153 close-out (2026-12-22): `UCalendar`'s default recipe
    // (color: primary, variant: solid — DatePicker.vue/DateRangePicker.vue/
    // FilterDateRange.vue all use the default, confirmed via source read)
    // has the exact same two bugs the button/badge/alert sweep above
    // already fixed elsewhere, just never measured on this component:
    // the selected day is `bg-primary text-inverted` (the pre-existing
    // text-inverted-on-a-bright-solid-fill gap, SA-10's own button/alert
    // fix reused here) and the unselected "today" marker is raw
    // `text-primary` directly on the calendar's own background (the
    // foreground-on-canvas gap `deriveAccent`'s `softText` now exists to
    // cover). Both were already live-reachable with this deployment's
    // own default sky-500 (not unique to clinic branding) but become
    // exploitable by every clinic's own accent now that one is live.
    calendar: {
      compoundVariants: [
        {
          color: 'primary',
          variant: 'solid',
          class: {
            cellTrigger: 'data-[selected]:bg-primary data-[selected]:text-[var(--color-primary-solid-text)] data-today:not-data-[selected]:text-[var(--color-primary-soft-text)] data-[highlighted]:bg-primary/20 hover:not-data-[selected]:bg-primary/20'
          }
        }
      ]
    },
    card: {
      slots: {
        root: 'bg-[var(--color-surface)] ring-1 ring-[var(--color-border)] shadow-[var(--shadow-sm)] rounded-[var(--radius-lg)]',
        header: 'px-4 py-3 sm:px-5 sm:py-4 border-b border-[var(--color-border-subtle)]',
        body: 'p-4 sm:p-5',
        footer: 'px-4 py-3 sm:px-5 sm:py-4 border-t border-[var(--color-border-subtle)]'
      }
    },
    modal: {
      slots: {
        overlay: 'bg-[rgba(15,17,22,0.40)] dark:bg-[rgba(0,0,0,0.55)]',
        content: 'bg-[var(--color-surface)] ring-1 ring-[var(--color-border)] shadow-[var(--shadow-lg)] rounded-[var(--radius-xl)]'
      }
    },
    select: {
      slots: {
        // Base theme pins the dropdown to the trigger's exact width
        // (`w-(--reka-select-trigger-width)`), which clips/wraps long
        // option labels ("Direct debit", "Treatment cancelled", ...)
        // whenever the trigger itself is narrow (e.g. in a 2-column
        // form row). Let it grow to fit its content instead, while
        // never going narrower than the trigger; cap on tiny screens
        // so it can't overflow the viewport.
        content: 'min-w-(--reka-select-trigger-width) w-max max-w-[90vw]'
      }
    },
    tabs: {
      slots: {
        list: 'bg-[var(--color-surface-muted)] !rounded-[var(--radius-md)] !p-0.5',
        indicator: '!bg-[var(--color-surface)] !shadow-[var(--shadow-xs)] !rounded-[calc(var(--radius-md)-2px)]',
        trigger: 'data-[state=active]:!text-default'
      },
      compoundVariants: [
        {
          color: 'primary',
          variant: 'pill',
          class: {
            indicator: 'bg-[var(--color-surface)]',
            trigger: 'data-[state=active]:text-default focus-visible:outline-[var(--color-primary)]'
          }
        },
        {
          color: 'neutral',
          variant: 'pill',
          class: {
            indicator: 'bg-[var(--color-surface)]',
            trigger: 'data-[state=active]:text-default focus-visible:outline-[var(--color-primary)]'
          }
        }
      ]
    }
  }
})
