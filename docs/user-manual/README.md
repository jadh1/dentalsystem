# User manual

End-user and administrator guides — how to *use* and *operate* Dentisflow.
Audience: clinic staff, self-hosters, on-call admins.

This folder is maintained in **three mandatory locales** — English,
French, Arabic — the same set root `CLAUDE.md`'s "Code style" section
maintains for the app's own UI. Every screen-level guide ships in all
three:

- [English (`en/`)](./en/) — original drafts, also the fallback when a
  page hasn't been translated into French or Arabic yet.
- [French (`fr/`)](./fr/) — translations.
- [Arabic (`ar/`)](./ar/) — translations, RTL.

[Spanish (`es/`)](./es/) predates this policy and is **preserved for
backward compatibility** (existing `/es/...` links keep working) but
is no longer a mandatory target for new or modified screens — don't
add to it, and don't block a page on an ES translation.

A page without its own French/Arabic file yet is not broken or
missing: the portal and the in-app help drawer both serve the English
content in its place (with a small "not yet translated" banner on the
help-drawer fragment) rather than a 404 — see
`docs/portal/.vitepress/help.ts`'s `withEnglishFallbacks` and
`docs/portal/nginx.conf`'s `user-manual/(fr|ar)` fallback location.
The known backlog from the en/fr/ar migration cutover is tracked in
`docs/user-manual/.i18n-baseline.json` (regenerate via
`python backend/scripts/generate_i18n_baseline.py` whenever a
translation is added) — `backend/scripts/check_docs_coverage.py` uses
it to tell a pre-existing gap apart from a genuinely new one.

See [ADR 0009](../adr/0009-documentation-portal.md) and
[the documentation portal technical reference](../technical/documentation-portal.md)
for the rule.

## What lives here

- Step-by-step product walkthroughs with screenshots from `../screenshots/`.
- Self-host install / restart / backup / troubleshooting guides.
- Demo data setup, login credentials, role testing.

## What does NOT belong here

- Implementation details → [`../technical/`](../technical/).
- Product specs (what + why) → [`../features/`](../features/).
- Per-module deep-dives → [`../modules/`](../modules/).
- Operational runbooks for incidents or end-to-end workflows → [`../workflows/`](../workflows/).

## Per-module structure

Modules with frontend screens get one subfolder per module, in every
mandatory locale:

```
user-manual/
├── en/
│   └── <module>/
│       ├── index.md
│       └── screens/<slug>.md
├── fr/
│   └── <module>/
│       ├── index.md
│       └── screens/<slug>.md
├── ar/
│   └── <module>/
│       ├── index.md
│       └── screens/<slug>.md
└── es/                        (legacy, preserved — not mandatory)
    └── <module>/
        ├── index.md
        └── screens/<slug>.md
```

Modules without frontend screens (backend-only, settings-injecting plugins)
do not need user-manual entries — they live in
`docs/technical/<module>/` only.

## Style

- All three mandatory locales: same structure, same screenshots, same
  frontmatter.
- Show, don't tell — embed screenshots from `../screenshots/`.
- Numbered steps; one screen per step.
- Each screen file starts with the
  [frontmatter contract](../technical/documentation-portal.md#2-frontmatter-contract-the-part-claude-relies-on).
