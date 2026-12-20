<script setup lang="ts">
// The options column of a generate page (images, videos, music). From lg it
// is a plain card beside the composer. Below lg it folds into one row —
// "Options · 16:9 · 5 s" — right under the composer, so the prompt and the
// Generate button stay on the first screen of a phone and the knobs are one
// tap away instead of a wall to scroll past.
import { ref, type HTMLAttributes } from 'vue'
import { ChevronDown, SlidersHorizontal } from 'lucide-vue-next'
import { cn } from '@/lib/utils'

const props = defineProps<{ summary?: string; class?: HTMLAttributes['class'] }>()
const { t } = useI18n()
const open = ref(false)
</script>

<template>
  <Card :class="cn('gap-0 p-0', props.class)" data-testid="playground-options">
    <button
      type="button"
      class="flex min-h-11 w-full min-w-0 items-center gap-2 px-3 py-2 text-left lg:hidden"
      :aria-expanded="open"
      data-testid="playground-options-toggle"
      @click="open = !open"
    >
      <SlidersHorizontal class="size-4 shrink-0 text-muted-foreground" />
      <span class="shrink-0 text-sm font-medium">{{ t('playgroundUi.options') }}</span>
      <span v-if="summary" class="min-w-0 flex-1 truncate text-xs text-muted-foreground">{{ summary }}</span>
      <ChevronDown class="ml-auto size-4 shrink-0 text-muted-foreground transition-transform" :class="open ? 'rotate-180' : ''" />
    </button>
    <div class="space-y-4 p-4" :class="open ? 'border-t lg:border-t-0' : 'hidden lg:block'">
      <p class="hidden text-xs font-semibold uppercase tracking-wide text-muted-foreground lg:block">
        {{ t('playgroundUi.options') }}
      </p>
      <slot />
    </div>
  </Card>
</template>
