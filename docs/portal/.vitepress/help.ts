/**
 * Build-time generator for the in-app help fragments (Fase 5).
 *
 * After VitePress finishes building, we walk every screen markdown file
 * under `docs/user-manual/<lang>/<module>/screens/*.md`, render its body
 * with markdown-it, and emit a standalone HTML fragment at
 * `dist/<lang>/help/<route-slug>.html`. The frontend `<HelpButton />`
 * drawer points an iframe at this URL.
 *
 * Slug from route:
 *   /patients               → patients
 *   /patients/[id]          → patients_[id]
 *   /settings/verifactu/queue → settings_verifactu_queue
 *   /                       → index
 */
import { mkdir, readFile, readdir, stat, writeFile } from "node:fs/promises";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { join, resolve } from "node:path";
import MarkdownIt from "markdown-it";

const HERE = fileURLToPath(new URL(".", import.meta.url));
// docs/portal/.vitepress/ → /docs/.
const DOCS_ROOT = resolve(HERE, "..", "..");
const USER_MANUAL_ROOT = join(DOCS_ROOT, "user-manual");

// English, French, Arabic are the maintained portal locales (root
// CLAUDE.md "Code style" — same set the UI's own i18n maintains).
// Spanish predates that policy and is preserved for backward
// compatibility (`frontend/app/composables/useHelp.ts` still maps
// `es` through, and its existing fragments keep building), but is no
// longer a target for new translation work.
const LOCALES = ["en", "es", "fr", "ar"] as const;
const FALLBACK_LOCALE = "en" as const;
// Locales that fall back to the English screen's own content (with a
// translated banner) when no dedicated translation exists yet, rather
// than the generic "not documented" fragment Spanish already used
// during its own (now-complete) rollout — see `FALLBACK_BANNER_BY_
// LOCALE` below.
const LOCALES_WITH_ENGLISH_FALLBACK = ["fr", "ar"] as const;

const md = new MarkdownIt({
  html: true,
  linkify: true,
  typographer: true,
  breaks: false,
});

interface Frontmatter {
  module?: string;
  route?: string;
  screen?: string;
  [key: string]: unknown;
}

