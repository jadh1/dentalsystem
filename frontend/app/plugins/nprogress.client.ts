import NProgress from 'nprogress'
import 'nprogress/nprogress.css'

export default defineNuxtPlugin(() => {
  const router = useRouter()

  // Configure NProgress
  NProgress.configure({
    showSpinner: false,
    speed: 200,
    minimum: 0.1,
    // SA-10 a11y sweep (2026-12-11): nprogress's own default template
    // hardcodes `role="bar"` / `role="spinner"` on its two divs — neither
    // is a valid ARIA role (axe-core `aria-roles`, critical), and it is
    // caught on whichever page the bar/spinner still happens to be in the
    // DOM at scan time, since the element mounts on every route change.
    // Same markup/classes (`main.css`'s `#nprogress .bar`/`.peg` selectors
    // still apply), just without the two invalid attributes — a decorative
    // progress indicator has nothing a screen reader needs to announce.
    //
    // nprogress's own `render()` finds these two elements via
    // `barSelector`/`spinnerSelector`, which *default* to `'[role="bar"]'`
    // / `'[role="spinner"]'` — i.e. the library reuses the ARIA attribute
    // as its own internal element lookup, not just as a11y metadata.
    // Dropping the attributes without also repointing the selectors at
    // the (still-present) class names leaves `render()` querying for an
    // element that no longer exists, so every `NProgress.set()` call
    // (including the plain `done()` on every route change) throws
    // `Cannot read properties of null (reading 'style')` — this is what
    // broke the vitest suite the first time this fix was attempted.
    barSelector: '.bar',
    spinnerSelector: '.spinner',
    template: '<div class="bar"><div class="peg"></div></div><div class="spinner"><div class="spinner-icon"></div></div>'
  })

  router.beforeEach(() => {
    NProgress.start()
  })

  router.afterEach(() => {
    NProgress.done()
  })
})
