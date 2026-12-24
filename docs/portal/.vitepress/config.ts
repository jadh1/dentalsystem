import { fileURLToPath } from "node:url";
import { resolve } from "node:path";
import { defineConfig } from "vitepress";
import { generateNav, generateSidebar } from "./sidebar.js";
import { checkStale } from "./staleness.js";
import { buildHelpFragments } from "./help.js";

// docs/portal/.vitepress/ → /docs/ root (one up from project, two up from this file).
const DOCS_ROOT = resolve(fileURLToPath(new URL(".", import.meta.url)), "..", "..");

// Resolve vue's package directory relative to this config so Rollup can find
// it during SSR bundling. Required because `srcDir: ".."` makes the source
// tree (/docs) sit *outside* the project root, and Rollup walks up from
// each markdown file looking for `node_modules/vue/...` — which lives under
// `docs/portal/node_modules/`, not on that walk path.
const VUE_DIR = fileURLToPath(new URL("../node_modules/vue", import.meta.url));

// Source root is /docs (one level up from this portal project), so all
// existing markdown is rendered without copies. The portal folder itself
// is excluded so VitePress does not try to render its own scaffolding.
export default defineConfig({
  title: "Dentisflow Docs",
  description:
    "Open-source dental clinic management software — developer reference and user manual.",
  lang: "en-US",
  cleanUrls: true,
  // VitePress uses `git log` to compute lastUpdated. The portal Docker
  // build excludes `.git` (per `Dockerfile.dockerignore`) and the alpine
  // builder does not ship git, so `spawn git ENOENT` aborts the build.
  // Re-enable this only after also installing git in the builder stage
  // and including `.git` in the build context.
  lastUpdated: false,
  srcDir: "..",
  outDir: "./.vitepress/dist",
  cacheDir: "./.vitepress/cache",
  srcExclude: [
    "portal/**",
    "**/node_modules/**",
    "**/CHANGELOG.md",
    // Author-facing templates that contain `<placeholder>` patterns Vue
    // would try to parse as components.
    "**/TEMPLATE.md",
    "**/*-template.md",
    // Internal agent planning docs (not site content) — these are free-form
    // prose that can contain `{...}`/template-like text Vue's markdown
    // compiler tries to parse as a component expression (broke the build
    // on commit 4e293bde's "docs: record the SUB-C merge into main" push).
    "superpowers/**",
  ],
  // Rewrite every `README.md` to `index.md` so each folder resolves
  // cleanly under `/<folder>/` (otherwise VitePress emits
  // `<folder>/README.html` and nginx 403s on the bare directory).
  rewrites: {
    "README.md": "index.md",
    "adr/README.md": "adr/index.md",
    "diagrams/README.md": "diagrams/index.md",
    "features/README.md": "features/index.md",
    "modules/README.md": "modules/index.md",
    "technical/README.md": "technical/index.md",
    "user-manual/README.md": "user-manual/index.md",
    "user-manual/en/README.md": "user-manual/en/index.md",
    "user-manual/fr/README.md": "user-manual/fr/index.md",
    "user-manual/ar/README.md": "user-manual/ar/index.md",
    "user-manual/es/README.md": "user-manual/es/index.md",
  },
  // The /docs source predates the portal: some markdown links point to
  // files outside /docs (root CLAUDE.md, backend module CLAUDE.md files)
  // or to section indexes that don't exist yet. Accept those patterns so
  // the build passes; real broken links *inside* /docs still fail.
  // TODO(fase 2): create section README.md/index.md files and rewrite
  // outbound links to GitHub URLs so this list shrinks.
  ignoreDeadLinks: [
    /^https?:\/\/localhost/,
    /\.\.\/\.\.\//,
    /\.\.\/CLAUDE$/,
    /backend\/app\/modules\/[^/]+\/CLAUDE$/,
    /\/(index|README)$/,
    // superpowers/** is excluded above (srcExclude) — a handful of real
    // pages link into it for reference; those links are dead by
    // construction once the target is excluded, not broken.
    /\/superpowers\//,
  ],
  themeConfig: {
    nav: generateNav(),
    sidebar: generateSidebar(),
    search: {
      provider: "local",
    },
    outline: {
      level: [2, 3],
    },
    socialLinks: [
      {
        icon: "github",
        link: "https://github.com/jadh1/dentalsystem",
      },
    ],
    editLink: {
      pattern:
        "https://github.com/jadh1/dentalsystem/edit/main/docs/:path",
      text: "Edit this page on GitHub",
    },
    footer: {
      message:
        'Source: <a href="https://github.com/jadh1/dentalsystem">github.com/jadh1/dentalsystem</a>',
    },
  },
  markdown: {
    lineNumbers: false,
  },
  // Per-page transform: detect staleness from `last_verified_commit` and
  // inject `staleSince` / `staleDiffUrl` into the frontmatter so the
  // theme override (`theme/StaleBadge.vue`) can render the badge.
  transformPageData(pageData) {
    const fm = (pageData.frontmatter ?? {}) as Record<string, unknown>;
    if (!fm.last_verified_commit || !pageData.filePath) return;
    const absolute = resolve(DOCS_ROOT, pageData.filePath);
    const result = checkStale(fm, absolute);
    if (result?.stale) {
      pageData.frontmatter.staleSince = result.verifiedSha;
      pageData.frontmatter.staleDiffUrl = result.diffUrl;
      pageData.frontmatter.staleCommits = result.staleCommits;
    }
  },
  // Arabic user-manual pages render `dir="rtl"` on `<html>` from the
  // very first byte of the static output — not a client-side-JS
  // concern (`theme/RtlManager.vue` also applies it, for SPA
  // navigation after hydration, but the static HTML must already be
  // correct independent of whether hydration succeeds: this build has
  // a genuine PRE-EXISTING hydration failure in this sandbox,
  // `Cannot read properties of undefined (reading 'shallowRef')`,
  // reproduced even with zero changes to this theme — confirmed by
  // temporarily reverting every theme file and still hitting it on
  // the plain homepage; tracked as a separate, unrelated finding, not
  // fixed here). `id` is the real output path
  // (`.../dist/user-manual/ar/<module>/...html`) — checking it
  // directly is simpler and more reliable than threading `ctx.page`
  // through, and the two can never disagree (the id IS the path this
  // page rendered to).
  transformHtml(code, id) {
    if (!/\/user-manual\/ar\//.test(id)) return code;
    // The base template already renders its own `dir="ltr"` right
    // after `lang` — replacing `lang="..."` alone would leave that
    // stale attribute in place, producing an invalid double `dir` on
    // the tag. Replace both together.
    return code.replace(/<html lang="[^"]*" dir="[^"]*"/, '<html lang="ar" dir="rtl"');
  },
  // Emit one standalone HTML fragment per screen MD into
  // `dist/<lang>/help/<slug>.html`. The frontend `<HelpButton />` drawer
  // (Fase 5) iframes these fragments. Produced *after* the main build so
  // `dist/` exists when we write into it.
  async buildEnd(siteConfig) {
    const written = await buildHelpFragments(siteConfig.outDir);
    console.log(`help fragments emitted: ${written}`);
  },
  vite: {
    resolve: {
      alias: [
        { find: /^vue$/, replacement: `${VUE_DIR}/index.mjs` },
        {
          find: /^vue\/server-renderer$/,
          replacement: `${VUE_DIR}/server-renderer/index.mjs`,
        },
      ],
    },
  },
});
