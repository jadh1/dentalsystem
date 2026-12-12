<script setup lang="ts">
/**
 * FilterChip — selectable chip for filter bars.
 * Selected state shows strong ring + solid background; unselected uses
 * `text-muted` alone. (Previously `opacity-60` dimmed the whole button
 * in the unselected state — SA-10 a11y sweep, 2026-12-11: that opacity
 * multiplier blends BOTH the text and the avatar's own already-readable
 * colour toward the page background, which can push an already-
 * borderline pair below WCAG AA even though each colour passes on its
 * own at full opacity — measured live down to 2.37:1 on
 * /reports/scheduling. Dropped the opacity dimming entirely; the ring/
 * background/text-colour change already distinguishes selected from
 * unselected without touching contrast.)
 * Supports a colour dot (cabinet) or a coloured initials avatar (professional).
 */
interface Props {
  label: string
  selected: boolean
  /** Optional colour swatch (hex) */
  color?: string
  /** Initials (e.g., for professional avatars). If provided with color, renders an avatar disc */
  initials?: string
}

const props = defineProps<Props>()

defineEmits<{
  toggle: []
}>()

// SA-10 a11y sweep (2026-12-11): the avatar's background is an
// arbitrary, clinic-assigned colour (a professional's / cabinet's own
// pick, not from this app's semantic palette), so a single fixed text
// colour cannot be audited once the way --color-primary-solid-text
// etc. were — a light pastel pick renders white-on-white-ish. See
// useReadableTextColor.ts for the shared contrast-pick logic (also
// used by every other arbitrary-colour avatar in the app).
const avatarTextColor = computed(() => readableTextColor(props.color))
</script>

<template>
  <button
    type="button"
    class="flex items-center gap-1.5 px-2 py-1 rounded-token-sm text-ui"
    :class="selected
      ? 'bg-surface-muted text-default ring-1 ring-[var(--color-border-strong)]'
      : 'text-muted hover:text-default'"
    @click="$emit('toggle')"
  >
    <span
      v-if="initials && color"
      class="w-5 h-5 rounded-full flex items-center justify-center text-[10px] font-semibold shrink-0"
      :style="{ backgroundColor: color, color: avatarTextColor }"
    >
      {{ initials }}
    </span>
    <span
      v-else-if="color"
      class="w-2.5 h-2.5 rounded-full shrink-0"
      :style="{ backgroundColor: color }"
    />
    <span>{{ label }}</span>
  </button>
</template>
