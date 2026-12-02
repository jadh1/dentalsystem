# DentistFlow Rebranding and Identity Migration Plan

**Status:** DRAFT, corrected revision. Read-only preparation only. No source, config, database, Docker, or deployment changes have been made as part of producing this document. The full regression suite referenced in the authoring request was running during preparation; implementation requires separate, explicit authorization after that regression completes.

**Revision note:** this is the second and final reconciliation pass, accepted as the implementation design subject to this round's corrections. It does not repeat the original inventory or the first correction's git-history forensics; it (a) prefers clean, single-step migrations over release-based compatibility windows everywhere this project controls all affected environments, (b) corrects module-manifest authorship handling so original-author credit is never overwritten by product branding, (c) completes the branding mechanism's runtime behavior and adds automated consistency verification, (d) removes functional defaults that silently point at upstream's real infrastructure, (e) completes the database migration design against the actual Alembic revision graph and its full, enumerated consumer list, (f) sharpens the licensing conclusion so it neither overstates nor understates risk, and (g) corrects the rollback procedure so code, schema, browser state, and container versions are rolled back together, never a bare git revert. Every numbered correction below cites exactly what changed from the prior revision.

**Authoritative naming convention** (as specified by the requester):

| Element | Value |
|---|---|
| Product/display name | DentistFlow |
| Lowercase technical identifier | `dentistflow` |
| Uppercase technical identifier | `DENTISTFLOW` |
| Environment variable prefix | `DENTISTFLOW_` |
| Package / service / container identifiers | `dentistflow`, adapted per naming convention |
| Production domain | **Not assumed.** No `dentistflow.*` domain registration has been confirmed; this plan does not hardcode one anywhere. |

This plan reuses the project's existing roadmap artifacts (`BASE_SYSTEM_FINDINGS.md`, `BASE_SYSTEM_REPAIR_PLAN.md`, `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md`, `EXISTING_SYSTEM_READINESS_REPORT.md`) rather than introducing a parallel phase structure. Findings **B17**, **B18**, **B46**, **C4**, and **E8** are treated as the load-bearing context throughout — see §14.

---

## 1. Executive Summary

Dentisflow is being renamed to DentistFlow as a permanent product-identity change, not a cosmetic frontend tweak and not a blind global find-and-replace. Four read-only inventory passes (backend, frontend/user-facing, infrastructure, documentation/licensing) were run against the current `main` branch to establish ground truth before any implementation work. The headline findings:

1. **There is no centralized branding/identity configuration today.** B18 is confirmed still unimplemented. §3.11 specifies the single authoritative mechanism (one canonical value, correctly propagated to both runtimes, with automated consistency verification, §5-strengthened) that this rename builds and that closes the root cause, not just this one instance of it.
2. **Most occurrences are safe, direct text/metadata swaps** — including, after this correction, module-manifest `"author"` fields that name the *original authors* (`"Dentisflow Core Team"`, `"Dentisflow Contributors"`, and three individual contributor handles): **none of these are renamed.** Product branding and original authorship are different facts; renaming the brand does not make DentistFlow the author of code it did not write. See §4.1.
3. **No external consumer of this specific project's webhook header, plugin entry-point group, environment variables, CLI name, or browser-stored preferences was found** (§1.1). Per this round's correction, every one of these is migrated with a **clean, single coordinated change** — not a release-based dual-support window — because this project controls every environment where they're currently set. The one genuine exception is the `migration_import` module's persisted `dentisflow_table`/`dentisflow_id` columns, which get a real, fully-designed (not executed) Alembic migration against every actual consumer, enumerated in §4.4.
4. **Functional defaults that silently depend on upstream's real infrastructure are corrected, not merely left alone.** `EMAIL_FROM_ADDRESS`, the GHCR image path, and the docs-URL default currently point at real addresses/domains/images this project does not control (§6.3) — kept as-is, they would make a DentistFlow deployment silently operate under someone else's identity. This plan replaces them with defaults that fail safely instead.
5. **E8 (commercial licensing verification) is explicitly unresolved and this plan does not resolve it, and does not claim rebranding is risk-free.** No `LICENSE` file exists on `main`. A real, historical `LICENSE` file was recovered from disconnected git history (§8.2) — material evidence, but its applicability to *this* imported snapshot and the authority of whichever entity is the real current licensor both remain unresolved, not settled by the recovery. This plan explicitly distinguishes internal technical preparation (what this document covers) from authorized internal use, public distribution, commercial SaaS operation, and white-label commercialization (none of which it authorizes) — see §8.4 and §10.1.
6. **A successful technical regression does not imply licensing, external-infrastructure, or commercial-release readiness.** See §10.1 — these are tracked as separate, independent gates, and passing one is never read as evidence toward another.
7. Named Docker volumes, the Postgres database name/user, and all persisted schema identifiers remain **out of scope** for cosmetic renaming. §6.1's pin is now **live-confirmed**, not inferred: the local dev stack is actually running, and its real volumes/network are exactly `dentisflow_pgdata`/`dentisflow_storage_data`/`dentisflow_default` — pinning the Compose project name to `dentisflow` matches live, observed state. The same confirmation still needs running against any prod/Coolify deployment separately before the pin is added there (§6.1).

The remaining sections give the full inventory (§2), the concrete user-facing (§3), technical (§4), and infrastructure (§5) changes, the consolidated risk register (§6), what must happen outside this repository (§7), the licensing/attribution constraints (§8), a batch plan reusing existing roadmap phases (§9), migration/rollback strategy (§10), a verification matrix (§11), a recurrence-prevention mechanism (§12), acceptance criteria (§13), and the explicit roadmap mapping (§14).

---

## 1.1 Deployment Reality — Evidence from Git History (Established Before Proposing Any Compatibility Mechanism)

This subsection exists because the original draft proposed backward-compatibility windows (dual webhook headers, dual entry-point discovery, env-var fallbacks) without first establishing whether this specific project has any external consumers who would actually be affected. It does. The evidence below settles that question as far as the repository can settle it, and the rest of this plan is corrected to match.

**Finding 1 — this checkout's remote is not the upstream project's remote.** `git remote -v` reports `origin = https://github.com/jadh1/dentalsystem.git`. The product's own documentation (`CHANGELOG.md`, commit messages, `MAINTAINERS.md`/`CONTRIBUTING.md` git history) consistently refers to the GitHub org `dentisflow` and the domain `dentisflow.com` as the upstream open-source project's own identifiers. This checkout is a separate remote.

**Finding 2 — `main`'s entire history is 20 commits deep, rooted in a single squash import.** `git rev-list --count HEAD` = 20. `git rev-list --max-parents=0 HEAD` = one root commit, `8d492b00 "Initial commit"`, which alone added 3,523 files / 562,792 lines — the entire codebase (backend, frontend, docs, scripts, module tree) in one commit, with no prior incremental history. The 19 commits after it (`git log --oneline --reverse` from `d22eff27` through `81c2c401`) are this project's own real, incremental work: UI components, module fixes, CI fixes, a calendar-sync scaffold, a clinic-logo-upload feature, etc. **`main` has no commit-by-commit development history before the snapshot import, and the snapshot's own history is not part of `main`'s ancestry.**

**Finding 3 — the upstream project's real history exists in this same `.git`, but is disconnected from `main`.** `git log --all` and `git tag -l` surface a second, much larger graph: tags `v2.0.0` through `v2.11.0` (16 tags), reachable from `2be477ab` (the tip of that lineage) with **1,732 commits**, real merge-PR references (`Merge pull request #417/#419 from dentisflow/chore/...`), and named individuals (`Ramon Martinez <ramon@dentaltix.com>`, matching `MAINTAINERS.md`'s listed maintainer). Checked directly: `git merge-base HEAD 2be477ab` (and the same check against `v2.0.0` and `v2.5.0`) returns **no common ancestor at all**. These two graphs are disjoint. The old tags are almost certainly inert remnants of however this checkout's source tree was obtained (e.g., a snapshot/export from a real clone, re-initialized as a fresh repository) — they are not reachable from any branch (`git tag --merged HEAD` is empty) and play no role in `main`'s actual state.

**Finding 4 — the upstream project is a real, operating commercial SaaS, and it is not this project.** `backend/app/modules/verifactu/README.md:39` and `sistema_informatico.py:7` (both present in the **current** working tree, not just old history) state plainly: *"Managed SaaS at `dentisflow.com` | The SaaS operator (e.g. Dentared Odontology Services S.L.)"* and *"SaaS hosted by Dentared S.L. → Dentared is the producer."* `CHANGELOG.md:783` (also current) independently corroborates the disjoint graph's own PR numbers: *"License: Licensor set to Dentared Odontology Services S.L. (#417, #419)."* The demo host (`scripts/dentisflow-reset-demo.sh`'s hardcoded Coolify project ID), the GHCR image namespace (`ghcr.io/dentisflow/...`), `docs.dentisflow.com`, and `status.dentisflow.com` all belong, on this evidence, to that real, already-operating SaaS — **not to this fork.**

**Conclusion, applied throughout this plan:**
- There is no evidence this project has its own production customers, its own self-hosted installations in the wild, its own published container images anyone pulls from, its own demo server, or its own external webhook/integration partners. The entry-point plugin group, the webhook signing header, the GHCR image path, and the demo-host scripts are architecturally real and functionally wired (confirmed by code inspection — see §4), but there is no evidence of independent external consumption *of this fork specifically*. Upstream's SaaS at `dentisflow.com` (operated by Dentared Odontology Services S.L., per the project's own current documentation) is where real external consumers of those surfaces, if any exist today, almost certainly live — and that is explicitly not this project to migrate, version, or make promises about.
- **Default posture, corrected from the original draft:** where a compatibility mechanism's only justification was "an external consumer might already depend on this," and no such consumer is evidenced for *this* project, this plan now recommends a **clean, direct rename in a single coordinated change**, not a dual-support/deprecation-window mechanism. This applies concretely to the `dentisflow.modules` entry-point group (§4.2) and the `X-Dentisflow-Signature` webhook header (§4.2).
- This conclusion does **not** extend to persisted runtime data (databases, volumes) that *this* project's own deployments — including any existing dev/staging environment — may already hold. That risk is independent of external consumers and is unaffected by this finding; §4.3/§6 still recommend leaving the DB name/user and volume identifiers untouched.
- If the operator of this project has in fact stood up a separate, persistent deployment (a staging server, an early customer, a webhook integration already configured against this specific codebase) that this repository-only analysis cannot see, that fact overrides this section's default and the compatibility procedures documented inline at §4.2/§6/§10 should be used instead. This is the one fact in this plan that only the operator can confirm; everything else above is read directly from the repository.

---

## 2. Complete Occurrence Inventory

Four independent read-only passes were run (full source material retained in this session; representative/high-value findings summarized here with exact file:line references). Raw hit counts were in the ~1,000+ range across the whole repository; this section presents the classified result, not the raw dump.

### 2.1 Backend (`backend/`)

