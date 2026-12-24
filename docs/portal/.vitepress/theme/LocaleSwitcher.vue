<script setup lang="ts">
/**
 * Language selector for `/user-manual/**` pages — links to the same
 * relative page under each maintained locale (+ legacy Spanish).
 *
 * Doesn't verify client-side whether the target locale has its own
 * translation (no page manifest is shipped to the browser) — always
 * offers all four. That's safe, not a lie: a French/Arabic page
 * without its own translation yet falls back to the English content
 * via nginx (`docs/portal/nginx.conf`'s `user-manual/(fr|ar)` location)
 * rather than 404ing, so every link here always resolves to something
 * real. Hidden entirely outside `/user-manual/` (the rest of the site
 * is EN-only by policy, nothing to switch).
 */
import { useData, useRoute } from "vitepress";
import { computed } from "vue";
import { manualLocaleFromPath } from "./locale";

const route = useRoute();

const LOCALE_LABELS: Record<string, string> = {
  en: "English",
  fr: "Français",
  ar: "العربية",
  es: "Español (legacy)",
};

const isManualPage = computed(() => route.path.startsWith("/user-manual/"));
const currentLocale = computed(() => manualLocaleFromPath(route.path));

const links = computed(() => {
  const path = route.path;
  const match = path.match(/^\/user-manual\/([a-z]{2})(\/.*)?$/);
  const rest = match?.[2] ?? "/";
  return Object.keys(LOCALE_LABELS).map((code) => ({
    code,
    label: LOCALE_LABELS[code] ?? code,
    href: `/user-manual/${code}${rest}`,
  }));
});

// VitePress strips `.html`/`cleanUrls` already handle this at serve
// time; `useData()` kept only so a future addition (e.g. showing the
// page title) has it on hand without re-deriving.
useData();
</script>

<template>
  <nav v-if="isManualPage" class="locale-switcher" aria-label="Manual language">
    <a
      v-for="link in links"
      :key="link.code"
      :href="link.href"
      class="locale-switcher__link"
      :class="{ 'locale-switcher__link--active': link.code === currentLocale }"
      :aria-current="link.code === currentLocale ? 'true' : undefined"
    >
      {{ link.label }}
    </a>
  </nav>
</template>

<style scoped>
.locale-switcher {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
  margin: 0 0 1rem 0;
  font-size: 0.82rem;
}
.locale-switcher__link {
  padding: 0.15rem 0.55rem;
  border-radius: 999px;
  border: 1px solid var(--vp-c-divider);
  color: var(--vp-c-text-2);
  text-decoration: none;
}
.locale-switcher__link:hover {
  border-color: var(--vp-c-brand-1);
  color: var(--vp-c-brand-1);
}
.locale-switcher__link--active {
  background: var(--vp-c-brand-soft);
  border-color: var(--vp-c-brand-1);
  color: var(--vp-c-brand-1);
  font-weight: 600;
}
</style>
