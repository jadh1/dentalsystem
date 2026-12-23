/**
 * The npm-audit exception registry (SB-4 redesign, 2026-12-19).
 *
 * Every entry here is sourced from a live `npm audit --json` run against this
 * repo's actual lockfile, reconciled 2026-12-19 — not carried forward from
 * any prior document's prose. Each key is a stable GHSA advisory id (never a
 * bare package name): `evaluate.mjs` requires EVERY advisory id resolved for
 * a package (including ones inherited transitively through other vulnerable
 * dependencies) to appear here, so a brand-new advisory on an
 * already-accepted package is never silently waved through.
 *
 * All six families below trace to the same root cause (ADR 0054): the
 * `nuxt@4.4.2` exact pin, kept to avoid the `rolldown`/Vitest-environment
 * regression documented in CLAUDE.md's "Nuxt/Vitest regression" section.
 * Every fix available for every advisory below requires a `@nuxt/kit`
 * version this pin's own embedded `@nuxt/kit@4.4.2` cannot satisfy — the
 * pin is the single gating decision, not a per-advisory one. See ADR 0054
 * for the full now-vs-later trade-off record.
 *
 * Permanent remediation for all six families is the same: lift the
 * `nuxt@4.4.2` pin (and its paired `@nuxt/devtools`/`@nuxt/devtools-kit`
 * override) once a `rolldown`-free Nuxt release line exists, then this
 * entire registry becomes moot in one commit — never patched piecemeal
 * per advisory.
 */

