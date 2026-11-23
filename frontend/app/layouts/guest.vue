<script setup lang="ts">
</script>

<template>
  <div class="min-h-screen flex flex-col bg-canvas">
    <DemoBanner />
    <div class="absolute top-3 end-3">
      <UColorModeButton />
    </div>
    <div class="flex-1 flex items-center justify-center">
      <slot />
    </div>
  </div>
</template>
