<script setup lang="ts">
/**
 * Applies `dir="rtl"` to the document root while viewing an Arabic
 * user-manual page (real or English-fallback — the fallback banner
 * itself already carries its own `dir="rtl"` on the help-drawer
 * fragment; this covers the full-page portal site). Reverts to `ltr`
 * everywhere else, including client-side navigation (VitePress is an
 * SPA after hydration, so this must be a watcher, not a one-time
 * check on mount).
 */
import { useRoute } from "vitepress";
import { computed, watchEffect } from "vue";
import { manualLocaleFromPath, RTL_LOCALES } from "./locale";

const route = useRoute();
const locale = computed(() => manualLocaleFromPath(route.path));

watchEffect(() => {
  if (typeof document === "undefined") return;
  document.documentElement.dir = RTL_LOCALES.has(locale.value) ? "rtl" : "ltr";
});
</script>

<template />
