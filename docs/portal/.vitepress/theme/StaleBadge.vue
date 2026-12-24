<script setup lang="ts">
import { useData, useRoute } from "vitepress";
import { computed } from "vue";
import { manualLocaleFromPath } from "./locale";

const { frontmatter } = useData();
// Path-derived, not `useData().lang` — see locale.ts's own docstring
// for why that was never actually reliable here (fixed alongside the
// en/fr/ar migration, not a new bug introduced by it).
const route = useRoute();
const locale = computed(() => manualLocaleFromPath(route.path));

const isStale = computed(() => Boolean(frontmatter.value.staleSince));

const MESSAGES: Record<string, { title: string; one: string; many: (n: number) => string; link: string }> = {
  es: {
    title: "Esta página podría estar desactualizada",
    one: "1 commit nuevo desde la última verificación.",
    many: (n) => `${n} commits nuevos desde la última verificación.`,
    link: "Ver cambios →",
  },
  fr: {
    title: "Cette page pourrait être obsolète",
    one: "1 nouveau commit depuis la dernière vérification.",
    many: (n) => `${n} nouveaux commits depuis la dernière vérification.`,
    link: "Voir les changements →",
  },
  ar: {
    title: "قد تكون هذه الصفحة قديمة",
    one: "تغيير واحد جديد منذ آخر تحقق.",
    many: (n) => `${n} تغييرات جديدة منذ آخر تحقق.`,
    link: "عرض التغييرات ←",
  },
  en: {
    title: "This page may be out of date",
    one: "1 new commit since last verification.",
    many: (n) => `${n} new commits since last verification.`,
    link: "View changes →",
  },
};

const copy = computed(() => MESSAGES[locale.value] ?? MESSAGES.en!);

const message = computed(() => copy.value.title);

const detail = computed(() => {
  const count = Number(frontmatter.value.staleCommits || 0);
  if (!count) return "";
  return count === 1 ? copy.value.one : copy.value.many(count);
});

const linkLabel = computed(() => copy.value.link);
</script>

<template>
  <aside v-if="isStale" class="stale-badge" role="status">
    <div class="stale-badge__title">⚠ {{ message }}</div>
    <div v-if="detail" class="stale-badge__detail">{{ detail }}</div>
    <a
      v-if="frontmatter.staleDiffUrl"
      :href="frontmatter.staleDiffUrl"
      class="stale-badge__link"
      target="_blank"
      rel="noopener"
    >
      {{ linkLabel }}
    </a>
  </aside>
</template>

<style>
.stale-badge {
  margin: 0 0 1.5rem 0;
  padding: 0.85rem 1rem;
  border-radius: 8px;
  background: var(--vp-c-warning-soft, rgba(234, 179, 8, 0.12));
  border: 1px solid var(--vp-c-warning-2, rgba(234, 179, 8, 0.5));
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem 1rem;
  font-size: 0.92rem;
  line-height: 1.4;
}
.stale-badge__title {
  color: var(--vp-c-warning-1, #92651a);
  font-weight: 600;
}
.stale-badge__detail {
  color: var(--vp-c-text-2, #4b5563);
}
.stale-badge__link {
  color: var(--vp-c-warning-1, #92651a);
  text-decoration: underline;
  font-weight: 500;
  margin-left: auto;
}
.stale-badge__link:hover {
  text-decoration: none;
}
</style>