function parseFrontmatter(text: string): { fm: Frontmatter; body: string } {
  if (!text.startsWith("---")) return { fm: {}, body: text };
  const end = text.indexOf("\n---", 3);
  if (end === -1) return { fm: {}, body: text };
  const block = text.slice(3, end).trim();
  const body = text.slice(end + 4).replace(/^\s*\n/, "");
  const fm: Frontmatter = {};
  let listKey: string | null = null;
  for (const raw of block.split("\n")) {
    if (!raw.trim() || raw.trimStart().startsWith("#")) continue;
    if (raw.startsWith("  - ")) {
      if (!listKey) continue;
      const arr = (fm[listKey] as string[] | undefined) ?? [];
      arr.push(raw.slice(4).trim().replace(/^["']|["']$/g, ""));
      fm[listKey] = arr;
      continue;
    }
    if (raw.startsWith("- ")) continue;
    const colon = raw.indexOf(":");
    if (colon === -1) continue;
    const key = raw.slice(0, colon).trim();
    const value = raw.slice(colon + 1).trim();
    if (value === "") {
      listKey = key;
      fm[key] = [];
    } else {
      listKey = null;
      fm[key] = value.replace(/^["']|["']$/g, "");
    }
  }
  return { fm, body };
}

export function routeToSlug(route: string): string {
  // A screen's `route:` may carry a query string (the periodontogram view
  // deep-links `?clinicalMode=diagnosis&diagnosisView=periodontogram`).
  // Two reasons to keep the path only: the help drawer asks for the
  // fragment using `route.path`, which never includes a query, so writing
  // the query into the filename produced a file the app never requested
  // (silently falling back to the "not documented" fragment); and `?` is
  // an illegal filename character on Windows, so the build died with a bare
  // ENOENT there while Linux CI stayed green. The frontend's `routeToSlug`
  // (frontend/app/composables/useHelp.ts) is the matching half of this rule.
  const [pathOnly = ''] = route.split(/[?#]/)
  const trimmed = pathOnly.replace(/^\/+|\/+$/g, "")
  if (!trimmed) return "index"
  // Strip `[` `]` so the source MD filename does not collide with
  // VitePress' dynamic-route convention (`*[*].md` would expect a
  // companion `.paths.{js,ts}` file). The route itself keeps the
  // brackets — only the slug used as filename / fragment URL drops them.
  return trimmed.replace(/\//g, "_").replace(/[[\]]/g, "")
}

async function collectScreens(): Promise<
  Array<{ locale: string; module: string; route: string; body: string; file: string }>
> {
  const out: Array<{
    locale: string;
    module: string;
    route: string;
    body: string;
    file: string;
  }> = [];

  for (const locale of LOCALES) {
    const localeRoot = join(USER_MANUAL_ROOT, locale);
    if (!existsSync(localeRoot)) continue;
    const moduleEntries = await readdir(localeRoot, { withFileTypes: true });
    for (const moduleEntry of moduleEntries) {
      if (!moduleEntry.isDirectory()) continue;
      const screensDir = join(localeRoot, moduleEntry.name, "screens");
      if (!existsSync(screensDir)) continue;
      const screenFiles = await readdir(screensDir);
      for (const name of screenFiles) {
        if (!name.endsWith(".md")) continue;
        const filePath = join(screensDir, name);
        const text = await readFile(filePath, "utf-8");
        const { fm, body } = parseFrontmatter(text);
        if (!fm.route || typeof fm.route !== "string") continue;
        out.push({
          locale,
          module: moduleEntry.name,
          route: fm.route,
          body,
          file: filePath,
        });
      }
    }
  }

  return out;
}

const RTL_LOCALES = new Set(["ar"]);

const FRAGMENT_SHELL = (locale: string, title: string, body: string): string => `<!doctype html>
<html lang="${locale}" dir="${RTL_LOCALES.has(locale) ? "rtl" : "ltr"}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>${escapeHtml(title)}</title>
<link rel="stylesheet" href="/help-fragment.css">
</head>
<body class="help-fragment">
<article>
${body}
</article>
</body>
</html>
`;

function escapeHtml(s: string): string {
  return s
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

const NOT_FOUND_BY_LOCALE: Record<string, { title: string; body: string }> = {
  en: {
    title: "Help — page not documented yet",
    body: `<h1>No help for this screen yet</h1>
<p>This part of the app does not have contextual documentation in
the user manual yet. We're filling the gaps as each module is
revisited — see <a href="/user-manual/en/" target="_top">the user
manual</a> for what is already documented.</p>
<p>If you'd like a guide for this screen, please open an issue.</p>`,
  },
  es: {
    title: "Ayuda — pantalla aún sin documentar",
    body: `<h1>Aún no hay ayuda para esta pantalla</h1>
<p>Esta parte de la aplicación todavía no tiene documentación
contextual en el manual de usuario. Iremos cubriendo huecos a medida
que se revisen los módulos — consulta <a href="/user-manual/es/"
target="_top">el manual</a> para ver lo que ya está documentado.</p>
<p>Si necesitas una guía para esta pantalla, abre una incidencia.</p>`,
  },
  // fr/ar practically never hit this fragment — a missing fr/ar screen
  // renders the English content (via FALLBACK_BANNER_BY_LOCALE below)
  // instead of this generic message. Kept as a defensive fallback for
  // the one case neither exists: the route has no EN screen either.
  fr: {
    title: "Aide — page pas encore documentée",
    body: `<h1>Pas encore d'aide pour cet écran</h1>
<p>Cette partie de l'application n'a pas encore de documentation
contextuelle dans le manuel utilisateur. Nous comblons les lacunes au
fur et à mesure — consultez <a href="/user-manual/en/" target="_top">
le manuel (en anglais)</a> pour ce qui est déjà documenté.</p>
<p>Si vous souhaitez un guide pour cet écran, ouvrez une
incidence.</p>`,
  },
  ar: {
    title: "مساعدة — الصفحة غير موثّقة بعد",
    body: `<h1>لا توجد مساعدة لهذه الشاشة بعد</h1>
<p>هذا الجزء من التطبيق ليس لديه بعد توثيق سياقي في دليل المستخدم.
نعمل على سد الفجوات تباعًا — راجع <a href="/user-manual/en/"
target="_top">الدليل (بالإنجليزية)</a> لمعرفة ما هو موثَّق بالفعل.</p>
<p>إذا رغبت في دليل لهذه الشاشة، يُرجى فتح تذكرة (issue).</p>`,
  },
};

// Prepended to the English body when a fr/ar fragment falls back to it
// (no dedicated translation exists yet) — so the reader knows they're
// seeing the English version, not a silent substitution.
// Inline styles, not a `.help-fallback-banner` class in the (not yet
// created) `help-fragment.css` — this fragment has no other styling
// dependency and should render sensibly on its own regardless of
// whether that stylesheet ever lands.
const _BANNER_STYLE =
  "margin:0 0 1rem 0;padding:0.65rem 0.9rem;border-radius:6px;" +
  "background:#fff7e6;border:1px solid #f0c36d;color:#7a5200;" +
  "font-size:0.9rem;line-height:1.4;";
const FALLBACK_BANNER_BY_LOCALE: Record<string, string> = {
  fr: `<div style="${_BANNER_STYLE}"><strong>Traduction française pas encore disponible.</strong> Affichage de la version anglaise.</div>`,
  ar: `<div dir="rtl" style="${_BANNER_STYLE}"><strong>الترجمة العربية غير متوفرة بعد.</strong> يُعرض المحتوى بالإنجليزية.</div>`,
};

// A slug becomes a filename and then a URL path segment. Anything that
// only has meaning in a URL -- query separators, braces left over from a
// `{id}` route -- cannot be requested back by the app, which asks for
// `<slug>.html` built from the matched route (no query, brackets
// stripped). See `frontend/app/composables/useHelp.ts`.
const UNSERVABLE_IN_SLUG = /[?&=#{}]/;

/** For each locale in `LOCALES_WITH_ENGLISH_FALLBACK`, synthesize a
 * screen entry (English body + a translated "not yet translated"
 * banner) for every (module, route) that locale doesn't have its own
 * file for — so the help drawer shows real content instead of the
 * generic NOT_FOUND fragment while a translation is still pending
 * (point 8 of the en/fr/ar migration: no 404s, no broken links, a
 * genuine English fallback, not just a placeholder message). Already-
 * translated routes are left untouched — this only fills gaps. */
function withEnglishFallbacks(
  screens: Array<{ locale: string; module: string; route: string; body: string; file: string }>,
): Array<{ locale: string; module: string; route: string; body: string; file: string }> {
  const byLocaleKey = new Set(screens.map((s) => `${s.locale}/${s.module}/${s.route}`));
  const enScreens = screens.filter((s) => s.locale === FALLBACK_LOCALE);
  const synthesized: typeof screens = [];
  for (const target of LOCALES_WITH_ENGLISH_FALLBACK) {
    for (const en of enScreens) {
      const key = `${target}/${en.module}/${en.route}`;
      if (byLocaleKey.has(key)) continue; // real translation exists — don't override it
      const banner = FALLBACK_BANNER_BY_LOCALE[target] ?? "";
      synthesized.push({
        locale: target,
        module: en.module,
        route: en.route,
        body: `${banner}\n${en.body}`,
        file: en.file,
      });
    }
  }
  return [...screens, ...synthesized];
}

export async function buildHelpFragments(distDir: string): Promise<number> {
  const screens = withEnglishFallbacks(await collectScreens());
  let written = 0;

  // Two screens whose routes collapse to the same slug write the same
  // file, and the last one silently wins (#573). That is a real trap
  // here: the obvious "fix" for the periodontogram route -- changing
  // `{id}` to `[id]` -- would make it collide with the patient-detail
  // doc, and the patient page would lose its help with nothing to show
  // that it had happened. Fail the build instead.
  // Paths relative to `docs/`, so the message reads the same locally and
  // on a CI runner.
  const rel = (file: string) => file.replace(`${DOCS_ROOT}/`, "");
  const byTarget = new Map<string, Array<{ file: string; route: string }>>();
  for (const screen of screens) {
    const key = `${screen.locale}/${routeToSlug(screen.route)}`;
    const bucket = byTarget.get(key) ?? [];
    bucket.push({ file: rel(screen.file), route: screen.route });
    byTarget.set(key, bucket);
  }
  const collisions = [...byTarget.entries()].filter(([, v]) => v.length > 1);
  if (collisions.length > 0) {
    const detail = collisions
      .map(([key, v]) =>
        [
          `  ${key}.html would be written by ${v.length} screens:`,
          ...v.map((x) => `    ${x.file}  (route: ${x.route})`),
        ].join("\n"),
      )
      .join("\n");
    throw new Error(
      `Help fragment slug collision: two or more screens map to the same ` +
        `file, so one would overwrite the other.\n${detail}\n` +
        `Give each screen a route that collapses to a distinct slug.`,
    );
  }

  // Not fatal, because the fix needs a decision on how sub-views are
  // addressed (#573) and failing here would block every unrelated build
  // until that lands. Loud, because the symptom otherwise shows up only
  // as "No help for this screen yet" in the drawer.
  const unservable = [...byTarget.keys()].filter((k) => UNSERVABLE_IN_SLUG.test(k));
  if (unservable.length > 0) {
    console.warn(
      `[help] ${unservable.length} fragment(s) have a slug the app can never ` +
        `request, so their help drawer always falls back (#573):`,
    );
    for (const key of unservable.sort()) {
      const screens_ = byTarget.get(key) ?? [];
      console.warn(`  ${key}.html  <- ${screens_.map((x) => x.file).join(", ")}`);
    }
  }

  for (const screen of screens) {
    const slug = routeToSlug(screen.route);
    const outDir = join(distDir, screen.locale, "help");
    await mkdir(outDir, { recursive: true });
    const html = md.render(screen.body);
    // First H1 in the body is the title; fall back to module + route.
    const titleMatch = screen.body.match(/^#\s+(.+)$/m);
    const title = titleMatch
      ? titleMatch[1].trim()
      : `${screen.module} — ${screen.route}`;
    const out = FRAGMENT_SHELL(screen.locale, title, html);
    await writeFile(join(outDir, `${slug}.html`), out, "utf-8");
    written++;
  }

  // Per-locale fallback fragment served by nginx when no specific file
  // matches the requested route. Keeps the iframe's HTTP status at 200
  // so the in-app drawer renders a friendly message instead of nginx's
  // raw 404 page.
  for (const locale of LOCALES) {
    const outDir = join(distDir, locale, "help");
    await mkdir(outDir, { recursive: true });
    const data = NOT_FOUND_BY_LOCALE[locale];
    const out = FRAGMENT_SHELL(locale, data.title, data.body);
    await writeFile(join(outDir, "_not-found.html"), out, "utf-8");
  }

  return written;
}
