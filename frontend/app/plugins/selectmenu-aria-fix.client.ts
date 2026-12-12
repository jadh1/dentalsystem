/**
 * SA-10 a11y sweep (2026-12-11): Nuxt UI's `USelectMenu` renders its
 * trigger via Reka UI's `ComboboxTrigger`, which hardcodes
 * `aria-label="Show popup"` as a static template literal
 * (`node_modules/reka-ui/src/Combobox/ComboboxTrigger.vue`) — there is
 * no prop or `$attrs` path to override it: `SelectMenu.vue` sets
 * `inheritAttrs: false` and forwards `$attrs` only to `ComboboxRoot`
 * (a non-visual context provider), never to the trigger button itself.
 * A per-call-site `:aria-label="..."` on `<USelectMenu>` therefore does
 * nothing — confirmed by re-running the failing axe-core check after
 * adding one; the real DOM attribute never changes.
 *
 * This is exactly axe's `label-content-name-mismatch` (serious): the
 * trigger shows the selected option as visible text, but the generic
 * "Show popup" label doesn't include it. Fixed once, centrally, for
 * every current and future `USelectMenu` the same way `nprogress
 * .client.ts` fixed its own upstream `aria-roles` defect in one place
 * rather than patching each page: give the trigger its own visible
 * text as its accessible name, which is precisely what the rule wants.
 */
export default defineNuxtPlugin(() => {
  // Keeps `aria-label` synced to the trigger's own current visible text —
  // not a one-shot replacement of the literal "Show popup" string. The
  // trigger's inner text is set asynchronously (the selected option loads
  // after mount), so a fix that only runs once and only matches the
  // original hardcoded value would freeze on whatever placeholder text
  // happened to be rendered at that first pass.
  function fix(el: Element) {
    if (el.getAttribute('aria-haspopup') !== 'listbox') return
    const text = el.textContent?.trim()
    if (text && el.getAttribute('aria-label') !== text) {
      el.setAttribute('aria-label', text)
    }
  }

  function fixSelfAndAncestor(node: Node) {
    const el = node instanceof Element ? node : node.parentElement
    const trigger = el?.closest('[aria-haspopup="listbox"]')
    if (trigger) fix(trigger)
  }

  function scan(root: ParentNode) {
    root.querySelectorAll('[aria-haspopup="listbox"]').forEach(fix)
  }

  if (typeof MutationObserver === 'undefined') return

  const observer = new MutationObserver((mutations) => {
    for (const mutation of mutations) {
      if (mutation.type === 'attributes' && mutation.target instanceof Element) {
        fix(mutation.target)
        continue
      }
      if (mutation.type === 'characterData') {
        fixSelfAndAncestor(mutation.target)
        continue
      }
      for (const node of mutation.addedNodes) {
        if (node instanceof Element) {
          if (node.matches('[aria-haspopup="listbox"]')) fix(node)
          scan(node)
        } else {
          fixSelfAndAncestor(node)
        }
      }
    }
  })

  observer.observe(document.body, {
    childList: true,
    subtree: true,
    characterData: true,
    attributes: true,
    attributeFilter: ['aria-label']
  })

  scan(document.body)
})