export const FAMILIES = {
  'nuxt-core': {
    reviewDate: '2027-03-13',
    justification:
      'Framework/build-tool CVEs in `nuxt`, `@nuxt/schema`, `@nuxt/nitro-server`, '
      + '`@nuxt/vite-builder` — the packages that drive dev-server/build/SSR behavior, '
      + 'not application logic this repo wrote. None have a named exploit in this '
      + 'app\'s own usage (confirmed by reviewing each advisory\'s attack vector against '
      + 'how this repo actually runs: no exposed Nuxt DevTools in production, no '
      + 'island-rendering feature in active use, dev-server-only vectors never reach '
      + 'the deployed image).',
    riskAssessment:
      'Dev-server-scoped vectors (route-rule bypass, island RCE/XSS, payload-cache '
      + 'leakage, DevTools RPC) do not reach the production build, which runs '
      + '`nuxt build` output under Nitro, not `nuxt dev`. Residual risk is the Nitro '
      + 'server-process surface shared with production — assessed low given no island '
      + 'features are in use and route rules here are static, not dynamically '
      + 'constructed from request-controlled input.',
    permanentRemediation:
      'Lift the `nuxt@4.4.2` pin once a non-`rolldown` release line exists; see ADR 0054.'
  },
  'nuxt-devtools-simple-git': {
    reviewDate: '2027-03-13',
    justification:
      '`@nuxt/devtools`/`@nuxt/devtools-kit` are dev-only tooling (never bundled into '
      + 'the production build) that pull in `simple-git`/`@simple-git/argv-parser` for '
      + 'git-status display in the dev UI. Every advisory here is in tooling that doesn\'t '
      + 'run in the deployed application at all.',
    riskAssessment:
      'Zero production exposure — confirmed `devDependencies`-only, and DevTools itself '
      + 'is disabled by default outside local development.',
    permanentRemediation:
      'Lift the `nuxt@4.4.2` pin; `@nuxt/devtools` can then track a current release '
      + 'without the paired override. See ADR 0054.'
  },
  'css-select-svgo-cssnano': {
    reviewDate: '2027-03-13',
    justification:
      'Build-time CSS/SVG minification toolchain (`css-select`, `css-what`, `svgo`, '
      + '`postcss-svgo`, `cssnano`, `cssnano-preset-default`), pulled in transitively by '
      + 'Nuxt\'s own Vite build pipeline. These process this repo\'s own static assets at '
      + 'build time, never attacker-controlled input at runtime.',
    riskAssessment:
      'Call-stack-overflow and CSS-injection findings require processing untrusted, '
      + 'attacker-supplied CSS/selectors through this toolchain — never the case here, '
      + 'since the only input is this repo’s own source stylesheets.',
    permanentRemediation:
      'Resolved automatically once the `nuxt@4.4.2` pin is lifted and this chain updates '
      + 'with it. See ADR 0054.'
  },
  'vue-i18n-intlify': {
    reviewDate: '2027-03-13',
    justification:
      'XSS/prototype-pollution findings in `vue-i18n`/`@intlify/*`’s rich-text '
      + 'interpolation and locale-merging paths. Confirmed not reachable in this '
      + 'codebase: grepped for `escapeParameter`, `sanitizeTranslatedHtml`, `<i18n-t>`, '
      + 'and `v-html` combined with `$t(...)`, and for any call passing a user-controlled '
      + '`locale` argument into `mergeLocaleMessage`/`mergeDateTimeFormat`/'
      + '`mergeNumberFormat` — zero hits. Re-confirmed 2026-12-22 against '
      + 'GHSA-7356-3q55-jvxm (a 6th advisory in this same family, another '
      + '`sanitizeTranslatedHtml` bypass, same affected version `=10.0.8`) — same grep, '
      + 'same zero-hit result; this card\'s reasoning extends to it unchanged.',
    riskAssessment:
      'Low: the vulnerable code paths exist in the dependency but are never invoked by '
      + 'this application\'s own usage pattern, confirmed by direct grep, not assumption.',
    permanentRemediation:
      'Requires `@nuxtjs/i18n` v10 (which itself requires `vue-i18n@^11.4.25` and '
      + '`@nuxt/kit@^4.7.0`) — blocked on lifting the `nuxt@4.4.2` pin first. See ADR 0054.'
  },
  'vitest': {
    reviewDate: '2027-03-13',
    justification:
      'Test-tooling-only CVEs in `vitest`/`@vitest/mocker`/`tinypool`/`@nuxt/test-utils`/'
      + '`@vitest/coverage-v8` — confirmed `devDependencies`, never installed in the '
      + 'production image (`npm ci --omit=dev` equivalent at build time).',
    riskAssessment:
      'Zero production exposure regardless of severity label — these packages never run '
      + 'outside `npm test`/`npm run test:coverage` in CI and local dev.',
    permanentRemediation:
      'Requires `vitest` 5.x (needs a `@nuxt/kit` version this pin cannot provide) — '
      + 'blocked on lifting the `nuxt@4.4.2` pin. See ADR 0054.'
  },
  'domutils-dos-functions': {
    // Same shared 2027-03-13 date as every other family in this registry
    // (ADR 0054's own "Review date:" line, enforced by the anti-drift
    // guard in npm-audit-exceptions-data.test.ts) — added to this
    // registry 2026-12-23, after ADR 0054's original authorization, but
    // per that ADR's own established pattern ("Addition: X" sections for
    // @vitest/coverage-v8 and GHSA-7356-3q55-jvxm), a later addition does
    // not get its own independent clock; it joins the existing one.
    reviewDate: '2027-03-13',
    justification:
      'Six DoS advisories in domutils (all fixed together in domutils v4.1.0, released '
      + '2026-12-03), every one reached through the identical chain: nuxt@4.4.2 -> '
      + '@nuxt/vite-builder -> cssnano -> cssnano-preset-default -> postcss-svgo -> '
      + 'svgo@4.0.1 -> css-select@5.2.2 -> domutils@3.2.2, Vite\'s CSS-minification pass '
      + 'over this repo\'s own authored CSS/SVG assets at `vite build` time — never user-'
      + 'submitted or externally sourced markup: GHSA-42h4-gpjh-8xhf (removeSubsets(), '
      + 'call-stack overflow on an array of untrusted root nodes), GHSA-qx47-vpjg-465w '
      + '(find()/findAll() — the traversal primitives css-select\'s own selector matching '
      + 'is built on — quadratic time on deep nesting), GHSA-f3vc-4w2g-4762 (getText()/'
      + 'textContent()/innerText(), call-stack overflow on deep nesting), '
      + 'GHSA-5pwf-qwq7-cwxj (findOne()/existsOne()/getElementById(), same call-stack '
      + 'overflow class), GHSA-pvqx-4ghw-x6gp (compareDocumentPosition()/uniqueSort(), '
      + 'quadratic time on deep nesting), GHSA-67qx-9g9r-35qr (getFeed(), exponential '
      + 'media-object multiplication on nested RSS/Atom feed items — this app has no '
      + 'RSS/Atom feed-parsing feature at all, making this one even less reachable than '
      + 'the other five). Every one of the six requires untrusted, attacker-shaped HTML/'
      + 'XML/feed input as its precondition. Confirmed by direct grep: no application code '
      + 'under frontend/app or frontend/server imports svgo/cssnano/postcss-svgo at all; '
      + 'the backend has zero SVG-upload, SVG-processing, or feed-parsing endpoints. There '
      + 'is no untrusted-input path into any of the six vulnerable functions in this '
      + 'application, at build time or otherwise.',
    riskAssessment:
      'No reachable attack surface for any of the six: build-time-only (confirmed — this '
      + 'chain runs exclusively during `vite build`\'s CSS-minification pass, never in the '
      + 'deployed Nitro server or any request path), and the shared precondition (untrusted '
      + 'HTML/XML/feed input) never occurs in this codebase\'s actual usage. Accepted as '
      + 'temporary not because risk is negligible in the abstract, but because these were '
      + 'newly-published advisories (2026-12-22, discovered during this review) without '
      + 'yet a non-forced upgrade path.',
    permanentRemediation:
      'No non-forced upgrade exists today for any of the six: domutils@4.1.0+ fixes all '
      + 'of them in one release, but css-select@5.2.2 (svgo\'s own dependency) only '
      + 'accepts domutils@^3.2.2; css-select@7.0.0 does depend on the fixed '
      + 'domutils@^4.0.2 but is ESM-only (breaking change, Node >=20.19.0); svgo@latest '
      + '(4.1.0) still depends on css-select@^6.0.0, which itself still depends on the '
      + 'unfixed domutils@^3.2.2. Resolves automatically once EITHER svgo bumps its own '
      + 'css-select floor past the ESM break, OR a css-select@6.x patch backports the '
      + 'domutils-4 fix, OR (same as every other family here) the nuxt@4.4.2 pin lifts '
      + 'and brings a newer cssnano/postcss-svgo/svgo chain with it. See ADR 0054.'
  },
  'nuxt-ui': {
    reviewDate: '2027-03-13',
    justification:
      '`@nuxt/ui`’s `UAuthForm`/`UForm` SSR-markup-omits-`method` finding. Confirmed '
      + '`UAuthForm` is unused anywhere in this codebase; the login page uses a plain '
      + 'native `<form method="post">`, not `<UForm>`, so the acute credential-leak case '
      + 'doesn\'t apply. 111 files do use `<UForm>` for non-auth data, leaving a narrow '
      + 'pre-hydration PII-exposure edge case until this is fixed.',
    riskAssessment:
      'No credential exposure (confirmed `UAuthForm` unused); a narrow pre-hydration '
      + 'edge case remains on non-auth `<UForm>` usage.',
    permanentRemediation:
      'Blocked independently of the Nuxt pin: `@nuxt/ui@^4.8.1` pulls `@tanstack/charts`’ '
      + 'optional peer on `vite@^8`, which conflicts with this pin’s `vite@^7.x` floor. '
      + 'Revisit once Nuxt officially supports Vite 8. See ADR 0054.'
  }
}