| Category | Representative finding | Disposition |
|---|---|---|
| Package metadata | `backend/pyproject.toml:6` `name = "dentisflow"`; `backend/dentisflow.egg-info/*` (auto-regenerated) | Direct rename |
| Plugin entry-point contract | `backend/pyproject.toml:79` `[project.entry-points."dentisflow.modules"]`; `backend/app/core/plugins/loader.py:47,70` `ENTRY_POINT_GROUP = "dentisflow.modules"` | **Direct rename, single change** (corrected, §1.1/§4.2 — no external package found registered against this group; dual-support only if the operator later confirms one exists) |
| Python import paths | none — confirmed via targeted grep; the package is `app.*`, "dentisflow" only ever appears as a string | N/A |
| API identity | `backend/app/main.py:134` `title="Dentisflow API"`; `:334` `"message": "Dentisflow API"` (API root response body) | Direct rename (confirm no client parses the root message string) |
| CLI | `backend/app/cli/__main__.py:15-16` `prog="dentisflow"`; `bin/dentisflow` wrapper script name | Direct rename, no symlink kept — see §4.2 (corrected: clean migration, we control every environment) |
| Environment variable names | `DENTISFLOW_VAPID_PRIVATE_KEY`/`_SUBJECT`, `DENTISFLOW_FRONTEND_ROOT`, `DENTISFLOW_MODULE_LAYERS_MOUNT`, `DENTISFLOW_MODULE_PKG_ROOT`, `DENTISFLOW_MIGRATION_SOURCE`, `DENTISFLOW_CONFIRM_MIGRATION_DB`, `DENTISFLOW_DEV_MODULE_SCAN`, `DENTISFLOW_REPO_ROOT`, `DENTISFLOW_BACKEND_ROOT`, `DENTISFLOW_PANO_APP`/`_PYTHON`, `DENTISFLOW_VERSION` — all in `backend/app/config.py` (lines 175-196) and consumers listed in the backend agent's findings | **Direct rename, single coordinated change, no fallback** (corrected, §4.2 — every environment these are set in is one this project controls) |
| Database identifiers | `docker-compose.yml:5-13` `POSTGRES_DB:-dental_clinic`, `POSTGRES_USER:-dental` (dev); `:41-49` test DB (disposable, tmpfs) | Dev DB default: **out of scope, do not rename** (see §6). Test DB: safe to rename freely — stateless. |
| Persisted schema | `backend/app/modules/migration_import/models.py:135-136` columns `dentisflow_table`, `dentisflow_id` on `migration_import_entity_mappings` (persisted in every clinic DB with legacy-import history) | **Renamed via a prepared, reviewed Alembic migration (`mig_0005`, revising actual head `mig_0004`) — not left as-is.** Full design, consumer enumeration (~24 files), locking/failure handling, and verification sequence in §4.4; executed in Batch 5 (§9), not yet run |
| JWT issuer/audience | none found | N/A |
| Cache/Redis namespaces | none found (no Redis client is actually wired in `backend/app/core`) | N/A |
| Storage path prefixes | `backend/app/modules/media/storage/__init__.py:37`, `backend/app/modules/documents/service.py:57` — `tempfile.mkdtemp(prefix="dentisflow_test_storage_"/"dentisflow_test_documents_")`, test-only | Direct rename |
| Event bus topics | none found — `EventType` names follow `domain.verb`, no product prefix | N/A |
| Logging | `backend/app/core/security/router.py:22` `logging.getLogger("dentisflow.csp")` | Direct rename; flag for anyone with log-routing rules keyed on this name |
| Test fixtures/infra | `backend/tests/__init__.py:1`, `backend/tests/fixtures/__init__.py:1`, `backend/tests/test_entry_point_parity.py:3-4,30,51` (asserts the entry-point group string) | Direct rename, including `test_entry_point_parity.py` — updated to assert `dentistflow.modules` directly (corrected, §4.2: no shim kept by default for this project, so there is nothing for the test to "track") |
| Webhook contract | `backend/app/core/webhooks/signing.py:19` `SIGNATURE_HEADER = "X-Dentisflow-Signature"` — module docstring states explicitly this is "a public contract once shipped"; actually wired into `integrations/gateway.py`'s delivery path, but that module's own `CLAUDE.md` confirms no admin UI exists yet for a clinic to create a subscription | **Direct rename, single change** (corrected, §1.1/§4.2 — no plausible existing consumer without the UI; dual-send only if the operator confirms one was created directly via the API) |
| Regulatory identifiers | `backend/app/modules/verifactu/services/{sistema_informatico,xml_builder}.py` default `nombre_sistema = "Dentisflow"` (submitted to Spain's AEAT); `backend/app/modules/nav_online/models.py:54` default `software_id = "DENTISFLOW-00000001"` (Hungary NAV Online Számla) | **Needs compatibility/compliance review** — not a text swap, see §6 |
| i18n locale strings | 107 occurrences across 88 locale files in 9 modules, all 13 locales (not just en/fr/ar) | Direct rename across **all 13 locales** — this is a proper-noun substitution, not a translation rewrite, so it is not limited to the 3 officially-maintained locales (corrected, §3.9) |
| Email templates | `backend/templates/email/base.html` and ~114 locale-specific templates — see §3 | Mixed, see §3 |

Full category-by-category detail (including the zero-hit categories: JWT, cache, event bus, Python import paths) is preserved from the originating inventory pass and available on request; nothing material was omitted from the table above.

### 2.2 Frontend / user-facing (`frontend/`, `backend/templates/`)

See §3 for the full classified breakdown. Headline counts: ~16 hardcoded literals across 6 auth/nav Vue files, 5 i18n keys × 3 locales (en/fr/ar) = 15 occurrences, 114 email template files, 2 PDF footer strings in `backend/app/modules/{billing,budget}/pdf.py` (outside the originally-scoped `backend/templates/` directory — PDFs are generated from inline HTML in Python, not Jinja templates), 2 domain references (`dentisflow.com`, `docs.dentisflow.com`), and 2 storage-key names (`dentisflow_locale` cookie, `dentisflow:locale` localStorage key).

Zero hits confirmed for: PWA manifest/service worker (feature does not exist), custom loading/error pages (do not exist — Nuxt defaults are used), public marketing/landing pages (do not exist), and patient-facing pages (this app is staff-only). **Not zero, corrected:** the `backend/app/modules/*/frontend` Nuxt layers carry 83 files with product-name hits, not "a small number" — fully enumerated in §3.9, not a follow-up sweep still owed. Favicon/icon **filenames** contain no product name, but 3 of 4 SVG files' internal `aria-label`/comment text does — see §3.12; §2 is corrected here specifically because the original pass checked filenames only.

### 2.3 Infrastructure (`docker-compose*.yml`, `Caddyfile`, `.github/workflows/`, `monitoring/`, `scripts/`, `bin/`)

See §5 for the full breakdown. Headline: container image refs (`ghcr.io/dentisflow/dentisflow-backend`/`-frontend`) in `docker-compose.prod.yml:31,105` — **corrected: these are real, currently-pullable upstream images, not placeholders; §6.3 replaces the default rather than just renaming the path**; zero hits in `Caddyfile` (fully parameterized, no hardcoded hostname); the YAML volume *keys* (`pgdata`, `storage_data`, `caddy_data`, `caddy_config`, `kuma_data`) are text-brand-neutral, but **the actual Docker volumes Compose creates from them are not** — live-confirmed in §6.1 as `dentisflow_pgdata`/`dentisflow_storage_data` for the dev deployment, which is why §6.1 pins the Compose project name rather than leaving this as "no action needed"; `scripts/dentisflow-reset-demo.sh`/`.cron` are deployed-by-path files on a host not confirmed to belong to this project (§1.1) — its hardcoded `COOLIFY_PROJECT` default is removed, not merely renamed (§6.3); `.env.prod.example`/`.env.example` carry `DENTISFLOW_VERSION`, `EMAIL_FROM_NAME`/`EMAIL_FROM_ADDRESS` (the latter two corrected to fail-safe defaults, §6.3, not direct-renamed), and the `dental_clinic`/`dental` DB defaults (out of scope, unchanged).

### 2.4 Documentation and licensing (`docs/**`, root governance files, `CHANGELOG.md`)

133 files match "dentisflow" (any case) across documentation. Breakdown by group: root docs (2), per-module `CLAUDE.md` (9) and `CHANGELOG.md` (11), ADRs (21, historical), `docs/technical/*` (30, mostly current-state), `docs/technical/<module>/*` (8, current-state), `docs/user-manual/**` (29, current-state, user-facing), `docs/modules/*` (5), `docs/features/*` (7), `docs/checklists/*` (1), `docs/diagrams/*` (2), `docs/portal/*` (1), `docs/superpowers/{plans,specs}/*` (3, dated point-in-time snapshots), `docs/` root (3). See §8 for the licensing-specific documents and §14 for roadmap-document handling.

---

## 3. User-Facing Branding Changes

### 3.1 Login, registration, password recovery
Hardcoded `alt="Dentisflow"` / visible text literals in `frontend/app/pages/{login,forgot-password,reset-password,set-password,setup}.vue` (e.g. `login.vue:111,117,218`). Direct text swap once the identity source in §3.5 exists.

### 3.2 Navigation / dashboard chrome
`frontend/app/layouts/default.vue:137,150,266,276` (desktop + mobile sidebar, `aria-label` and visible text, duplicated between the two layouts); `frontend/app/layouts/public.vue:16,23`. Direct swap.

### 3.3 Settings and administration
**No product-identity branding setting exists.** What exists is strictly per-clinic: `frontend/app/components/settings/pages/ClinicInfoPage.vue` + `frontend/app/components/shared/LogoUpload.vue` let each clinic upload its own logo onto `Clinic.logo` (`frontend/app/types/index.ts:59,78`). **This is tenant data and must never be touched by the rename.** No `app_name`/`product_name`/`site_name`/`branding` constant exists in `frontend/` or `backend/app/config.py`/`backend/app/core/settings/*`. This confirms B18 is unimplemented (§14) and is why §9 treats building the centralized branding config as a prerequisite batch rather than deferring it.

### 3.4 Browser titles and metadata
`frontend/nuxt.config.ts:83` (`app.head.title: 'Dentisflow'`), `frontend/app/app.vue:28` (`useHead` override) — both replaced by the canonical mechanism (§3.11), not a literal swap. `frontend/nuxt.config.ts:115` (`docsUrl` default `https://docs.dentisflow.com`) is a **domain reference** — corrected (§6.3): changed to `""` immediately, using the code's own already-supported "empty disables the help button" behavior, rather than waiting on a `docs.dentistflow.*` registration that doesn't exist yet. This is not an exception to "do not assume a production domain" — it is the resolution of it: disable the surface rather than leave it pointed at a domain this project doesn't control.

### 3.5 Favicons, PWA, loading/error pages
Favicon/icon **filenames** (`favicon.svg`, `logo-icon.svg`, `logo-mark.svg`, `logo-horizontal.svg`) contain no product name — no file rename needed. **Corrected, per §3.12/§3.11: three of the four files' internal content does carry the product name** (`aria-label`/comment text), and the fix is not a filename change or a one-time content edit — those three become dynamically-rendered Nitro server routes (§3.11) so their text tracks the canonical value automatically; `favicon.svg` (confirmed text-free) stays a static file untouched. PWA manifest/service worker and custom loading/error pages do not exist in this codebase — nothing to rename, and no new branding surface should be introduced as a side effect of this plan.

### 3.6 Public and patient-facing pages
No marketing/landing pages and no distinct patient-portal pages exist in `frontend/app` (staff-only app). **Corrected — not "a small number... outside scope":** the module frontend layers under `backend/app/modules/*/frontend` carry 83 files with product-name hits, fully enumerated in §3.9 (predominantly locale JSON files across all 13 locales in 9 modules, plus a handful of named Vue components). This is covered by this plan's Batch 2 (§9), not deferred to a separate follow-up sweep.

### 3.7 Email templates (`backend/templates/email/`)
`base.html` carries the shared defaults that every email inherits: `:6` page title fallback <code v-pre>{{ subject | default('Dentisflow') }}</code>, `:242` logo-area fallback <code v-pre>{{ clinic_name | default('Dentisflow') }}</code>, `:265` footer **`Powered by <a href="https://dentisflow.com">Dentisflow</a>`**. The fallback-default pattern (`clinic_name | default('Dentisflow')`) already correctly isolates the product-name default from each clinic's own branding — this is good news: the swap is a single literal change per occurrence, not a structural one. The `dentisflow.com` link is a **domain reference** requiring separate DNS/redirect coordination, not a pure text edit (§7). A handful of templates hardcode the name outside the `default` filter (`password_reset.html/.txt`, `copilot_morning_digest.html`, `verifactu_cert_expiry.txt`) — same direct-swap treatment. **Corrected to match §3.9's scope decision:** 114 template files total across all locale directories carry this pattern, and all of them get the literal product-name substitution — this is a proper-noun swap, not a translation rewrite, so it is not limited to the en/fr/ar actively-maintained set. The project's translation-scope convention (en/fr/ar only for *new keys/content*) does not apply here, since no new translated content is being added in any locale — only an existing proper noun is being replaced with another, identically, everywhere it already appears.

### 3.8 PDF documents (invoices, budgets, prescriptions, reports)
No PDF Jinja templates exist under `backend/templates/`. The "Generated by Dentisflow" footer is hardcoded Python string formatting in `backend/app/modules/billing/pdf.py:776` and `backend/app/modules/budget/pdf.py:627`. Direct swap, but scope this explicitly — it was not where the original category definition expected it, and a mechanical search limited to `backend/templates/` would have missed it entirely.

### 3.9 Product-name substitution across all locale files — corrected scope

The original draft limited the i18n swap to the 3 officially-maintained locales (en/fr/ar) and treated the other 10 as "a separate decision." Corrected: **this is a product-name substitution, not a translation rewrite**, so it is not the same category of risk the project's normal i18n-scope convention (new keys/strings only go into en/fr/ar) exists to guard against. Where legally permitted (§8), the same literal-name swap applies across every existing locale file, not only the 3 maintained ones — a proper noun is not linguistic content requiring translation judgment.

- **Main app, en/fr/ar (officially supported — all translation QA happens here):** exactly 5 i18n keys carry the product name (15 total occurrences): `app.name` (being removed per §3.11, not swapped), `setup.success`, `dashboard.welcome`, `patients.quickActions.shareText`, `patients.quickActions.setPasswordSubtitle`.
- **Main app, other locales + module frontend layers, all 13 locales:** the backend inventory pass found 107 occurrences across 88 locale files in 9 modules; the module-frontend-layer sweep for this correction found **83 files** under `backend/app/modules/*/frontend/` matching the product name — the large majority are i18n locale JSON files (all 13 locales, not just en/fr/ar) in `calendar_sync`, `copilot`, `india_gst`, `leads`, `migration_import`, `razorpay`, `telephony`, `verifactu`, and `whatsapp_webhook`; a handful are Vue components (`budget/frontend/pages/p/budget/[token].vue`'s cookie-name comment, `nav_online/frontend/components/NavOnlineSettingsPage.vue`'s regulatory placeholder — already covered at §4.3, `periodontogram/frontend/composables/usePerioHeatmap.ts` and `.../components/PerioArchBlock.vue`, `verifactu/frontend/pages/settings/verifactu/producer.vue`, and `notifications/frontend/public/push-sw.js` — already covered at §3.10). All of these are mechanical value swaps.
- **Every other already-correct string, in every locale, must remain byte-identical.** This is a proper-noun substitution capped at the literal occurrences enumerated above and in §2; it is not license to touch any other translated content, per B46's explicit preservation instruction (§14), which this plan does not narrow.
- **Officially supported languages remain en/fr/ar** — this substitution pass does not change translation-QA ownership or imply the other 10 locales become actively maintained going forward; it only means their existing, already-translated files get the same narrow proper-noun swap everyone else gets, consistent with how the brand name appears in them today.

### 3.10 Accessibility labels and notifications
`aria-label="Dentisflow"` (nav sidebar, both layouts) and `alt="Dentisflow"` (5 auth-page logos) are the only accessibility-label hits; direct swap. No dedicated toast/push-notification template exists outside the i18n keys already counted in §3.9.

### 3.11 One authoritative branding mechanism — strengthened

**One canonical platform identity configuration, with exactly one place an operator sets it:** the env var `DENTISTFLOW_PRODUCT_NAME` (default `DentistFlow`), set once in `.env`. Everything else in this section is about how that single value correctly reaches both runtimes, and how its reaching them is machine-verified rather than merely documented.

**Backend.** `backend/app/config.py`'s `Settings` reads `DENTISTFLOW_PRODUCT_NAME` directly. It becomes the single input consumed by: the FastAPI `title=`, the Jinja `default()` fallback value passed into email template context (replacing the hardcoded literal in `base.html` and the locale templates, §3.7), and the PDF footer string builder in `billing/pdf.py`/`budget/pdf.py` (§3.8) — all read the same settings attribute, never an independently-typed literal.

**Frontend — corrected Nuxt runtime behavior, dev and prod.** The prior revision said the frontend reads "the identical variable" via `runtimeConfig.public.productName` without checking how Nuxt actually resolves that at each stage. Checked against this project's own `frontend/nuxt.config.ts` (lines 100-122) and its already-working precedent for exactly this problem:
- `runtimeConfig.public` entries in this codebase already follow a working pattern — e.g. `docsUrl: process.env.NUXT_PUBLIC_DOCS_URL || 'https://docs.dentisflow.com'` (line 115). Nuxt's own convention is that any `runtimeConfig.public.<key>` is automatically overridable at **server start** (not build time) by an environment variable named `NUXT_PUBLIC_<KEY_IN_SNAKE_CASE>` — confirmed by this file's own existing use of that exact mechanism for `docsUrl`, `apiBaseUrl`, and `demoMode`.
- In **development** (`npm run dev`), `nuxt.config.ts` is re-evaluated on every dev-server (re)start and reads `process.env` live — changing `.env` and restarting `npm run dev` is sufficient.
- In **production**, this project's `frontend/Dockerfile.prod` runs `npm run build` then serves the result with a long-running Nitro Node server (`node .output/server/index.mjs`) — it is **not** statically generated (`nuxt generate`) and not prerendered. This matters: Nitro's server build re-resolves `NUXT_PUBLIC_*` environment variables **at container start**, not baked permanently into the build artifact at image-build time. **Consequence: changing `DENTISTFLOW_PRODUCT_NAME` and restarting the frontend container is sufficient in production too — no image rebuild required** — exactly like the existing `docsUrl`/`DOCS_URL` precedent already deployed in `docker-compose.prod.yml:111` (`NUXT_PUBLIC_DOCS_URL: ${DOCS_URL:-...}`).
- **The naming indirection this requires, following that exact existing precedent:** the operator sets one variable, `DENTISTFLOW_PRODUCT_NAME`, in `.env`. Each compose file's environment block maps it twice — once verbatim for the `backend` service, once under the Nuxt-required name for the `frontend` service:
  ```yaml
  backend:
    environment:
      DENTISTFLOW_PRODUCT_NAME: ${DENTISTFLOW_PRODUCT_NAME:-DentistFlow}
  frontend:
    environment:
      NUXT_PUBLIC_PRODUCT_NAME: ${DENTISTFLOW_PRODUCT_NAME:-DentistFlow}
  ```
  This is not two independently-maintained defaults — it is one operator-facing value, mapped through Compose (the same indirection pattern this file already uses for `DOCS_URL` → `NUXT_PUBLIC_DOCS_URL`), read by two runtimes under the environment-variable names each of them specifically requires.
- In `frontend/app/...`, this replaces the hardcoded literals in `nuxt.config.ts`'s `app.head.title`, `app.vue`'s `useHead()` call, and the auth-page/nav-chrome literals in §3.1/§3.2. The currently-dead `app.name` i18n key (§3.9) is removed, not wired up separately — a second, independently-translated copy of the same value is exactly the "independently maintained branding default" this correction prohibits. The i18n keys that need the product name **interpolate** it from `runtimeConfig.public.productName` (e.g. `t('dashboard.welcome', { name: productName })`) instead.

**No independently maintained branding defaults, anywhere.** This is now an explicit, checkable property, not just an intent: every backend surface reads `Settings.DENTISTFLOW_PRODUCT_NAME`; every frontend surface reads `useRuntimeConfig().public.productName`; neither has its own hardcoded literal fallback string anywhere in application code (the env var's own default value, `"DentistFlow"`, is the *only* hardcoded occurrence of the name left in the codebase outside documentation and the static assets below).

**B18's existing design** (`BASE_SYSTEM_REPAIR_PLAN.md` item 40 — clinic-level logo/colors/sender-identity/reply-to/footer config) is extended, not duplicated: the env-var value above is what a clinic's branding config *falls back to* when no clinic-level override is set, exactly mirroring the existing `clinic_name | default(...)` pattern already in `base.html`. **Existing clinic-specific branding configuration and tenant isolation are unaffected and unexamined further here** — `Clinic.logo` and every per-clinic setting are tenant data, read and written exactly as before; the canonical mechanism sits strictly underneath them and is never consulted when a clinic override is present.

**Static asset branding — the inconsistency is resolved structurally, not merely flagged for a human to remember.** A static SVG file in `frontend/public/` cannot read a runtime environment variable, full stop — no amount of "verification" closes that gap if the asset itself stays static while the product name becomes configurable. The three affected files (`logo-icon.svg`, `logo-mark.svg`, `logo-horizontal.svg` — §3.12) are therefore **converted from static public files into Nitro server routes that render the SVG on request, interpolating the canonical name:**

```
frontend/public/logo-icon.svg        → removed
frontend/public/logo-mark.svg        → removed
frontend/public/logo-horizontal.svg  → removed
frontend/server/routes/branding/logo-icon.svg.ts        → new
frontend/server/routes/branding/logo-mark.svg.ts        → new
frontend/server/routes/branding/logo-horizontal.svg.ts  → new
```

Each new route reads `useRuntimeConfig().public.productName`, substitutes it into the original SVG markup (same artwork, same `<path>` data — only the `aria-label`/comment text becomes a template interpolation instead of a literal), and responds with `Content-Type: image/svg+xml`. Every `<img src="/logo-icon.svg">`-style reference in `login.vue`, `forgot-password.vue`, `reset-password.vue`, `set-password.vue`, `setup.vue`, `layouts/default.vue`, `layouts/public.vue` (§3.1/§3.2) is updated to point at `/branding/logo-icon.svg` etc. instead. `favicon.svg` is **not** converted — confirmed in §3.12 to contain no text at all, so it carries no inconsistency to resolve and stays a plain static file.

**Required XML-safety handling — this is a genuine injection surface, not a cosmetic concern, and must be designed in from the start, not patched afterward.** `productName` is sourced from an environment variable (§3.11), which an operator can set to arbitrary text — the route's handler must **XML-escape** the value (`&` → `&amp;`, `<` → `&lt;`, `>` → `&gt;`, `"` → `&quot;` at minimum) before interpolating it into the `aria-label` attribute or the XML comment, using a proper XML-escaping helper (Nitro/Node's ecosystem has several; do not hand-roll a partial replace that misses an operator, and never interpolate raw into the comment syntax `<!-- ... -->`, which has its own injection surface — a value containing the literal substring `-->` could prematurely close the comment and inject sibling markup into the response). Without this, a misconfigured or malicious `DENTISTFLOW_PRODUCT_NAME` value (e.g. containing a literal `"` followed by an `onerror=` or a `--><script>` fragment) breaks the attribute boundary or escapes the comment, turning a config value into the kind of attribute/markup injection this correction explicitly requires be prevented. This applies to all three converted routes identically. Add a focused unit test (`frontend/tests/branding-svg-escaping.test.ts`) that sets `productName` to a deliberately hostile string (e.g. `Acme" onclick="alert(1)` and `Acme--><script>alert(1)</script>`) and asserts the rendered SVG's `aria-label` attribute and comment remain well-formed XML with the hostile string inert — in addition to, not instead of, the cross-runtime consistency test above.

**With this change, there is exactly one mechanism, and it reaches every surface including the static assets, safely** — changing `DENTISTFLOW_PRODUCT_NAME`/`NUXT_PUBLIC_PRODUCT_NAME` and restarting the frontend container now updates the SVG accessibility text too, automatically, with no separate manual asset-editing step, nothing left for a human to remember, and no injection risk introduced by making a previously-static value configurable.

**Automated consistency verification — corrected to actually test cross-runtime agreement, not two runtimes independently agreeing with themselves.** The prior revision's design asserted the backend's title matches its *own* `DENTISTFLOW_PRODUCT_NAME` and, separately, that the frontend's title matches its *own* `NUXT_PUBLIC_PRODUCT_NAME` — which proves each runtime is internally consistent, but says nothing about whether the two environment variables were ever actually set to the *same* value, which is precisely the failure mode a misconfigured deployment (or a white-label variant someone only half-wires) would produce. The explicit instruction that independent tests using independently configured env vars don't prove cross-runtime consistency is correct, and the design is replaced with one genuine integration test:

- **`scripts/test_branding_consistency.py`** (new, run in CI after both stacks are up — e.g. in the existing `e2e` CI job alongside Playwright, not as a backend-only or frontend-only unit test): sets **one** non-default test value, `TEST_PRODUCT_NAME = "Acme Dental Test"`, exported as `DENTISTFLOW_PRODUCT_NAME` for the backend container and, through the same compose indirection pattern used in production, as `NUXT_PUBLIC_PRODUCT_NAME` for the frontend container — the same single source variable, the same indirection path that production actually uses, not a test-only shortcut.
- With both containers running against that shared override, the test makes **seven** real, observed checks against every surface §3.11 claims the mechanism reaches — not a representative sample of them:
  1. `GET /api/v1` on the backend — response body's product-name field.
  2. A rendered-HTML fetch of the frontend's `/login` page — `<title>` and the visible logo `alt`/`aria-label` text.
  3. `GET /branding/logo-icon.svg` — rendered `aria-label` attribute.
  4. `GET /branding/logo-mark.svg` — rendered `aria-label` attribute.
  5. `GET /branding/logo-horizontal.svg` — rendered `aria-label` attribute.
  6. **Email template**: `docker exec` into the running backend container and call the same template-rendering function the app uses to send mail (`base.html` rendered with no `clinic_name` override) — assert the rendered default-fallback text.
  7. **PDF footer**: `docker exec` into the running backend container and call `billing/pdf.py`'s footer-string builder directly with no clinic override — assert its output.
- **The assertion that matters is that all seven observed values equal each other and the single injected override** — not that each independently matches its own configuration source. A deployment where the backend and frontend env vars were accidentally set to two different values, or where only the HTTP-facing surfaces were updated but the email/PDF code paths still read a stale literal, fails this test immediately — exactly the class of bug the corrected design exists to catch and the prior "two independent tests" design could not have caught.

### 3.12 SVG asset content — corrected (filenames being brand-neutral does not mean the file content is)

Direct inspection of the four SVG assets in `frontend/public/` (text search, since SVG is XML, not a binary format) found:
- `favicon.svg` — no text match; purely vector shapes. Nothing to change.
- `logo-icon.svg` — contains the literal string `Dentisflow` **twice**: in a `<!-- comment -->` and in `role="img" aria-label="Dentisflow"`.
- `logo-mark.svg` — contains `aria-label="Dentisflow mark"`.
- `logo-horizontal.svg` — contains `aria-label="Dentisflow"`.
None of these three contain a visible rendered wordmark (they're abstract icon marks, confirmed by reading their path data) — the brand text exists only in accessibility/metadata attributes, not as drawn letterforms. Still a real, required fix: screen readers announce these exact strings today. **Not a one-time literal swap** — these three files are converted to dynamically-rendered Nitro server routes per §3.11, so their accessibility text tracks the canonical `DENTISTFLOW_PRODUCT_NAME`/`NUXT_PUBLIC_PRODUCT_NAME` value automatically going forward, rather than being hand-edited once and risking drift on the next rebrand or white-label variant.

---

## 4. Technical Identifier Changes

### 4.1 Direct, low-risk renames
Package name (`backend/pyproject.toml`), FastAPI `title=`, CLI `prog=`/help text, logger name `dentisflow.csp`, all test-fixture docstrings, `tempfile.mkdtemp` prefixes (test-only), and the large body of docstring/comment mentions scattered through ~60 module files (sampled and confirmed uniform in pattern: brand-name references in prose, no functional role).

**Module manifest `"author"` field — corrected again: none of these are renamed.** The prior revision treated `"Dentisflow Core Team"` and `"Dentisflow Contributors"` as product-branding labels and proposed renaming them to the DentistFlow equivalent. That was wrong: these two values and the three individual handles below are all the **same kind of fact** — who originally wrote the module — and product ownership, current maintenance, and original authorship are separate concepts (this round's explicit correction). Across module manifests, `grep -rh '"author"'` finds:
- `"Dentisflow Core Team"` and `"Dentisflow Contributors"` — the upstream project's own team/contributor-base label, identifying who actually wrote that code. **Not renamed.** This project did not author these modules; renaming the label to say "DentistFlow Core Team" would misattribute authorship to an entity that did not write them, which is exactly the authorship misrepresentation this correction prohibits — the fact that this project now distributes the code under a different product name does not change who wrote it.
- `"Valeriooooh"`, `"lamanji"`, `"tresundios"` — individual contributors' GitHub handles, matching named credits in `CONTRIBUTING.md`'s git history (§8.5). **Not renamed**, for the same reason.

**Net effect: zero module-manifest `"author"` fields are touched by this rename.** If this project's own current maintainer(s) author a *new* module from scratch going forward, that new module's `"author"` field is free to name them or this project — this plan has no opinion on future original authorship, only on not overwriting past authorship that already exists.

### 4.2 Surfaces previously flagged as "needs a compatibility shim" — corrected per §1.1's evidence

All three items below were originally scoped with mandatory dual-support/deprecation windows on the assumption that external consumers already depend on them. §1.1 found no evidence of such consumers for *this* project (as distinct from upstream's own `dentisflow.com` SaaS). Each is corrected to a direct-rename default, with the original compatibility procedure preserved as a documented, named fallback to use only if the operator confirms a real consumer this analysis could not see.

- **`dentisflow.modules` entry-point group** (`backend/pyproject.toml:79`, `backend/app/core/plugins/loader.py:47,70`). All 20 of this project's own modules carrying `"category": "community"` (`activity_journal`, `calendar_sync`, `contacts`, `expenses`, `inventory`, `lab_orders`, `leads`, `medical_reference`, `medication_catalog`, `patient_relationships`, `patient_segments`, `recall_reminders`, `staff_tasks`, `staff_attendance`, `sms_gateway`, `telephony`, `treasury`, `whatsapp_kapso`, `treatment_consumables`, `whatsapp_webhook`) live inside this same repository and are discovered via this same `pyproject.toml` — "community" here is a product-category label, not evidence of a separately-published, externally-maintained package. No module package registered under this entry-point group from *outside* this repository was found. **Default: direct rename of the group string to `dentistflow.modules` in a single change**, with `backend/tests/test_entry_point_parity.py` updated to assert the new name only. *Fallback, only if a real external module package is confirmed to exist:* dual-scan both group names for one minor release, then drop the old one.
- **`X-Dentisflow-Signature` webhook header** (`backend/app/core/webhooks/signing.py:19`, wired into `backend/app/modules/integrations/gateway.py:22,166,172`'s `WebhookGateway.deliver`). The feature is real and functionally complete ("Phase 1" per `backend/app/modules/integrations/CLAUDE.md`: subscription CRUD, outbox-backed delivery, HMAC signing, eight triggers) — but that same `CLAUDE.md` states explicitly: *"Zapier/Make/n8n apps and the admin UI are follow-up PRs, not in this module yet."* With no admin UI for a clinic to ever create a subscription, and no evidence from §1.1 of any external integration already configured against this specific project, there is no plausible existing consumer of this exact header on this exact deployment. **Default: direct rename to `X-DentistFlow-Signature` in a single change.** *Fallback, only if the operator confirms a real subscription/consumer already exists (e.g. created directly via the API, bypassing the missing UI):* send both headers for a defined window, notify that specific consumer, then drop the old header.
- **Already-deployed `DENTISFLOW_*` environment variables** (`DENTISFLOW_VAPID_*`, `DENTISFLOW_FRONTEND_ROOT`, `DENTISFLOW_MODULE_LAYERS_MOUNT`, `DENTISFLOW_MODULE_PKG_ROOT`, `DENTISFLOW_MIGRATION_SOURCE`, `DENTISFLOW_CONFIRM_MIGRATION_DB`, `DENTISFLOW_VERSION`) — **corrected again: clean rename, no fallback.** The prior revision kept a read-new-fallback-to-old mechanism here on the reasoning that it's "our own config, so the risk is real regardless of external consumers." This round's correction overrides that: a fallback is a release-based compatibility mechanism, and per the explicit instruction, those are only justified by an *established requirement* — and the only environments where these names are set are ones this project controls entirely (§1.1: no external consumer, no separately-operated deployment evidenced). **Default: rename every one of these variables directly to its `DENTISTFLOW_*` equivalent in `backend/app/config.py`, `.env.example`, `.env.prod.example`, and every compose file, in one coordinated change.** The one-time manual step this creates — "update your local `.env`'s variable names" — is documented plainly in the PR description and `CHANGELOG.md`, not papered over with fallback code. If, after Batch 0, the operator identifies a specific already-running deployment of this fork whose `.env` cannot be edited in lockstep with the code deploy, that specific case gets the originally-proposed read-new-fallback-to-old mechanism as a named, scoped exception — not a default.
- **CLI identifier** (`bin/dentisflow`) — same correction: direct rename to `bin/dentistflow` in the same change, with no forwarding symlink kept "for one release." We control every environment that invokes this script (local dev shells, any CI job); a symlink held open indefinitely is itself the kind of unestablished compatibility mechanism this correction removes. Document the rename in `CHANGELOG.md` so anyone with a local shell alias notices once.
- **Browser-stored locale preference** (`dentisflow_locale` cookie, `frontend/nuxt.config.ts:194`; `dentisflow:locale` localStorage key, `frontend/app/constants/storage.ts:2`) — corrected to a **one-time migration**, not an indefinite dual-read. `frontend/app/plugins/locale.client.ts` already contains exactly this pattern today for a different transition (its own comment: *"The `dentisflow_locale` cookie... is the authoritative store since #235. localStorage is kept as a fallback: pre-cookie users get their saved language restored here, and `setLocale` then writes the cookie..."*). The new key rename follows the same shape, but completes it instead of leaving it open-ended: on that same plugin's run, if `dentistflow:locale`/`dentistflow_locale` is absent and the old `dentisflow:locale`/`dentisflow_locale` is present, read the old value, call `i18n.setLocale()` (which writes both new storage locations), and then explicitly `localStorage.removeItem()` the old key. One visit per returning user migrates them; the code path checking for the old key can itself be deleted after one release, since by then any browser that was going to visit again already has (this removal-after-one-release is deleting now-dead code, not maintaining a compatibility shim).

### 4.3 Brand-neutral by design — not renamed for cosmetic reasons
- `dental_clinic`/`dental` Postgres DB name and user defaults (dev, test — the test DB is disposable/tmpfs and safe either way, but renaming the dev default without a real migration step just breaks every existing developer's local volume for zero branding benefit). These names are already generic, not Dentisflow-branded — there is no cosmetic reason to touch them at all, brand change or not.
- Verifactu `nombre_sistema` and NAV Online `software_id` regulatory-submission defaults — these are legal/compliance identifiers recorded against already-submitted records under Spanish RRSIF and Hungarian NAV Online Számla rules respectively. Treat any change here as its own deliberate, documented compliance decision (consistent with how the existing roadmap treats E8-adjacent decisions), not as part of a mechanical brand sweep.
- JWT claims, Redis/cache keys, event-bus topic names — confirmed zero hits; nothing to do.

### 4.4 `migration_import` module's `dentisflow_table`/`dentisflow_id` columns — complete (still unexecuted) Alembic migration design

**Nothing in this subsection has been run. No execution evidence exists for any claim below — every "verifies," "confirms," or "passes" describes a planned step, not an observed result.** This is a design, reviewed against the actual repository state, not a test report.

**Actual Alembic revision graph — verified by reading every file in the branch, not assumed.** `backend/app/modules/migration_import/migrations/versions/` contains four revisions, chained as: `mig_0001` (initial, `down_revision = "0001"`, `branch_labels = ("migration_import",)`) → `mig_0002` (`down_revision = "mig_0001"`) → `mig_0003` (`down_revision = "mig_0002"`) → `mig_0004` (`down_revision = "mig_0003"`, widens `source_canonical_uuid` from `VARCHAR(36)` to `VARCHAR(64)` — confirmed by reading its content directly; it does not touch `dentisflow_table`/`dentisflow_id`). **The actual current head of this branch is `mig_0004`, not `mig_0001`** — the prior revision of this plan incorrectly targeted `mig_0001` as the parent revision, which would have produced a second, conflicting head. Corrected below.

**Schema-level risk, re-confirmed:** neither column participates in the table's `UniqueConstraint` (`uq_migration_entity_mapping_lookup`: `clinic_id`/`source_system`/`entity_type`/`source_canonical_uuid`) or its `Index` (`ix_migration_entity_mapping_clinic_entity`: `clinic_id`/`entity_type`); no `ForeignKey` targets either column. `ALTER TABLE ... RENAME COLUMN` is PostgreSQL catalog-metadata only — it rewrites zero row data and does not require a table rewrite.

**PostgreSQL locking, process shutdown, and safe failure handling — corrected and completed:**
- `RENAME COLUMN` takes an `ACCESS EXCLUSIVE` lock on the table for the duration of the statement, but because it only edits `pg_attribute` catalog rows, the statement itself completes in milliseconds regardless of table size — the lock is real but brief, **provided no other session is already holding a conflicting lock on the table when the migration starts.**
- **Every process capable of accessing this table, enumerated, not assumed:** this project runs background jobs via `AsyncIOScheduler` (APScheduler), initialized in-process inside the same FastAPI app via `init_scheduler()`/`shutdown_scheduler()` called from `backend/app/main.py`'s lifespan handler (lines 123-129) — confirmed by reading `backend/app/core/scheduler.py` directly. **There is no separate worker/celery container in any compose file** (`docker-compose.yml`, `.prod.yml`, `.coolify.yml` each checked — only `db`, `db_test`, `mailpit`, `backend`, `frontend`, plus `caddy` in prod). Consequence: stopping the single `backend` service/container stops the scheduler in the same action — there is no second process to separately stop. This is stated as a confirmed fact, not an assumption, because a future change that *does* split the scheduler into its own process would silently invalidate it.
- **Bounded lock acquisition, in case a stray connection outlives the stopped backend** (an abandoned debug session, a lingering `psql` shell, a connection pool that hasn't actually closed yet): wrap the migration's `alter_column` calls with an explicit, short `lock_timeout`, e.g. `op.execute("SET lock_timeout = '5s'")` immediately before the two `alter_column` statements in `upgrade()` (and the equivalent in `downgrade()`). Without this, a blocked `ACCESS EXCLUSIVE` acquisition waits indefinitely by Postgres's default, which turns "the backend didn't actually fully stop" into a silent hang instead of a visible, fast failure.
- **Safe failure handling if the lock isn't acquired in time:** the migration aborts with a clear `LockNotAvailable` error after 5 seconds rather than hanging. The required response is to check `SELECT pid, query, state FROM pg_stat_activity WHERE query ILIKE '%migration_import_entity_mappings%'` for the blocking session, terminate or wait for it, and confirm the `backend` container is actually stopped (not just restarting) before retrying — never retry the migration in a loop against an unidentified lock holder, since that risks running the migration partially if the lock clears mid-retry in an unexpected order relative to application restarts.
- **Required sequencing, restated with the above folded in: stop the `backend` service (which also stops the in-process scheduler) → run `mig_0005` with the bounded `lock_timeout` → start the `backend` service running the already-renamed code** — one deploy, in that order, not two independent steps that could interleave. This is a brief-downtime migration by design, not a zero-downtime one; attempting zero-downtime here (a blue/green deploy with old and new code running against the table simultaneously) would require a genuine expand/contract pattern (add new columns, dual-write, backfill, drop old columns) this plan does not propose, since the columns are internal-only with no external reader to justify that complexity.

**Full enumerated consumer list — every ORM, query, and migration-import file that reads or writes these two column names, found by grepping the entire `backend/` tree, not just the mappers directory as the prior revision assumed:**
- `models.py:135-136` — the `mapped_column` attribute definitions themselves, plus the docstring at `models.py:111` (*"→ Dentisflow row"*).
- `service.py:644,697,750` — three query-builder references (`EntityMapping.dentisflow_id`, including a join condition against `BudgetItem.id` at line 697).
- `binaries/ingest.py:128,135` — one docstring example and one query.
- `mappers/base.py` — the shared `MappingResolver` base class itself: lines 72, 102, 106, 111, 121-122, 133, 149-150, 153, 156, 166, 196-197 (ten-plus distinct references, including the method parameter names `dentisflow_table`/`dentisflow_id` and a docstring).
- **Every individual mapper that calls the resolver**, each passing `dentisflow_table=`/`dentisflow_id=` as keyword arguments: `fiscal_document.py`, `recall.py`, `pharmacological_history.py`, `patient_alert.py`, `user.py`, `debt.py`, `budget.py`, `fiscal_document_line.py`, `document.py` (plus an explanatory comment at lines 51-52), `payment.py` (two call sites), `applied_treatment_phase.py`, `budget_line.py`, `professional.py`, `catalog_variant.py`, `catalog.py` (two call sites), `patient_client_link.py` (three call sites), `appointment.py` (two call sites), `patient.py`, `catalog_item.py`, and `applied_treatment.py` (six call sites — the largest single consumer).
- **Three test files reference the columns directly** and must be updated in the same change or they fail against the renamed schema: `backend/tests/modules/migration_import/test_debt_mapper.py`, `test_appointment_notes_routing.py`, `test_applied_treatment_non_clinical_note.py`.
- **Checked and confirmed absent:** no Pydantic request/response schema anywhere in `backend/app` exposes `dentisflow_table`/`dentisflow_id` by name — `EntityMapping` is never serialized out through the API, consistent with the module's own `CLAUDE.md` describing it as purely internal bookkeeping. No raw SQL string (outside the ORM query builder) references either column name.

That is roughly 20 mapper files plus the base resolver, the service layer, the binaries ingester, and three test files — all renamed in the same PR as the migration itself; a partially-renamed consumer set is not an intermediate state this plan accepts at any point.

**Corrected migration (file to add: `mig_0005_rename_dentisflow_columns.py`, revising the actual head `mig_0004` — not created or run as part of producing this plan):**

```python
"""Rename dentisflow_table/dentisflow_id to dentistflow_table/dentistflow_id.

Revision ID: mig_0005
Revises: mig_0004
"""

def upgrade() -> None:
    # Bounded lock wait: fail fast and loudly if some other session still
    # holds a lock on this table, instead of hanging indefinitely (Postgres's
    # default with no lock_timeout set).
    op.execute("SET lock_timeout = '5s'")
    op.alter_column(
        "migration_import_entity_mappings", "dentisflow_table",
        new_column_name="dentistflow_table",
    )
    op.alter_column(
        "migration_import_entity_mappings", "dentisflow_id",
        new_column_name="dentistflow_id",
    )

def downgrade() -> None:
    op.execute("SET lock_timeout = '5s'")
    op.alter_column(
        "migration_import_entity_mappings", "dentistflow_table",
        new_column_name="dentisflow_table",
    )
    op.alter_column(
        "migration_import_entity_mappings", "dentistflow_id",
        new_column_name="dentisflow_id",
    )
```

`mig_0001_initial.py` and `mig_0002`–`mig_0004` are **left untouched** — historical migrations are never edited after the fact (same rule as §8.6); this is a new migration appended to the chain, not a retroactive edit.

**Required verification sequence, in this order, none of it executed yet:**
1. **Verify the backup/restoration procedure first, before touching any persistent data** (per this correction's explicit requirement) — not after. Take a backup via the existing `db backup` CLI command (§10), restore it to a scratch database, and confirm the restore succeeds and shows the pre-migration column names. Do not proceed to step 2 until this succeeds.
2. **Fresh installation:** run `alembic upgrade heads` from zero on an empty database; confirm `mig_0005` applies cleanly after `mig_0004` with no manual intervention.
3. **Existing installation, upgrade:** against a database already at `mig_0004` with real `migration_import_entity_mappings` rows (seeded via the demo/test fixtures, or a sanitized copy of real data if one exists), run `alembic upgrade mig_0005`. Compare **every row** in the table before and after — not a sample — on both renamed columns; row count must match exactly; no row's values may differ.
4. **Downgrade:** run `alembic downgrade mig_0004` against the post-upgrade database. Repeat the full-table comparison from step 3 against the pre-upgrade snapshot; confirm an exact match, proving the downgrade is a true inverse, not merely "a downgrade function that happens to exist."
5. **Re-upgrade:** run `alembic upgrade mig_0005` again from the downgraded state, and repeat the full-table comparison once more, to confirm the migration is idempotent across an upgrade/downgrade/upgrade cycle and not merely correct the first time.
6. Update every consumer enumerated above in the same change, then run the module's full existing test suite, including `backend/tests/test_uninstall_roundtrip.py` and the three migration-specific test files named above, and confirm all pass against the renamed schema.

**None of steps 1–6 have been performed. This design is submitted for review; it becomes "tested" only once each step has actually been run and its output recorded, and this document will not claim otherwise until that happens.**

---

## 5. Infrastructure Changes

| Item | Location | Action |
|---|---|---|
| Container images | `docker-compose.prod.yml:31,105` → `ghcr.io/dentisflow/dentisflow-backend`/`-frontend` | **Corrected, final — no assumed registry or namespace, not even `ghcr.io/dentistflow`.** The hardcoded path is replaced with a fully operator-supplied, required reference per §6.3: `image: ${DENTISTFLOW_BACKEND_IMAGE:?Set DENTISTFLOW_BACKEND_IMAGE to your backend image reference}` / `${DENTISTFLOW_FRONTEND_IMAGE:?...}`. Compose fails immediately with that message if unset, rather than silently pulling upstream's real image or guessing a namespace this project hasn't registered. Whatever registry the operator actually uses (GHCR, Docker Hub, private, or a local build) is supplied as one complete string, not assembled from a baked-in prefix. |
| `container_name` | `docker-compose.yml:63` `dentisflow-mailpit` | Direct rename — dev-only, cosmetic |
| Docker networks | none declared explicitly in any compose file (`docker-compose.yml:229-231` has no `networks:` key); Compose therefore creates an implicit default network named `<project>_default` | **Corrected finding — see below.** Not brand-neutral by accident; it is directly tied to the Compose *project name*, which is a real, triggerable risk, not merely a hypothetical one |
| Docker volumes | `pgdata`, `storage_data`, `caddy_data`, `caddy_config`, `kuma_data` declared with no `name:` override and not marked `external: true` (`docker-compose.yml:229-231`) | **Corrected finding — see below.** The declared keys are brand-neutral text, but the actual on-disk volumes Compose creates are not simply `pgdata` etc. |
| CI/CD job/workflow names | `.github/workflows/{ci,release,health}.yml` | Zero hits in job/workflow identifiers; GHCR path in `release.yml`/`health.yml` is already derived dynamically from <code v-pre>${{ github.repository }}</code> and resolves itself if/when the GitHub org/repo is renamed (a decision this plan does not make) |
| Reverse proxy | `Caddyfile` | Zero hits — fully parameterized via `${PUBLIC_URL}`; no change needed |
| Demo-host automation | `scripts/dentisflow-reset-demo.sh`, `scripts/dentisflow-reset-demo.cron` | Filenames and internal log tags carry the product name; these are **deployed by path** (`/usr/local/bin/...`, `/etc/cron.d/...`) on a live demo host. Renaming in the repo does nothing until someone manually re-deploys — treat as a runbook step, not an automatic consequence (§10) |
| CLI wrapper | `bin/dentisflow` | Direct rename, no symlink kept — see §4.2 (corrected: clean migration, we control every environment) |
| Production env template | `.env.prod.example:1,13,46-47` | `DENTISFLOW_VERSION` → `DENTISTFLOW_VERSION` plus the two new required `DENTISTFLOW_BACKEND_IMAGE`/`DENTISTFLOW_FRONTEND_IMAGE` variables (replacing any implicit image default, above); `EMAIL_FROM_ADDRESS=noreply@dentisflow.com` → the production startup-validator design in §6.3 (fails fast if left unset/placeholder in `ENVIRONMENT=production`, unaffected in dev/test where Mailpit catches everything); `EMAIL_FROM_NAME=Dentisflow` → `DENTISTFLOW_PRODUCT_NAME`'s value (§3.11), not an independent literal. Existing deployments' real `.env` files are unaffected until the operator edits them (§10) |
| Monitoring | `monitoring/uptime-kuma.coolify.yml:8`, `.github/workflows/health.yml:3` | Comment-only references to `status.dentisflow.com`; functional value comes from a Coolify-set `KUMA_FQDN` env var, not hardcoded — update comments only |
| Domains | `dentisflow.com`, `docs.dentisflow.com`, `status.dentisflow.com`, `.dentisflow.com` (cookie-domain example comment) | **Do not replace with an assumed `dentistflow.*` domain anywhere.** Leave placeholder/example values generic until registration is confirmed (§7) |

---

## 6. Persisted-Data and Compatibility Risks (Consolidated Register)

### 6.1 Docker Compose project naming — now live-confirmed for the dev deployment, not merely predicted

**Docker is up in this environment; the prior revision's "unavailable" finding is superseded.** Re-run directly: `docker ps -a`, `docker compose ps -a`, `docker volume ls`, `docker network ls`. Actual, observed results (not inferred):

```
dentisflow-backend-1    (backend, healthy, up)
dentisflow-db-1         (db, healthy, up)
dentisflow-db_test-1    (db_test, healthy, up)
dentisflow-frontend-1   (frontend, healthy, up)
dentisflow-mailpit      (mailpit — explicit container_name override, not project-prefixed)

Volumes:  dentisflow_pgdata, dentisflow_storage_data        ← confirmed present, real, on disk
Network:  dentisflow_default                                ← confirmed present
```

This **confirms**, not just predicts, every claim the prior (static-analysis-only) revision made from Compose's documented defaulting rule: the resolved project name is exactly `dentisflow`, matching the checkout directory's basename, and the actual volumes holding this dev environment's Postgres data and uploaded media are `dentisflow_pgdata`/`dentisflow_storage_data`. **This dev stack is currently running with real containers up for 2+ days** — whatever is seeded in `dentisflow_pgdata` right now is live, real, on-disk state, not a hypothetical.

**Also observed, and relevant to how carefully any pin or cleanup step must be scoped:** this same Docker daemon hosts several entirely unrelated projects (`stockix-finance-*` containers and volumes, a `dev_default` network, `dev-redis-1`/`dev-postgres-1` containers) that share nothing with Dentisflow/DentistFlow. Any command touching Docker state for this rebrand must filter by this project's actual resources (`dentisflow_*`/`dentisflow-*` naming, or `docker compose` scoped to this directory) and never a broader, unscoped operation (`docker system prune`, a bare `docker volume rm` without the exact name) that could reach those unrelated resources.

**What this confirms, and what it doesn't — "separately for each affected deployment," per this round's instruction:** this is live confirmation for the **local dev deployment only** — the one actually reachable from this preparation environment. It says nothing about any production or Coolify-hosted deployment, which this environment has no network access to and cannot inspect. **Before applying the pin below to `docker-compose.prod.yml` or `docker-compose.coolify.yml`, the same two read-only commands must be run against each of those deployments independently, by someone with access to them:**

```bash
docker compose config --format json | jq -r .name
docker volume ls --filter label=com.docker.compose.project
```

Do not assume the prod/Coolify deployments resolved to the same `dentisflow` project name just because the dev one did — each is a separate Compose invocation against a separate `.env`, and if any of them ever had `COMPOSE_PROJECT_NAME` set differently (even temporarily, by a past operator), its real resource names could differ from this dev confirmation.

**Prepared resource-preservation configuration, now applied with confirmed (dev) evidence, pending the same confirmation for prod/Coolify:**

```yaml
# Added as a top-level key in docker-compose.yml (confirmed safe — matches
# live state exactly). The same line in docker-compose.prod.yml and
# docker-compose.coolify.yml should only be added after each is
# independently confirmed via the commands above.
name: dentisflow
```

**Deliberately pinned to `dentisflow`, not `dentistflow`** — confirmed, not just reasoned: the live volumes and network are already named `dentisflow_*`. Pinning to the new brand name would force Compose to resolve a different project name than the one these real, currently-mounted resources were created under, triggering exactly the orphaning risk this fix exists to prevent, for a value nothing in the product ever displays to a user. Do not rename the volume *keys* (`pgdata` → `dentistflow_pgdata`) either, for the same reason.

### 6.2 Consolidated risk register

| Risk | Why it's risky | Required mitigation |
|---|---|---|
| `X-Dentisflow-Signature` webhook header | Previously assumed to have live external consumers | **Corrected by §1.1/§4.2 — no evidence of a consumer for this project.** Default: direct rename in one change. Dual-send only if the operator confirms a real existing consumer. |
| `dentisflow.modules` entry-point group | Previously assumed to gate third-party packages | **Corrected by §1.1/§4.2 — all 20 "community"-category modules are in-repo, none external.** Default: direct rename in one change. Dual-scan only if a real external package is confirmed. |
| `dental_clinic`/`dental` DB name & user | Every existing dev/prod Postgres instance was initialized with these exact identifiers; a compose-file default change does not rename the live DB/role, it just stops matching it | **Out of scope — do not rename, brand change or not** (§4.3) |
| Compose project-name-derived volume/network names (`dentisflow_pgdata` etc., see §6.1) | Renaming the checkout's directory or setting `COMPOSE_PROJECT_NAME` to match the new brand silently creates new, empty volumes and orphans the old ones (real clinic data, patient media, TLS state) | **Pin the project name explicitly now** (§6.1), independent of any other rename step. Never rename the volume keys themselves. If a volume ever must be renamed: stop stack → create new volume → copy data via a throwaway container → verify → switch compose file (never a plain find-replace) |
| `migration_import.dentisflow_table`/`dentisflow_id` columns | Previously treated as a permanent legacy identifier to avoid touching | **Corrected by §4.4 — this is a low-risk, metadata-only column rename with no constraint/index/FK dependency.** A concrete Alembic migration is prepared (not executed) in §4.4. |
| Verifactu `nombre_sistema` / NAV Online `software_id` defaults | Regulatory-submission identifiers recorded against already-submitted compliance records | Treat as a separate compliance decision, not a text swap (§4.3) |
| Already-deployed `DENTISFLOW_*` env vars (VAPID keys, module-layer mount paths, migration guard rails, version pin) | About *this project's own* existing `.env` files; no external consumer | **Corrected — clean rename, no fallback** (§4.2). We control every environment these are set in. |
| `scripts/dentisflow-reset-demo.sh`/`.cron` | Hardcodes a specific Coolify project ID and deployed-by-path locations. Per §1.1, likely belongs to upstream, not this project. The script already has a good independent safety check (`DEMO_MODE=True` verification before wiping anything) — but the Coolify project ID itself is hardcoded with no required confirmation step. | **Corrected — see §6.3.** Rename in-repo; remove the hardcoded project-ID default so the script refuses to run at all without an explicit, operator-supplied target id; keep the existing `DEMO_MODE` check as additional defense-in-depth, not a replacement for it. |
| `dentisflow_locale` cookie / `dentisflow:locale` localStorage key | Existing visitors' browsers already carry these | **Corrected — one-time migration, not an indefinite fallback** (§4.2): read the old key once, write the new one, delete the old one, then delete the migration code itself after one release. |
| GHCR image namespace (`ghcr.io/dentisflow/...`) | Per §1.1, architecturally tied to the upstream GitHub org, not this project's remote. This is also a currently-live, pullable, real image — a functional default, not a placeholder. | **Corrected — see §6.3.** Must not remain the default even temporarily; replaced with a value that fails loudly if unconfigured, not one that silently pulls upstream's real software. |
| "Powered by Dentisflow" footer branding | Already flagged by the existing roadmap (`BASE_SYSTEM_REPAIR_PLAN.md:489-490`) as an E8-gated, licensing-adjacent decision, not a default to assume | Freeze this specific string pending E8 sign-off on the *new* name too — see §8 |

### 6.3 Functional defaults that currently point at upstream's real infrastructure — must not be carried into DentistFlow's configuration

The prior revision treated "we don't have our own domain/registry yet" as a reason to leave the *old* upstream values in place as interim defaults. That reasoning is rejected by this correction: a default that silently operates under an infrastructure identity this project does not control is not a neutral placeholder, it is this project impersonating upstream's real operation until someone notices. Three concrete, currently-functional instances, found by direct inspection:

| Setting | Current default | Why it's a real problem, not a cosmetic one | Corrected default |
|---|---|---|---|
| `EMAIL_FROM_ADDRESS` (`backend/app/config.py:226`) | `"noreply@dentisflow.com"` | A real, functional default — any outbound email sent without this explicitly overridden carries a "From" address on a domain this project does not own or control. | **Corrected again: an application-level guard, not reliance on the receiving SMTP server to bounce it.** See the dedicated design immediately below — the `.invalid` value alone was rejected because it depends on downstream rejection as the safety mechanism, which this correction explicitly disallows. |
| `EMAIL_FROM_NAME` (`backend/app/config.py:227`) | `"Dentisflow"` | Cosmetic, but paired with the address above and part of the same corrected default. | `DENTISTFLOW_PRODUCT_NAME`'s value (§3.11) — the canonical mechanism, not a second independent literal. |
| Backend/frontend image path (`docker-compose.prod.yml:31,105`) | `ghcr.io/dentisflow/dentisflow-backend:${DENTISFLOW_VERSION:-latest}` / `-frontend` | **Not a placeholder — a real, currently-pullable image.** Running `docker-compose -f docker-compose.prod.yml up` today, unmodified, pulls and runs upstream's actual published software, not this project's own code. This is already true before any rebranding occurs; this plan surfaces it as a pre-existing defect this rename happens to also need to fix. | **Corrected again: do not assume ownership of `ghcr.io/dentistflow` either — require the complete image reference as one operator-supplied value, no registry or namespace guessed:** `image: ${DENTISTFLOW_BACKEND_IMAGE:?Set DENTISTFLOW_BACKEND_IMAGE to your backend image reference (registry/namespace/repo:tag)}` / `${DENTISTFLOW_FRONTEND_IMAGE:?Set DENTISTFLOW_FRONTEND_IMAGE to your frontend image reference}`. The prior revision's `ghcr.io/dentistflow/dentistflow-backend:${DENTISTFLOW_VERSION:?...}` still baked in an assumed registry and namespace this project has not actually claimed — only the *tag* was made required, not the whole reference. This version requires the operator to supply the entire string, whatever registry they actually use (GHCR, Docker Hub, a private registry, or a locally-built image with no registry prefix at all). |
| `NUXT_PUBLIC_DOCS_URL` default (`frontend/nuxt.config.ts:115`, `docker-compose.prod.yml:111`) | `https://docs.dentisflow.com` | Links the in-app help button to upstream's real, live documentation site under their brand. | `""` (empty string) — the code's own existing comment already documents this exact behavior: *"Empty disables the help button."* This requires a one-line value change, zero new code, and is strictly safer than linking users to a site this project doesn't operate. |

**`EMAIL_FROM_ADDRESS` — application-level guard, preserving local Mailpit testing.** The safety mechanism cannot be "send it and let the recipient's mail server reject it" — that depends on a downstream system this project doesn't control behaving a particular way, which is exactly the class of assumption this correction prohibits. Corrected design, distinguishing environments by `Settings.ENVIRONMENT` (already a first-class setting in `backend/app/config.py`, values `development`/`test`/`production`):
- **In `production`:** add a startup-time validation in `Settings` (a Pydantic validator, checked once at app boot, not per-send) that refuses to start if `EMAIL_FROM_ADDRESS` is unset, empty, or still equal to the known placeholder/`.invalid` sentinel value. This fails fast and loudly at deploy time — the operator discovers the misconfiguration immediately, not after the first silent (or silently-bounced) send.
- **In `development`/`test`:** no such check runs. This project's existing `mailpit` compose service (`docker-compose.yml:61-...`) is a local SMTP catcher that accepts and displays mail regardless of the From address's real-world validity — the placeholder value is explicitly fine here, because nothing is actually delivered anywhere outside the Mailpit container; blocking the placeholder in dev would break exactly the local testing workflow this project already relies on.
- Net effect: a real production deployment cannot boot at all with an unconfigured sender address (the loud, app-level failure this correction requires); local Mailpit-based development and the existing test suite are completely unaffected by this check.

None of these changes require new infrastructure or external coordination — they are value changes (plus one startup validator) that make the repository's own defaults stop assuming an identity it does not have, while this project's actual infrastructure (§7) remains unbuilt. Once this project registers a real domain and publishes real images, those real values replace these safe placeholders — a second, separate, explicitly-authorized change, not implied by this one.

---

## 7. External Configuration Requirements (Cannot Be Completed by Repository Changes Alone)

**Read this list against §1.1 before acting on any line below.** Every item here was originally written as if this project already operates the infrastructure in question. Per §1.1's evidence, the demo host, the GHCR namespace, and the `dentisflow.com`-family domains almost certainly belong to upstream's own operation (apparently Dentared Odontology Services S.L., §8.3), not to this project. The items below are therefore phrased as "what would need to exist if this project ever stands up its own version of X," not "what this project needs to update because it already runs X." Confirm which case actually applies with the operator before treating any of these as an in-flight migration.

- **GHCR registry namespace** — publishing `ghcr.io/dentistflow/dentistflow-backend`/`-frontend` requires GitHub Container Registry setup, not just editing `docker-compose.prod.yml`.
- **GitHub org/repo naming** — out of scope for this plan to decide; if/when it happens, `release.yml`/`health.yml` already derive image paths dynamically and need no further edit, but `docker-compose.prod.yml`'s hardcoded path does.
- **Domain registration and DNS** — no `dentistflow.*` domain is assumed registered anywhere in this plan. Any eventual email-sender domain change (currently `noreply@dentisflow.com`) also needs SPF/DKIM reconfiguration, which is an email-infrastructure change outside this repository.
- **Demo host re-deployment, and a required safety correction to the script itself — corrected again to be disabled by default, not merely "requires an argument."** `scripts/dentisflow-reset-demo.sh`/`.cron` require a manual `scp` + cron re-registration on whatever server actually runs them (§6.2 — likely not one this project controls). The script already does one good thing: it independently verifies the target backend reports `DEMO_MODE=True` before wiping anything (lines 35-48) — real defense-in-depth, unweakened by this plan. Its remaining gap is the hardcoded `COOLIFY_PROJECT="wz49q8rmlqkhh9qun1kwgge8"` (line 16) default. Corrected design — three independent layers, not one, so the script is **disabled unless all three agree**, not merely "runnable if someone passes an argument":
  1. **No default target at all.** `COOLIFY_PROJECT` has no fallback value; the script `exit 1`s immediately if it is unset, before attempting any container discovery.
  2. **A second, separately-supplied confirmation value that must match.** The caller must also supply `CONFIRM_DEMO_RESET_TARGET`, and the script refuses to proceed unless `CONFIRM_DEMO_RESET_TARGET` exactly equals `COOLIFY_PROJECT`. This is deliberate double-entry, not redundant with layer 1: a single mistyped or copy-pasted-from-the-wrong-place project ID passes layer 1 (something was supplied) but is caught by layer 2 only if the operator is explicitly asked to type or confirm the same value twice, the way a destructive action in a UI asks for a typed confirmation rather than a single click.
  3. **The existing `DEMO_MODE=True` check**, unchanged, as the third and final layer, verifying the *actual target*, not just the operator's two matching inputs, genuinely is the disposable public demo before anything is dropped.
  Net effect: the script runs only when an explicit target is supplied, confirmed twice by the caller, and independently verified against the real target's own `DEMO_MODE` flag — "disabled unless explicitly configured, verified, and confirmed to belong to our project," satisfied by three independent conditions rather than one.
- **Third-party OAuth app branding** — Google/Microsoft Calendar integration consent screens (`backend/app/modules/calendar_sync/adapters/{google,outlook}.py`) carry their own branding configured in Google/Microsoft's respective developer consoles — not stored in this repository at all.
- **GitHub security-advisory URL** — `SECURITY.md` (currently deleted from the working tree, see §8) names a `github.com/jadh1/dentalsystem/security/advisories/new` reporting channel; whatever replaces it must point at wherever the org/repo actually ends up living.
- **Coolify project/service configuration** — `docker-compose.coolify.yml` and `monitoring/uptime-kuma.coolify.yml` rely on Coolify-side environment/FQDN configuration (`KUMA_FQDN`, `COOKIE_DOMAIN`) that lives in the Coolify UI, not in this repo.

---

## 8. Copyright, Licensing, and Attribution Requirements

**This section does not resolve, advance, or imply resolution of E8. It states the constraints this rename must operate within, and adds licensing evidence recovered from git history per the correction's explicit instruction — for investigation purposes only. Nothing below is restored, merged, or treated as currently authoritative, and no `LICENSE` file is created by this plan.**

### 8.1 Current on-disk state (unchanged from the original draft)
No `LICENSE` file exists in the current working tree or in `main`'s commit history (confirmed independently below, §8.2). The only place BSL 1.1 terms were ever paraphrased on `main` is `README.md`'s "## License" section, which — as committed in `main`'s single "Initial commit" (`8d492b00`) — reads:

> Business Source License 1.1 (BSL 1.1)
>
> **Additional Use Grant:** You may use Dentisflow in production, as long as you do not offer it as a commercial SaaS for dental clinic management.
>
> **Change Date:** 4 years from release
>
> **Change License:** Apache 2.0
>
> See `[LICENSE](LICENSE)` for full terms.

This paraphrase points at a `LICENSE` file that was never part of `main` at all — not merely uncommitted, genuinely never present in this branch's history. As of this investigation, `README.md` (and its locale variants) and the governance files (`CODE_OF_CONDUCT.md`, `COLLABORATORS.md`, `CONTRIBUTING.md`, `MAINTAINERS.md`, `SECURITY.md`) are additionally **deleted from the working tree, uncommitted** — confirmed by the repository owner during this session to be a deliberate, unrelated cleanup, not caused by or part of this plan.

### 8.2 Recovered git history — a real LICENSE file existed, with real, changing licensors, on a lineage disconnected from `main`

Per the correction's explicit instruction to recover licensing evidence from available git history, the following was found and is reported as evidence only:

- `git log --all --diff-filter=A --name-only | grep -i "^LICENSE"` surfaces a `LICENSE` file that **does not exist on `main`** (`git log main -- LICENSE` is empty; `git show HEAD:LICENSE` fails). It is reachable only through the repository's old annotated release tags (`v2.0.0` through `v2.11.0`).
- **This tagged lineage and `main` share no common ancestor at all** (`git merge-base HEAD v2.0.0`, `v2.5.0`, and `v2.11.0` each return nothing). `main`'s entire history is 20 commits deep, rooted in one squash-import commit (`8d492b00`, see §1.1, Finding 2) — the 1,732-commit lineage that produced the LICENSE file and the v2.x releases is not part of it. These old tags are inert leftovers in this checkout's object database, not reachable from any branch.
- On that disconnected lineage, the `LICENSE` file's content changed over time, each change its own dedicated commit:
  - `db0588a0` — `chore(license): set Ramón Martínez Salmerón as Licensor` (an individual, matching the project's listed lead maintainer).
  - `396cc02d` — `chore(license): set Wikiparty Labs S.L. as Licensor` (merged via PR #419, per the merge commit message).
  - `2be477ab` (tagged `v2.11.0`, the newest of these commits, dated 2026-10-13) — `docs(license): set licensor to Dentared Odontology Services S.L.` (merged via PR #417/#419, per `CHANGELOG.md:783`'s own corroborating entry — see §8.3).
  - The full text at `2be477ab` names a specific, concrete licensor and includes a copyright line and a Spain-specific compliance notice:

    > Business Source License 1.1
    >
    > Licensor: Dentared Odontology Services S.L.
    > Licensed Work: Dentisflow
    > The Licensed Work is (c) 2026 Dentared Odontology Services S.L. and contributors
    >
    > Additional Use Grant: You may make production use of the Licensed Work, provided that you do not use it to provide a commercial Software-as-a-Service (SaaS) offering for dental clinic management where the primary value is substantially derived from the Licensed Work.
    >
    > Change Date: Four years from the date the Licensed Work is published.
    > Change License: Apache License, Version 2.0
    >
    > [... standard BSL 1.1 terms, plus a dedicated "Spanish Tax Compliance Notice (Veri\*Factu / RRSIF)" section naming the deploying operator, not the Licensor or contributors, as the AEAT "productor del SIF" for any deployment they operate ...]

- There is no commit on this recovered lineage, nor anywhere else searched, that *deletes* `LICENSE` — its absence from `main` is explained by the disconnected-graph finding above (the squash import simply did not carry this file forward), not by an identifiable deletion event.

### 8.3 This is corroborated by files that *are* currently on `main` — this is not purely dangling-tag archaeology

Three files presently committed on `main` independently corroborate the recovered lineage, which is why this evidence is reported as directly relevant rather than historical trivia:

- `CHANGELOG.md:783` (current, on `main`): *"**License**: Licensor set to Dentared Odontology Services S.L. (#417, #419)."* — the exact same PR numbers found on the disconnected lineage.
- `backend/app/modules/verifactu/README.md:39` (current): *"Managed SaaS at `dentisflow.com` | The SaaS operator (e.g. Dentared Odontology Services S.L.)"* — naming Dentared as the operator of the real upstream SaaS referenced throughout §1.1.
- `backend/app/modules/verifactu/services/sistema_informatico.py:7` (current): *"SaaS hosted by Dentared S.L. → Dentared is the producer."*

**Open question this plan does not attempt to answer:** "Dentared Odontology Services S.L." (the BSL licensor named in the recovered `LICENSE` text and the operator named in current Verifactu docs) and "Dentaltix" (the entity `README.md`'s "Backed by [Dentaltix](https://www.dentaltix.com)" credits, and the domain in lead maintainer Ramon Martinez's `@dentaltix.com` email address visible in commit `9ec1aefb`'s author field) may be the same organization under different names, a parent/subsidiary pair, or two distinct entities. The repository does not say, and this plan does not guess. Whoever resolves E8 needs this distinction settled, because it determines who the real "licensor" to contact actually is.

### 8.4 E8 — exact unresolved status, now more precisely scoped by the above
Per `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md:498`, E8 closure requires either "(a) the licensor produces the actual original license document and confirms current terms permit the intended model, or (b) the licensor confirms in writing a separate commercial license/exception covers it. No code-level action closes this item." §8.2/§8.3's findings make this *more* unresolved, not less: the licensor identity itself changed at least three times on the recovered lineage (an individual, then two differently-named S.L. companies), and it is not established which (if any) of those identities is the one whose confirmation would actually bind. `EXISTING_SYSTEM_READINESS_REPORT.md` separately flags that **whether the license grants rebranding rights at all is an unestablished fact distinct from the SaaS-restriction question** — no version of the Additional Use Grant text found (README paraphrase or recovered LICENSE text) speaks to renaming/white-labeling the product, only to SaaS-offering it. **A full product rename, by a fork that is not the entity named as SaaS operator, is exactly the kind of act this gap concerns.** This plan treats E8 as a blocking prerequisite specifically for:
- Changing the "Powered by Dentisflow" footer credit to "Powered by DentistFlow" (already flagged pre-existing as an E8-gated decision per `BASE_SYSTEM_REPAIR_PLAN.md:489-490` — now the same gate applies to the new name).
- Any claim, in marketing copy or documentation, that DentistFlow is available for white-label/commercial-SaaS resale.
- **Distinguishing, explicitly, between internal technical preparation and public distribution.** Everything in §§2–6/§9 of this plan (renaming identifiers, code, internal docs, preparing but not executing the Alembic migration) is internal technical work on a private checkout and carries no licensing exposure by itself. The exposure begins at the point of **public distribution under the DentistFlow name, commercial SaaS operation, or white-label commercialization** — none of which this plan proposes or authorizes, and none of which should proceed without E8's resolution regardless of how complete the technical rename is.

Everything else in this plan (internal identifiers, UI chrome, technical config) proceeds independently of E8, since those are brand-presentation choices on a private checkout, not acts of distribution.

To be explicit, per the correction's own wording: **the absence of an explicit prohibition on rebranding in the available README paraphrase is not read here as permission.** The correct reading is the one in `EXISTING_SYSTEM_READINESS_REPORT.md`: the paraphrase (and now, the recovered full text) is silent on rebranding rights, and silence is not a grant.

**This plan does not assert that private rebranding is legally risk-free, and that is a deliberate correction, not an oversight.** The most this plan can say is: (a) the BSL 1.1 terms found in every version of the license text, recovered or paraphrased, affirmatively permit copying and modifying the Licensed Work; (b) nothing found affirmatively prohibits internal technical preparation on a private checkout; and (c) nothing found affirmatively permits public distribution, commercial SaaS operation, or white-label commercialization under a new name — those remain open questions, not merely "probably fine" ones. §8.2/§8.3's finding of a licensor identity that changed three times, on a lineage this checkout cannot even trace an ancestry to, is a reason for *more* caution before any public act, not a basis for concluding the risk is manageable or low. §10.1 restates this as a tracked, independent gate so it cannot be mistaken for resolved once the technical work ships.

### 8.5 Attribution and copyright to preserve if/when governance files are recreated
These must be carried forward verbatim regardless of the rename, sourced from git history (`git show HEAD:<path>`):

- **`MAINTAINERS.md`**: named maintainers Ramon Martinez (`@martinezsalmeron`, project lead) and Zoltán Dul (`@ZoliQua`).
- **`CONTRIBUTING.md`**: a contributor-credit list naming `@martinezsalmeron`, `@lamanji`, `@ZoliQua`, `@tresundios`, `@hirad121`, `@javier-delacruz`, `@ermix3` by their specific contributions.
- **`CODE_OF_CONDUCT.md`**: explicit third-party attribution — "This Code of Conduct is adapted from the Contributor Covenant, version 2.1, available at https://www.contributor-covenant.org/version/2/1/code_of_conduct.html" — a required-notice line that must not be dropped if this file is recreated.
- No explicit `Copyright (c) <year> <holder>` line exists anywhere in the repository — attribution today is informal (GitHub handles + role descriptions). This plan does not introduce one and does not assert ownership on anyone's behalf.

### 8.6 Historical documentation — not to be rewritten
Changelog entries, ADRs (21 files under `docs/adr/`), and dated planning snapshots (`docs/superpowers/plans|specs/*`) describe decisions and events as of their own time and must retain the name "Dentisflow" where it is factually what existed then (e.g. `CHANGELOG.md:997`'s description of a past GHCR-namespace fix, or `docs/adr/0012-multi-tenancy-brief.md`'s "Dentisflow es una plataforma open source..." framing a 2026-era decision). Rebranding does not retroactively rewrite history; it adds forward-looking documentation under the new name and, where useful, a new ADR recording the rename decision itself (§9, Batch 7).

### 8.7 Third-party and regulatory license references
`docs/adr/0035-united-states-dental-claims-and-hipaa-position.md:138,354` and `backend/app/modules/verifactu/README.md:34` both depend on the *specific* BSL 1.1 Change Date/Apache-conversion mechanics for unrelated legal reasoning (X12 licensing collision avoidance; Spanish SIF "producer" liability under LGT 201 bis). **Do not alter BSL terms, the Change Date, or the Change License as a side effect of this rename** — those downstream legal arguments depend on the terms staying exactly as they are, independent of what the product is called.

---

## 9. Implementation Batches and Dependencies

Batches are mapped onto the project's existing **revised** roadmap phase numbering (`BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md`'s 12-phase restructure — see §14 for the original-vs-revised distinction) rather than introducing a new phase sequence.

| Batch | Phase (existing) | Work | Depends on |
|---|---|---|---|
| 0 | Revised Phase 5 (early) / Revised Phase 9 (final) | **E8 licensor confirmation** — including the rebranding/white-label question (§8.4), and resolving which recovered licensor identity (§8.2/§8.3) actually binds. Not code work; a prerequisite for Batch 7's footer-text change only. | — |
| 1 | Revised Phase 7 (pairs with B18 — orig. Phase 6) | Implement the single authoritative branding/identity mechanism B18 already calls for (§3.11); set its default identity to DentistFlow | — |
| 2 | Revised Phase 7 (pairs with B46 — orig. Phase 6) | Swap the i18n keys across all locales (§3.9), UI chrome literals (§3.1-3.2), SVG asset text (§3.12), accessibility labels (§3.10) via the Batch 1 mechanism; piggybacks on B46's audit-and-close-gaps pass without rewriting any already-correct copy | Batch 1 |
| 3 | — | Pin the Docker Compose project name (§6.1) so volume/network names stop depending on the checkout's directory name. Independent correctness fix, not conditional on the rename — do first, regardless of whether the rest of this plan proceeds. | — |
| 4 | — | Direct backend renames: package name, API title, CLI help text, docstrings, test fixtures, logger name (§4.1), `dentisflow.modules` entry-point group (§4.2, corrected default), `X-Dentisflow-Signature` webhook header (§4.2, corrected default) | — |
| 5 | — | `migration_import` column rename: create `mig_0005` and update all ~24 enumerated consumers per §4.4's design; run §4.4's full verification sequence (backup-restore check first, fresh install, upgrade/downgrade/re-upgrade, full-table comparison, full test pass) and record actual results before considering this batch done | Batch 4 (code-level renames land first, so `mig_0005`'s own docstring/comment text is written against the already-renamed product name, not re-touched twice) |
| 6 | — | Infra: new GHCR namespace + image publishing, compose file updates, `DENTISTFLOW_VERSION`/env-var fallbacks (own-config risk, §4.2, kept), demo-host script redeploy runbook *only if the operator confirms this project controls that host* (§6.2), `SECURITY.md` advisory URL | Batch 0 (for any domain/branding claim), external GHCR setup (§7) |
| 7 | — | Documentation: current-state docs updated to DentistFlow; historical docs/ADRs left untouched (§8.6); new ADR recording the rename decision; footer-text change gated on Batch 0 | Batch 0 (footer text only) |
| 8 | Revised Phase 9 (pairs with E8 final re-confirmation) | Full residual-branding scan (§12) + full regression (§11) + E8 final re-confirmation against the as-rebranded system | All prior batches |

**Explicit non-goals, carried through every batch:** do not rename `dental_clinic`/`dental` DB name/user; do not rename the Docker volume *keys* (only pin the project name, §6.1); do not change Verifactu/NAV Online regulatory-identifier defaults as part of this sweep; do not hardcode a `dentistflow.*` production domain anywhere; do not activate, expand, or redesign any module currently excluded or postponed under the existing roadmap's Revised Phase 10 (`B8` online booking, `B9`/`B10`/`B11` catalog nomenclature/packages/CSV, `B21` additional email providers, etc.) as part of this work; do not introduce a PWA manifest/service worker, a patient portal, or any new integration that does not already exist, even though §3.5/§3.6 note those surfaces don't currently exist — this plan documents that absence, it does not propose filling it; **do not, at any point in verifying Batch 2's or Batch 4's changes to `verifactu`/`nav_online` files, submit or trigger a live submission against the real Spanish AEAT or Hungarian NAV systems** — those modules' own existing sandboxed/unit test coverage is what verifies the rename didn't break anything, never a real regulatory channel, which this plan's scope never requires touching; preserve every existing migration file (`mig_0001`–`mig_0004` and every other module's existing migrations) exactly as committed — only `mig_0005` is new, nothing already shipped is edited.

---

## 10. Migration and Rollback Strategy

### 10.1 Technical acceptance is not commercial release acceptance — tracked as separate gates

Stated explicitly because it is easy to let one imply the other once the work is done: **a green regression suite (§11) proves the technical rename works. It proves nothing about E8 (§8), about whether this project's own infrastructure exists yet (§7), or about whether any public distribution, commercial SaaS operation, or white-label use is authorized (§8.4).** These are three independent gates:

| Gate | What satisfies it | What does NOT satisfy it |
|---|---|---|
| Technical rename complete | §11's verification matrix passes; §13's acceptance criteria are met | — |
| External infrastructure ready | This project's own domain, registry namespace, and email-sending domain are actually registered/provisioned and verified (§7) | The technical rename shipping; a passing CI run; this plan's existence |
| Commercial/public-distribution authorized | The actual licensor confirms, in writing, that the intended use is permitted (E8, §8.4) | Any of the above two gates; the passage of time; the absence of an objection |

No batch in §9, and no checkbox in §13, closes more than the first gate. This plan does not produce, and should not be read as implying, evidence toward the second or third.

### 10.2 Migration strategy

- **Existing dev environments:** `DENTISFLOW_*` env vars, `bin/dentisflow`, and the webhook header/entry-point group are renamed directly in one coordinated change (§4.2, corrected) — no fallback code, because every environment these are set in is one this project controls (§1.1). The one-time manual step this creates (update local `.env` variable names) is called out in the PR description and `CHANGELOG.md`.
- **Fresh installations:** use DentistFlow identifiers from day one.
- **Existing databases:** zero migration required for the DB name/user (§4.3 explicitly excludes it). The `migration_import` column rename (§4.4, `mig_0005`) *is* a real, fully-designed-but-unexecuted migration — see below.
- **Browser-stored preferences:** the `dentisflow_locale` cookie and `dentisflow:locale` localStorage key get a **one-time** client-side migration (§4.2) — read once, write the new key, delete the old key, then delete the migration code itself after one release (by which point any returning browser has already migrated). This is not an indefinite fallback.
- **Database migrations:** `mig_0005` (§4.4) is prepared, reviewed against the actual revision graph and the actual full consumer list, and has a mirror-image `downgrade()` — but **it is not executed as part of producing this plan**, and no step in §4.4's verification sequence has actually been run (§4.4 restates this explicitly; it is not softened here).
- **Docker volumes / persistent storage:** no volume *key* is renamed. The one required action is pinning the Compose project name to its current resolved value (§6.1, Batch 3), confirmed by the operator running the two read-only commands in §6.1 first. This is a protective action, not a migration — it touches no data.
- **Backup and restoration — reusing existing tooling (B13), not building new capability.** `app/cli/db.py`'s `db backup` command and `docs/workflows/backup-restore.md`'s documented restore procedure are real and already exist (`BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md:234`, Revised Phase 8/B13). Per §4.4 step 1, the restore procedure is verified **before** the migration touches any data, not merely taken as a backup "just in case" afterward.
- **`scripts/dentisflow-reset-demo.sh`/`.cron`:** renamed in-repo; the hardcoded Coolify project ID is removed in favor of a required, explicitly-supplied target (§6.3/§7) — the script refuses to run at all without it, on top of its existing `DEMO_MODE` check.
- **Infrastructure defaults (§6.3):** `EMAIL_FROM_ADDRESS`, the GHCR image path, and the docs-URL default are changed to fail-safely (an `.invalid` address, a required-and-unset image tag, an empty docs link) rather than continuing to silently use upstream's real infrastructure while this project's own remains unbuilt.
- **Integration credentials / OAuth connections:** untouched by this plan; any OAuth consent-screen branding update happens in Google's/Microsoft's developer consoles, outside this repository (§7).
- **Existing clinic configurations:** entirely unaffected — `Clinic.logo` and all per-clinic settings are tenant data and are never read or written by this plan's changes.
- **Cache invalidation:** none required — confirmed zero product-name references in any cache/Redis key.

### 10.3 Rollback — corrected: a git revert alone does not restore the prior operational state

The prior revision treated "revert the commit" as sufficient for every batch. That is only true for batches that touch code and nothing else. Corrected, per surface:

- **Code-only batches** (direct renames of docstrings, log messages, UI copy, the webhook header, the entry-point group, `bin/dentisflow`, env var names): a plain commit/release revert is genuinely sufficient — there is no persisted state, schema, or container artifact involved.
- **The `migration_import` schema change (§4.4) requires reverting code *and* database schema together, in the correct order:** rolling back the application code without first running `alembic downgrade mig_0004` leaves new code pointed at old column names (or the reverse, if done out of order) — exactly the version-skew failure mode §4.4 already flags for the forward migration. Rollback sequence: stop the backend → `alembic downgrade mig_0004` → start the backend running the reverted (pre-rename) code. A bare `git revert` of the application code with no corresponding `alembic downgrade` is **not a complete rollback** and will break on the first query touching `migration_import_entity_mappings`.
- **Browser-stored preferences have a known, accepted, non-recoverable-by-design edge case:** because the migration in §4.2/§10.2 deletes the old storage key after a one-time read, a user who already migrated and then experiences a code rollback cannot have their old key restored from nothing — the old value is gone by design, not by bug. This is an accepted limitation, not a defect to fix with permanent dual-write (which point 3's correction explicitly rules out): worst case, that one returning user re-selects their UI language once. Document this explicitly in the rollback runbook so it isn't mistaken for a bug during an actual rollback.
- **Container image versions must roll back together, backend and frontend, not independently.** If `DENTISTFLOW_VERSION` (or, before any publishing step exists, whatever image tag is actually in use) is bumped as part of a batch, a rollback must restore *both* the backend and frontend image tags to their matching prior pair, not just revert one service's code — a backend/frontend version mismatch across a schema-affecting release is its own failure mode, independent of the rename.
- **The GHCR namespace has no rollback concern yet**, because §6.3 corrects the default so nothing is published there as part of this plan — rollback only becomes a real question once this project actually begins publishing its own images (§7), at which point: keep publishing to the old (new, by then) namespace in parallel until a rollback target is confirmed pullable, before removing the prior one.
- **No permanent dual-naming exists to set a removal criterion for**, since the corrected default (§4.2) is a clean rename everywhere this project controls the environment. The one still-temporary artifact is the browser-preference one-time-migration code itself, removed after one release (§4.2) — not because it's a compatibility shim with a deprecation clock, but because by then it is simply dead code with nothing left to migrate.

**No existing data may be lost as a consequence of this rebranding** — every item in this section either requires zero data migration, or (the one real migration, §4.4) is a reviewed, reversible, metadata-only schema change whose rollback is itself verified before the forward migration is considered complete.

---

## 11. Verification Matrix

| Area | What to verify | How |
|---|---|---|
| Backend startup | App boots; `/docs` OpenAPI UI shows "DentistFlow API" | `docker-compose exec backend python -m app.cli` / manual request to `/api/v1` |
| Frontend startup & production build | Nuxt dev server and `nuxt build` succeed; browser title/meta correct | `npm run dev`, `npm run build` |
| Fresh installation | Clean checkout → `docker-compose up` → `./scripts/seed-demo.sh` → login | Manual run-through |
| Existing installation upgrade | Start from pre-rename state, apply the rename commits, confirm no session/DB disruption, confirm old-named env vars still work via fallback | Staged upgrade rehearsal in a dev environment |
| Database migration compatibility | `alembic upgrade heads` succeeds including the new `migration_import` rename migration (§4.4); `alembic downgrade -1` on it restores original column names with no data change | `docker-compose exec backend alembic upgrade heads` then a scoped downgrade/upgrade round-trip on the `migration_import` branch |
| Authentication & RBAC | Login, refresh, permission checks unaffected | `python -m pytest backend/tests/test_auth.py` and related |
| Organization & clinic isolation | `clinic_id` scoping unaffected; per-clinic logo/branding override still works | Multi-clinic manual check + existing multi-tenancy tests |
| Existing integrations | Calendar sync (Google/Outlook) still connects; Verifactu/NAV regulatory identifiers unchanged (§4.3) and verified via **existing sandboxed/unit tests only — never a live submission to the real AEAT/NAV systems** (§9 non-goals); webhook header renamed directly (§4.2) with no partner-facing dual-send expected — confirm via the integrations module's own test suite rather than a live partner, since none is evidenced (§1.1) | Integration smoke tests; `backend/tests/` coverage for `integrations`/`calendar_sync`/`verifactu`/`nav_online`, all against sandboxed/mocked endpoints |
| Email and PDF generation | Default branding renders "DentistFlow" via the single branding mechanism (§3.11), sourced from one env var consumed by both runtimes; clinic-specific `clinic_name` override still takes precedence; PDF footers updated | Send test emails per locale; generate sample invoice/budget PDFs; confirm backend and frontend show the identical name with the env var changed once |
| Localization, all locales | Only the enumerated product-name occurrences changed (§3.9/§2.2); every other string byte-identical to before, in **every** locale file touched, not only en/fr/ar | Diff every locale JSON file pre/post against the file lists in §2.2/§3.9 |
| Docker deployment | `docker-compose up` with new env var names; same stack also boots correctly with only the old `DENTISFLOW_*` names present (kept fallback, §4.2); Compose project name is pinned (§6.1) and volumes resolve to the same names as before the pin | Two separate compose runs; `docker volume ls` before/after the project-name pin to confirm no new volume was created |
| Backup and restoration | Reusing existing, documented tooling (§10) — not building new capability. Take a `db backup` immediately before the §4.4 migration; restore it per `docs/workflows/backup-restore.md` on a scratch host; confirm the restored DB has the pre-migration column names (proving the backup predates the rename) | `docker-compose exec backend python -m app.cli db backup`, then the documented restore procedure |
| Existing data preservation | **Full-table comparison, not sampled rows** (§4.4 steps 3-5): every row in `migration_import_entity_mappings` compared before/after upgrade, after downgrade, and after re-upgrade. Row counts on other key tables (patients, clinics) unchanged before/after. | Full-table diff on `migration_import_entity_mappings` per §4.4; `SELECT count(*)` checks on patients/clinics |
| Full backend & frontend regression | CI green | Full `pytest` suite + `npm run typecheck:layers`/`lint`/`test` |
| Repository-wide residual branding scan | Zero unexplained "dentisflow" (any case/spelling variant, any filename, any config key) hits outside the §12 allowlist | `scripts/check_no_legacy_branding.py` (proposed, §12) |

---

## 12. Recurrence-Prevention Mechanism

Add a CI script, `scripts/check_no_legacy_branding.py`, following the same pattern as the existing `scripts/check_docs_layout.py` check already wired into `.github/workflows/ci.yml`. It must detect every legacy spelling variant — `Dentisflow`, `dentisflow`, `DENTISFLOW`, `dental-pin`, `dental_pin`, `DENTAL_PIN` — not just the base string, in three distinct passes:
1. **File content** — case-insensitive grep across tracked source, config, and documentation files.
2. **Filenames** — any tracked file whose own name contains a variant (e.g. a future accidental `dentisflow-*` script reintroduced by a careless copy-paste), caught by scanning `git ls-files` itself, not just file contents.
3. **Configuration keys** — environment variable names, Compose keys, and JSON/YAML config keys specifically, since a variant embedded in a *key* (as opposed to prose) is exactly the class of bug this plan spent §4.2/§6 finding (entry-point group string, env var names, header name) and is easy for a content-only grep to miss if it only checks for the substring in isolation rather than flagging it regardless of surrounding syntax.
4. **Static asset metadata** — SVG `aria-label`/`<title>`/comment text specifically (§3.12 found three of four logo files carrying this), and any future embedded metadata in other static asset formats. A pure source-code-extension filter (`*.py`, `*.ts`, `*.vue`) would silently skip these entirely, which is exactly how they were missed in the original inventory pass — the script's file-content pass (1, above) must include `*.svg` and other text-based asset formats, not just application source extensions. This is also what §3.11's automated branding-consistency test checks at the *value* level (does the asset's text match the canonical name) — this script checks at the *recurrence* level (does a legacy variant ever reappear there), and the two are complementary, not redundant.

The allowlist itself is a checked-in file (e.g. `scripts/legacy_branding_allowlist.yml`), mapping specific paths (or, inside an active/live file, specific line patterns) to a short, required, human-readable reason — never a bare glob standing in for "trust this whole area." Two different kinds of exception exist, and they are not treated the same way:

**A. Closed historical-archive directories — the directory itself is the unit of exemption, because by construction nothing in it is ever retroactively edited:**
- Git history itself (not scanned — only the working tree is checked).
- `docs/adr/*` (historical decision records — append-only by this project's own convention; an ADR is never edited after acceptance).
- `docs/superpowers/plans|specs/*` (dated point-in-time snapshots, named by date; editing one after the fact would falsify when it was written).
- `CHANGELOG.md` and per-module `CHANGELOG.md` (describe past events; see §8.6) — entries above the "Unreleased" heading only; a change to the "Unreleased" section's own wording still gets scanned normally.

These four are exempted at the directory/file level deliberately — they are not "active source directories" in the sense this correction is concerned with (no one edits old ADRs or past changelog entries to add new functionality), and exempting them wholesale does not create the "new unrelated reference slips in unnoticed" risk that a blanket exemption on live code or config would.

**B. Everything else — no directory-level passes. Every exception is a specific path (and, where the file is still actively edited, a specific line pattern) with its own documented reason:**
- Third-party license/dependency files under `.venv/`/`node_modules/` are not exempted by directory name — they are excluded because they are not tracked by this repository's own VCS content scan target in the first place (vendored/installed, regenerated by tooling, never hand-edited here); the script's file-list source should already skip untracked/ignored paths for this reason, not via a `dentisflow`-specific rule.
- The literal old-key string constants (`dentisflow_locale`, `dentisflow:locale`) inside the one-time browser-preference migration code (§4.2/§10.2) only — one specific, comment-marked block, reason "one-time migration source key, remove after one release," with the removal release noted inline. This is the only place in application code that legitimately still needs to name the old value at all, since every other surface (env vars, CLI, webhook header, entry-point group) is a clean rename with no fallback code to allowlist.
- `backend/app/modules/verifactu/{services/sistema_informatico.py,xml_builder.py,README.md}` and `backend/app/modules/nav_online/models.py`: the specific `nombre_sistema`/`software_id` regulatory-default lines only (§4.3), reason "regulatory-submission identifier, requires its own compliance decision, not a branding change."
- The three module-manifest `"author"` lines naming `Valeriooooh`, `lamanji`, `tresundios` (§4.1): reason "individual contributor credit, not a product-name reference."
- Any quotation of the recovered historical licensor names (`Ramón Martínez Salmerón`, `Wikiparty Labs S.L.`, `Dentared Odontology Services S.L.`, §8.2) inside this plan document itself or any future document discussing E8: reason "evidentiary quotation, not current branding."
- Copyright/attribution files, if/when recreated (§8.5): the specific attribution lines only, reason "required third-party/contributor attribution."

Any hit that is not in this per-path allowlist fails CI with a message pointing back at this plan's relevant section, so a future contributor understands *why* the specific item they're looking at (a regulatory default, an individual's credit, a migration fallback) wasn't supposed to be an easy find-and-replace target — and, just as importantly, so that anything genuinely new and unexplained is never silently permitted just because it happened to land in a directory that was exempted for an unrelated reason.

The **root cause of this entire exercise** — no single authoritative identity source — is addressed structurally, not just procedurally, by Batch 1 (§9): once the centralized branding config exists and backend/frontend literals are wired to it, a *future* rebrand (or multi-brand white-labeling) requires changing one value plus honoring the same allowlist, not another repository-wide sweep.

---

## 13. Exact Acceptance Criteria

- [ ] `scripts/check_no_legacy_branding.py` passes in CI with zero unauthorized legacy-spelling-variant hits, across content, filenames, and configuration keys (§12), with every exception traced to a specific, documented, per-path allowlist entry — no directory-level exemption outside the four closed historical archives named in §12.
- [ ] The dev-deployment Compose project name (`name: dentisflow`, §6.1) is live-confirmed — done, as of this round: `dentisflow_pgdata`/`dentisflow_storage_data`/`dentisflow_default` observed directly via `docker volume ls`/`docker network ls`. Before the same `name: dentisflow` line is added to `docker-compose.prod.yml`/`docker-compose.coolify.yml`, the identical two read-only commands have been run **separately** against each of those deployments by someone with access to them, and each resolved name matches before its pin is applied. After every pin, the same commands show identical resource names — no new, empty volume or network created anywhere.
- [ ] `DENTISFLOW_*` environment variables, `bin/dentisflow`, the webhook header, and the entry-point group have been renamed in a single clean change with no fallback code, per §4.2's correction — unless a specific, operator-confirmed external consumer was found for the entry-point group or webhook header, in which case only that specific documented exception applies (next bullet).
- [ ] `EMAIL_FROM_ADDRESS`, the GHCR backend/frontend image path, and `NUXT_PUBLIC_DOCS_URL`'s default no longer point at upstream's real domain/registry/docs site (§6.3) — confirmed by diff against `backend/app/config.py:226-227` and `docker-compose.prod.yml:31,105,111`.
- [ ] `scripts/dentisflow-reset-demo.sh`'s hardcoded `COOLIFY_PROJECT` default has been removed; the script now refuses to run (`exit 1`) without an explicitly supplied target, on top of its existing (unweakened) `DEMO_MODE` verification (§6.3/§7).
- [ ] The single cross-runtime integration test specified in §3.11 (`scripts/test_branding_consistency.py` — **not** two independent backend/frontend tests) exists and passes against a shared, non-default override value, checking all seven surfaces it specifies: the FastAPI `/api/v1` response, the rendered frontend `/login` page, all three dynamically-rendered SVG routes' `aria-label` output, the email template's rendered default-fallback text, and the PDF footer builder's output — with all seven observed values asserted equal to each other and to the single injected test value, not each independently matching its own configuration source.
- [ ] The dynamic SVG routes (§3.11) XML-escape the interpolated product name before writing it into any attribute or comment, and `frontend/tests/branding-svg-escaping.test.ts` passes against deliberately hostile test values (an embedded `"`, an embedded `-->`) with the rendered SVG remaining well-formed and the hostile content inert — not merely assumed safe because the default value happens to be plain text.
- [ ] The one-time browser-preference migration code (§4.2/§10.2) has been removed as dead code after one release, and its old-key string literals no longer appear anywhere outside that removed code's own git history.
- [ ] §10.1's three-gate separation (technical / infrastructure / commercial-licensing) is reflected in whatever release notes or sign-off record accompanies this work — a green regression is documented as satisfying only the first gate, explicitly, not all three.
- [ ] No database name, database user, or Docker volume *key* has been changed.
- [ ] The `migration_import.dentisflow_table`/`dentisflow_id` → `dentistflow_table`/`dentistflow_id` Alembic migration (`mig_0005`, revising actual head `mig_0004`, §4.4) has been reviewed and, if executed, every step in §4.4's required verification sequence (backup restoration first, then fresh-install, upgrade with full-table comparison, downgrade with full-table comparison, re-upgrade with full-table comparison, full consumer-list test pass) has actually been run with its output recorded — not merely designed. No claim of "tested" or "verified" is made for any step that has not actually executed.
- [ ] Every one of the ~24 enumerated consumer files in §4.4 (models, service, binaries/ingest, mappers/base, ~20 individual mappers, 3 test files) was updated in the same change as the migration — confirmed by a post-change grep for the old column names returning zero hits outside `mig_0001`–`mig_0004`'s own historical text.
- [ ] The `dentisflow.modules` entry-point group and `X-Dentisflow-Signature` header have been renamed directly in a single change (§4.2), **unless** the operator has explicitly confirmed a real external consumer exists for this specific project — in which case the documented fallback procedure (§4.2/§10) was followed instead, with the confirming evidence recorded.
- [ ] No `LICENSE` file has been authored or reconstructed from the README paraphrase or from the recovered git-history text in §8.2. E8 remains explicitly open in the roadmap tracker, including the rebranding/white-label question and the unresolved licensor-identity question (§8.2/§8.3), until the actual licensor confirms in writing.
- [ ] The "Powered by Dentisflow"/"Powered by DentistFlow" footer text change ships only with an explicit sign-off referencing E8 — never silently as part of a bulk text swap.
- [ ] **Zero** module-manifest `"author"` fields have changed — neither the individual contributor handles (`Valeriooooh`, `lamanji`, `tresundios`) nor the team labels (`"Dentisflow Core Team"`, `"Dentisflow Contributors"`), per §4.1's corrected distinction between original authorship and current product branding — confirmed by diff, not by assumption.
- [ ] Every locale file's product-name substitution (§3.9/§2.2) is limited to the enumerated occurrences; every other string in every locale file is byte-identical to its pre-rename state, confirmed by diff across the full file list, not only en/fr/ar.
- [ ] Fresh install and upgrade-from-existing-install have both been verified per §11.
- [ ] Full backend and frontend regression is green.
- [ ] A backup was taken via the existing `db backup` CLI command immediately before the §4.4 migration ran, and a restore of that backup was verified to predate the column rename (§10/§11) — using the existing, documented backup/restore tooling, not new tooling built for this plan.
- [ ] `scripts/dentisflow-reset-demo.sh`/`.cron` are either (a) confirmed to have no real deployed target this project controls, and simply renamed in-repo, or (b) redeployed to, and confirmed working on, a host this project genuinely controls before the old files are removed from it — whichever §1.1's operator-confirmed fact turns out to be.
- [ ] No production domain beyond what the organization has actually registered and confirmed appears anywhere in the codebase; no publish to `ghcr.io/dentistflow/...` is claimed as complete until that namespace actually exists and has been verified by a real pull.
- [ ] Historical documents (changelog entries, ADRs, dated planning snapshots) remain textually unaltered.
- [ ] Governance-file attribution (maintainers, contributors, Contributor Covenant notice) is preserved verbatim if/when those files are recreated.
- [ ] No module currently excluded or postponed under Revised Phase 10, and no PWA/patient-portal/new-integration surface that does not already exist, has been introduced as a side effect of this work (§7/§9 non-goals).
- [ ] No live submission to the real AEAT (Spain) or NAV Online (Hungary) regulatory systems occurred as part of verifying any change to `verifactu`/`nav_online` files — all verification used existing sandboxed/unit coverage (§9 non-goals/§11).
- [ ] Every existing migration file across every module, not only `migration_import`'s, remains byte-identical to its pre-rename committed state — `mig_0005` is additive, nothing already shipped was edited.

---

## 14. Mapping to Existing Roadmap Findings

This project's own roadmap uses **two phase numberings**: the *original* numbering (as first recorded in `BASE_SYSTEM_FINDINGS.md`) and the *revised* numbering (`BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md`'s 12-phase restructure, "Revised Phase 1" through "Revised Phase 12"). The table below gives both, since the two documents disagree in number even when they agree on content, and cites the exact lines that place each finding.

| Roadmap ID | What it covers | Orig. phase | Revised phase | Intersection with this plan |
|---|---|---|---|---|
| **B17** | No logo *image* in notification emails (`Clinic.logo` reaches PDFs only; email header renders `clinic_name` as text) | 6 | **7** — "Complete existing branding, localization and responsive interfaces" (`BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md:225`) | This plan's Batch 1 branding mechanism (§9/§3.11) is the vehicle B17 was already going to need; the rename doesn't change B17's scope, it just supplies the new default name/asset the mechanism will carry. **Not marked complete by this plan** — B17 is still "Not started" on its own engineering merits (logo-as-image in emails) regardless of what the product is called. |
| **B18** | No centralized, reusable branding configuration | 6 | **7** (`:226`) | Confirmed still unimplemented by this investigation (§3.3). This plan treats implementing the single authoritative mechanism (§3.11) as a **prerequisite batch**, not a duplicate design effort — the detailed clinic-level design stays owned by `BASE_SYSTEM_REPAIR_PLAN.md` item 40; this plan only adds "the fallback default is centrally sourced, and that default is DentistFlow" as one more input. **Not marked complete** — B18 remains open for everything beyond the default-identity piece this plan adds (logo-as-image, colors, reply-to, footer-link config). |
| **B20** | Accessibility testing (folded into B46) | 6 | **7** (`:227`) | Same phase as B46 below; this plan's SVG `aria-label` fixes (§3.12) are a small input to B20/B46's audit, not a substitute for it. |
| **B46** | Professional UI consistency, mobile responsiveness, en/fr/ar (+RTL) coverage, accessibility — explicitly an audit-and-close-gaps pass, never a rewrite of already-correct translations | 6 | **7** (`:228`) | This plan's literal-string swaps (§3.9) ride along with B46's pass but are capped at exactly the enumerated occurrences — the preservation rule from B46 is carried forward verbatim (not narrowed) and is itself part of §13's acceptance criteria. **Not marked complete** — B46's actual audit-and-close-gaps scope (consistency, responsiveness, RTL, accessibility beyond the specific strings this plan touches) is unaffected by the product name changing. |
| **C4** | Multilingual notification template *content* vs. UI chrome; incomplete brand-color config (shares root cause with B18) | 5/6 | **5** — "Repair and verify existing integrations" (`:196`), not Phase 7 | Same centralized-mechanism dependency as B17/B18 — no independent work needed beyond what Batch 1 already covers. Placed in Revised Phase 5 rather than 7 because the restructure report groups it with notification-integration work, not the branding/localization phase; this plan does not move it. |
| **B13** | Backup & DR — **correction, not a gap this plan needs to fill.** `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md:234` is explicit: *"Implemented backup tooling — real, source-confirmed (`app/cli/db.py`'s `db backup`)... Documented restoration procedure — real (`docs/workflows/backup-restore.md`)."* Only continuous PITR/WAL, cross-region replication, a one-click UI, and encryption-at-rest are genuinely missing. | 7 | **8** — "Complete infrastructure, reliability, security and disaster recovery" (`:230`) | This plan's §4.4 migration and §10's backup step **reuse** B13's existing tooling exactly as instructed; this plan does not claim backup/restore is missing, and does not advance B13's own genuinely-open items (PITR/WAL, cross-region, one-click UI, encryption-at-rest), which remain exactly as open as before. |
| **E8** | Commercial licensing verification — explicitly unresolved, no `LICENSE` file on `main`, now additionally evidenced by a real recovered historical license text with a three-times-changed licensor identity (§8.2/§8.3), licensor confirmation required, also covering whether rebranding/white-labeling itself is permitted | 2 (early) / 8 (final) | **5 (early) / 9 (final)** — `:198` places the early pass inside the Revised Phase 5 section; `:245` places the final re-confirmation in Revised Phase 9, "against the complete as-built provider set" | **Not resolved or advanced by this plan — made more precisely scoped, not closed.** Treated as a hard blocking prerequisite (Batch 0, §9) for exactly two things: the "Powered by DentistFlow" footer text and any claim that DentistFlow is available for white-label/commercial-SaaS resale. Every other batch in this plan proceeds independently of E8's resolution. **This plan does not mark E8, B17, B18, B46, C4, or B13 complete, closed, or narrowed in scope merely because the product's name changes or the rebranding work is completed** — a rename is orthogonal to whether the underlying engineering (B17/B18/B46/C4), the underlying legal question (E8), or B13's genuinely-open DR items (PITR/WAL, cross-region, one-click restore, encryption-at-rest) have actually been resolved. All twelve revised phases and every finding in them remain exactly as open as they were before this plan existed, except for the narrow, explicitly-enumerated pieces this plan itself completes (the default-identity input to B18, the §4.4 migration). |

---

## 15. Rebranding Preparation — Closure Summary

**Disambiguation, stated first because the term "Phase 1" is used in this document's history for two unrelated things, and conflating them would be exactly the kind of outdated/inconsistent statement this correction is about:**

| Term | What it actually refers to | Whose responsibility | Status in this document |
|---|---|---|---|
| **The existing system's Phase 1** (Revised Phase 1 — "Repair existing defects," `BASE_SYSTEM_ROADMAP_RESTRUCTURE_REPORT.md`) and its regression | The *pre-existing, already-in-progress* defect-repair work and full regression suite for the current `Dentisflow` system, entirely independent of rebranding | **Handled separately, explicitly not this process's responsibility** — per this round's instruction, this plan does not start, restart, monitor, or report on it (§15.1 below) | Not started, not run, not observed by this document at any point |
| **This rebranding plan's own preparation** | The investigation, design, and documentation work in §§1–14 of *this* document — what was actually produced across all correction rounds | This process | **Complete**, pending authorization (§15.5) |
| **The future rebranding implementation's own verification** | §11's verification matrix and §13's acceptance criteria — tests and checks that apply once implementation *of the rebrand* actually begins | Whoever implements the rebrand, once authorized | **Not started** — designed only; distinct from, and does not run on, the existing system's Phase 1 regression above |

Nothing in this section reports on, substitutes for, or depends on the existing system's Phase 1 regression. The two are unrelated processes that happen to share a document's attention, not a sequence where one gates or informs the other within this plan.

### 15.1 The existing system's Phase 1 regression — explicitly out of scope for this process

**Not started, not monitored, not reported on — by design, per this round's explicit instruction, not merely because access was unavailable.** The authoring request's original mention of "the full regression suite currently running" refers to the existing system's own, already-in-progress work (table above), which this process has never had a way to observe and — as of this round — has been told plainly is not its responsibility to start, restart, or monitor. **Exit code, failure count, error count, skipped-test count, deselected-test count, and execution duration for that regression are therefore not stated as any number, including zero, anywhere in this document.** Whoever is handling that regression separately will report its own result on its own timeline; this plan does not wait on it in order to be internally complete (§15.5), only on **explicit implementation authorization**, which is a separate, human decision rather than a test result.

### 15.2 What this preparation phase actually did (evidence-based, not assumed)

| Area | Status | Evidence |
|---|---|---|
| Deployment reality | **Confirmed** | §1.1: disjoint git history, `jadh1/dentalsystem` remote, no evidence of independent production customers/demo/images for this project specifically |
| Docker project identity, dev deployment | **Confirmed live** (this round) | §6.1: `docker ps`/`volume ls`/`network ls` run directly — `dentisflow-backend-1`/`dentisflow-db-1`/`dentisflow-frontend-1` up, `dentisflow_pgdata`/`dentisflow_storage_data`/`dentisflow_default` observed on disk |
| Docker project identity, prod/Coolify deployments | **Not confirmed — out of reach from here** | §6.1: no network access to any such deployment from this environment; the same two commands must be run there independently before their `name:` pin is added |
| Licensing recovery | **Done, not resolved** | §8.2/§8.3: a real, three-times-licensor-changed `LICENSE` text recovered from a disconnected git lineage; E8 remains open |
| Database migration design | **Designed, reviewed, not executed** | §4.4: actual revision graph verified (`mig_0004` is the real head), ~24 consumers enumerated, locking/failure-handling addressed; zero steps of its own verification sequence have been run |
| Branding-mechanism architecture | **Designed, not built** | §3.11: single canonical value, server-rendered SVGs, one real cross-runtime test — none of this code exists yet |
| Infrastructure default corrections | **Designed, not applied** | §6.3: `EMAIL_FROM_ADDRESS` guard, full-image-reference requirement, docs-URL empty default — value/config changes only, not yet made |
| Demo-reset script guard | **Designed, not applied** | §7: three-layer confirmation (no default, double-entry confirmation, existing `DEMO_MODE` check) — not yet implemented |
| Attribution/authorship preservation | **Confirmed by design, nothing changed** | §4.1/§8.5: zero module-manifest author fields touched; governance-file attribution recovered from git history for reference, not restored or altered |

### 15.3 What closing this preparation does *not* mean (restating §10.1, because this is the point most likely to be misread once work starts)

Closing this preparation — and, later, a clean result from the *rebranding implementation's own* future verification (§11/§13, not the existing system's Phase 1 regression, per §15's disambiguation table) — closes exactly one of three independent gates:

1. **Technical rename readiness** — what this plan designs and what §11/§13 verify once implementation happens. This is the only gate this plan, or its future implementation, can close.
2. **External infrastructure readiness** (own domain, registry, email-sending identity) — unaddressed by design; §7 lists what's needed and none of it exists yet.
3. **Commercial/public-distribution authorization** — gated entirely on E8, which remains open and is not advanced by any amount of technical correctness.

A passing rebranding-implementation regression, once that implementation happens and is tested, would be evidence toward gate 1 only — and even then, only for the rebrand's own changes, not a substitute for the existing system's separately-handled Phase 1 regression.

### 15.4 Preserved, unchanged by any of the three correction rounds

The existing 12-phase revised roadmap, every finding in it (B1–B46 and lettered variants, C1–C4, D/E items), the approved module scope, and every item deferred to Revised Phase 10 are preserved exactly as they stood before this plan existed. Nothing in §9's batches activates, narrows, or closes any of them except the two explicitly-scoped pieces this plan itself contributes (the default-identity input to B18's branding config; the `migration_import` rename migration) — restated in §14's closing row.

### 15.5 Status

**This rebranding preparation is complete.** It is not waiting on the existing system's Phase 1 regression (§15.1 — separate, not this process's responsibility) and is not self-certifying any result for it. The only thing this document is pending is **explicit implementation authorization** — a human decision, not a test result. No source code, configuration, database, Docker runtime state, or deployment has been modified in producing this document — the only Docker interaction performed was the read-only inspection in §6.1. This plan does not request authorization in this section; it stops here and waits, per the standing instruction.

---

*End of plan. Per the authoring request's restrictions, no source code, configuration, database, Docker, or deployment changes have been made in producing this document — only read-only inspection (§6.1) — and none should be made until explicit implementation authorization is given. The existing system's Phase 1 regression (§15.1) is handled separately and is not a precondition this document imposes.*