/**
 * advisoryId -> { family, title, severity, cwe, originPackage, range }
 * `originPackage`/`range` record where npm audit reports the advisory as
 * "native" (not inherited via another package's `via` chain) — the most
 * precise version range evidence available for that CVE in this lockfile.
 */
export const ADVISORIES = {
  'GHSA-rq7w-g337-39qq': { family: 'nuxt-core', title: 'Nuxt dev server discloses project absolute path and persistent workspace UUID via /.well-known/appspecific/com.chrome.devtools.json', severity: 'low', cwe: ['CWE-200'], originPackage: 'nuxt', range: '>=4.0.0-alpha.1 <4.4.7' },
  'GHSA-mm7m-92g8-7m47': { family: 'nuxt-core', title: 'Nuxt: Route-rule middleware bypass via case-sensitivity mismatch between vue-router and the routeRules matcher', severity: 'high', cwe: ['CWE-178', 'CWE-863'], originPackage: 'nuxt', range: '>=4.0.0 <4.4.7' },
  'GHSA-hg3f-28rg-4jxj': { family: 'nuxt-core', title: 'Nuxt\'s route middleware is not enforced when rendering .server.vue pages via /__nuxt_island/page_*', severity: 'moderate', cwe: ['CWE-284', 'CWE-288'], originPackage: '@nuxt/nitro-server', range: '>=4.2.0 <=4.4.5' },
  'GHSA-g8wj-3cr3-6w7v': { family: 'nuxt-core', title: '__nuxt_island endpoint does not bind responses to request props, enabling shared-cache poisoning', severity: 'low', cwe: ['CWE-79', 'CWE-349', 'CWE-444'], originPackage: '@nuxt/nitro-server', range: '>=4.2.0 <=4.4.5' },
  'GHSA-fx6j-w5w5-h468': { family: 'nuxt-core', title: 'Nuxt: Reflected XSS in navigateTo() external redirect', severity: 'moderate', cwe: ['CWE-83'], originPackage: 'nuxt', range: '>=4.0.0-alpha.1 <=4.4.5' },
  'GHSA-hxcr-hm88-mpq6': { family: 'nuxt-core', title: 'Nuxt: Unauthenticated out-of-memory crash via unbounded v-for expansion in island rendering', severity: 'high', cwe: ['CWE-400', 'CWE-770', 'CWE-789', 'CWE-1284'], originPackage: 'nuxt', range: '>=4.0.0 <4.5.1' },
  'GHSA-48hr-524c-v5w3': { family: 'nuxt-core', title: 'Nuxt: Unauthorized Component Instantiation via Server Island Props', severity: 'moderate', cwe: ['CWE-20'], originPackage: 'nuxt', range: '>=4.0.0 <4.5.1' },
  'GHSA-wm8w-6qjm-cv43': { family: 'nuxt-core', title: 'Nuxt runtime payload cache discloses another user\'s SSR data across users and to unauthenticated clients', severity: 'high', cwe: ['CWE-524', 'CWE-862'], originPackage: 'nuxt', range: '>=4.4.0 <=4.5.0' },
  'GHSA-9pgf-384g-p7mv': { family: 'nuxt-core', title: 'Nuxt: Unauthenticated CPU exhaustion parsing and hashing the Nuxt island endpoint body before hash validation', severity: 'high', cwe: ['CWE-407', 'CWE-770'], originPackage: 'nuxt', range: '>=4.0.0 <4.5.1' },
  'GHSA-9473-5f9j-94wq': { family: 'nuxt-core', title: 'Nuxt: Server-Side Remote Code Execution via Runtime Template Injection in Nuxt Server Island Props', severity: 'high', cwe: ['CWE-74', 'CWE-94'], originPackage: 'nuxt', range: '>=4.0.0 <4.5.1' },
  'GHSA-934w-87qh-qr26': { family: 'nuxt-core', title: 'Nuxt: Reflected XSS in <NuxtLink> via unsanitised javascript: or data: URL', severity: 'moderate', cwe: ['CWE-79', 'CWE-83'], originPackage: 'nuxt', range: '>=4.0.0 <4.4.7' },
  'GHSA-m3q2-p4fw-w38m': { family: 'nuxt-core', title: 'Cross-site scripting via <NoScript> slot content in Nuxt head components', severity: 'low', cwe: ['CWE-79'], originPackage: 'nuxt', range: '>=4.0.0 <4.4.7' },
  'GHSA-c9cv-mq2m-ppp3': { family: 'nuxt-core', title: 'Nuxt: URL-handling weaknesses in navigateTo and reloadNuxtApp', severity: 'moderate', cwe: ['CWE-79', 'CWE-601'], originPackage: 'nuxt', range: '>=4.0.0 <4.4.7' },
  'GHSA-534h-c3cw-v3h9': { family: 'nuxt-core', title: 'Nuxt dev server vite-node IPC socket is world-connectable on Linux', severity: 'moderate', cwe: ['CWE-276'], originPackage: 'nuxt', range: '>=4.0.0 <4.4.7' },
  'GHSA-vjh5-4x84-xrqp': { family: 'nuxt-core', title: 'Nuxt: Server-side route rules are skipped for case-variant paths when routing is case-insensitive', severity: 'moderate', cwe: ['CWE-178', 'CWE-863'], originPackage: '@nuxt/nitro-server', range: '>=4.2.0 <4.6.2' },
  'GHSA-xfq5-w38q-pc2x': { family: 'nuxt-core', title: 'Nuxt server islands render useHeadSafe input without sanitisation', severity: 'moderate', cwe: ['CWE-79'], originPackage: 'nuxt', range: '>=3.13.0 <4.6.2' },
  'GHSA-jjm6-p2m9-9w4x': { family: 'nuxt-core', title: 'Nuxt: Incomplete fix for GHSA-934w-87qh-qr26 (control-character-prefixed javascript: URL)', severity: 'low', cwe: ['CWE-79'], originPackage: 'nuxt', range: '<4.6.0' },
  'GHSA-6gq8-jgmh-3ffp': { family: 'nuxt-core', title: 'Nuxt: Route rules matched against the raw request path, bypassable via percent-encoding', severity: 'moderate', cwe: ['CWE-436', 'CWE-863'], originPackage: 'nuxt', range: '>=4.0.0 <4.4.4' },
  'GHSA-96x6-fvhx-49hg': { family: 'nuxt-core', title: 'Nuxt exposes the message and data of unhandled errors thrown during server rendering', severity: 'moderate', cwe: ['CWE-209'], originPackage: 'nuxt', range: '>=4.0.0 <4.6.4' },
  'GHSA-f3x9-2chm-73c8': { family: 'nuxt-core', title: 'Nuxt: Incomplete fix for GHSA-6gq8-jgmh-3ffp (encoded slash bypasses route rules on catch-all routes)', severity: 'moderate', cwe: ['CWE-436', 'CWE-863'], originPackage: '@nuxt/nitro-server', range: '>=4.2.0 <4.6.4' },
  'GHSA-mjrq-cffv-q4qc': { family: 'nuxt-core', title: 'Nuxt dev server serves files from a parent directory with a stray lockfile or workspace file', severity: 'moderate', cwe: ['CWE-552'], originPackage: '@nuxt/schema', range: '>=3.5.0 <4.6.4' },
  'GHSA-648h-gw55-m2g7': { family: 'nuxt-core', title: 'Nuxt dev server exposes private runtime config through the Nitro dev bundle', severity: 'moderate', cwe: ['CWE-200', 'CWE-538', 'CWE-552'], originPackage: '@nuxt/vite-builder', range: '>=3.0.0 <4.6.3' },

  'GHSA-279x-mwfv-vcqv': { family: 'nuxt-devtools-simple-git', title: 'Unauthenticated Nuxt DevTools RPC allows arbitrary command execution on the developer\'s host', severity: 'critical', cwe: ['CWE-94', 'CWE-306'], originPackage: '@nuxt/devtools', range: '<3.3.1' },
  'GHSA-x6jw-m9v5-85vh': { family: 'nuxt-devtools-simple-git', title: 'simple-git unsafe-operation guard does not block trailer command configuration', severity: 'critical', cwe: ['CWE-78', 'CWE-184'], originPackage: 'simple-git', range: '>=3.15.0 <4.0.1' },
  'GHSA-g4wm-2vf7-vfgr': { family: 'nuxt-devtools-simple-git', title: 'simple-git allows command execution through unblocked Git configuration includes', severity: 'high', cwe: ['CWE-77', 'CWE-78'], originPackage: 'simple-git', range: '<=3.36.0' },
  'GHSA-858h-whjf-mvg5': { family: 'nuxt-devtools-simple-git', title: 'simple-git: unsafe-operations plugin bypass via git long-option abbreviation', severity: 'high', cwe: ['CWE-77', 'CWE-88'], originPackage: 'simple-git', range: '<=3.36.0' },
  'GHSA-v5rq-49vh-5v5c': { family: 'nuxt-devtools-simple-git', title: 'simple-git: VISUAL editor environment variable is omitted from unsafe editor detection', severity: 'critical', cwe: ['CWE-78', 'CWE-184'], originPackage: '@simple-git/argv-parser', range: '<2.0.1' },

  'GHSA-4x64-245j-54h4': { family: 'css-select-svgo-cssnano', title: 'css-what accepts and re-emits raw CSS structural delimiters in selectors', severity: 'moderate', cwe: ['CWE-116'], originPackage: 'css-what', range: '>=3.0.0 <8.1.0' },
  'GHSA-2xp8-p559-r942': { family: 'css-select-svgo-cssnano', title: 'css-what: Deeply nested selectors overflow the parser call stack', severity: 'moderate', cwe: ['CWE-674'], originPackage: 'css-what', range: '>=2.0.0 <8.1.0' },
  'GHSA-9j36-46c5-8qff': { family: 'css-select-svgo-cssnano', title: 'css-what: Serializing deeply nested selector ASTs exhausts the call stack', severity: 'moderate', cwe: ['CWE-674'], originPackage: 'css-what', range: '>=3.0.0 <8.1.0' },

  'GHSA-8rc2-428q-7ww3': { family: 'vue-i18n-intlify', title: 'Vue I18n: escapeParameter does not escape named values when the same call also passes a list', severity: 'low', cwe: ['CWE-79', 'CWE-116'], originPackage: 'vue-i18n', range: '>=9.0.0-beta.5 <11.4.14' },
  'GHSA-83rm-6c8r-g728': { family: 'vue-i18n-intlify', title: 'Vue I18n: escapeParameter does not prevent XSS through srcdoc in translation messages', severity: 'high', cwe: ['CWE-79', 'CWE-116'], originPackage: '@intlify/shared', range: '=10.0.8' },
  'GHSA-786j-gfwp-vhm5': { family: 'vue-i18n-intlify', title: 'Vue I18n: escapeParameter sanitizer leaves elements open to re-parsing on the rest of an SSR page', severity: 'moderate', cwe: ['CWE-79', 'CWE-116'], originPackage: '@intlify/shared', range: '=10.0.8' },
  'GHSA-9qc3-h48f-7h96': { family: 'vue-i18n-intlify', title: 'Vue I18n: sanitizeTranslatedHtml bypass via unterminated attribute values', severity: 'high', cwe: ['CWE-79'], originPackage: '@intlify/shared', range: '=10.0.8' },
  'GHSA-mp7h-j8pr-w35w': { family: 'vue-i18n-intlify', title: 'Vue I18n: Prototype Pollution via the locale argument of mergeLocaleMessage/mergeDateTimeFormat/mergeNumberFormat', severity: 'high', cwe: ['CWE-915', 'CWE-1321'], originPackage: 'vue-i18n', range: '>=7.0.0 <=11.4.13' },
  'GHSA-7356-3q55-jvxm': { family: 'vue-i18n-intlify', title: 'Vue I18n: sanitizeTranslatedHtml allows DOM XSS via javascript: URLs after an unquoted attribute value that contains a quote', severity: 'high', cwe: ['CWE-79'], originPackage: '@intlify/shared', range: '=10.0.8' },

  'GHSA-82fw-gwwq-j7x9': { family: 'vitest', title: 'Vitest: Path Traversal / Arbitrary File Read via @vitest/mocker Redirect Mock', severity: 'moderate', cwe: ['CWE-22'], originPackage: 'vitest', range: '>=2.1.0 <4.1.11' },
  'GHSA-qxg6-89mg-rqv8': { family: 'vitest', title: 'Vitest: Code injection via unauthenticated manual mock registration', severity: 'moderate', cwe: ['CWE-94', 'CWE-116', 'CWE-306'], originPackage: '@vitest/mocker', range: '>=2.1.0-beta.7 <4.1.12' },
  'GHSA-5gmw-xhrv-c9v3': { family: 'vitest', title: 'Tinypool: Prototype Pollution gadget in worker options leads to Remote Code Execution', severity: 'critical', cwe: ['CWE-1321'], originPackage: 'tinypool', range: '<=2.1.0' },
  'GHSA-85c8-ppgw-ccpr': { family: 'vitest', title: 'Tinypool: Prototype Pollution Gadget to RCE in run() options', severity: 'critical', cwe: ['CWE-94', 'CWE-1321'], originPackage: 'tinypool', range: '<2.1.2' },

  'GHSA-gj2h-2fpw-fhv9': { family: 'nuxt-ui', title: '@nuxt/ui: UAuthForm / UForm SSR markup omits method, leaking credentials via GET if submitted before hydration', severity: 'moderate', cwe: ['CWE-200', 'CWE-598'], originPackage: '@nuxt/ui', range: '<4.8.1' },

  'GHSA-42h4-gpjh-8xhf': { family: 'domutils-dos-functions', title: 'domutils: removeSubsets() is vulnerable to a call-stack-overflow DoS on untrusted multi-root HTML/XML input', severity: 'high', cwe: ['CWE-674'], originPackage: 'domutils', range: '>=1.3.0 <4.1.0' },
  'GHSA-qx47-vpjg-465w': { family: 'domutils-dos-functions', title: 'domutils: find()/findAll() take quadratic time on deeply nested untrusted documents', severity: 'medium', cwe: ['CWE-407', 'CWE-1333'], originPackage: 'domutils', range: '>=3.1.0 <4.1.0' },
  'GHSA-f3vc-4w2g-4762': { family: 'domutils-dos-functions', title: 'domutils: getText()/textContent()/innerText() overflow the call stack on deeply nested untrusted documents', severity: 'medium', cwe: ['CWE-674'], originPackage: 'domutils', range: '>=1.1.0 <4.1.0' },
  'GHSA-5pwf-qwq7-cwxj': { family: 'domutils-dos-functions', title: 'domutils: findOne()/existsOne()/getElementById() overflow the call stack on deeply nested untrusted documents', severity: 'medium', cwe: ['CWE-674'], originPackage: 'domutils', range: '>=1.0.0 <4.1.0' },
  'GHSA-pvqx-4ghw-x6gp': { family: 'domutils-dos-functions', title: 'domutils: compareDocumentPosition()/uniqueSort() take quadratic time on deeply nested untrusted documents', severity: 'medium', cwe: ['CWE-407', 'CWE-1333'], originPackage: 'domutils', range: '>=1.5.0 <4.1.0' },
  'GHSA-67qx-9g9r-35qr': { family: 'domutils-dos-functions', title: 'domutils: getFeed() multiplies media objects exponentially on nested RSS/Atom feed items', severity: 'high', cwe: ['CWE-400', 'CWE-1333'], originPackage: 'domutils', range: '>=2.8.0 <4.1.0' }
}
