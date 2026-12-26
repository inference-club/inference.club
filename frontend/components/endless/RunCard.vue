<script setup lang="ts">
// One run in the gallery: its cover, where it stands, how far it has got.
import { computed } from 'vue'
import { Film, Infinity as InfinityIcon, Loader2 } from 'lucide-vue-next'
import type { EndlessRun } from '@/types/endless'
import { endlessClock, endlessIsActive } from '@/composables/useEndless'
import { formatRelative } from '@/utils/inference'

const props = defineProps<{ run: EndlessRun }>()
const { t } = useI18n()
const fraction = computed(() => (props.run.target_scenes ? Math.min(1, props.run.scenes_done / props.run.target_scenes) : 0))
const live = computed(() => endlessIsActive(props.run))
</script>

<template>
  <NuxtLink
    :to="`/dashboard/endless/${run.id}`"
    class="group flex min-w-0 overflow-hidden rounded-xl border bg-card shadow-sm transition-colors hover:border-primary/40 sm:block sm:rounded-2xl"
    data-testid="endless-card"
    :data-film="run.film_url ? 'yes' : 'no'"
  >
    <!-- Phones: a compact row (thumbnail left), so a screen holds several runs. -->
    <div class="relative aspect-video w-36 shrink-0 overflow-hidden bg-muted sm:w-auto">
      <img v-if="run.cover_url" :src="thumb(run.cover_url, 640)" alt="" class="h-full w-full object-cover transition-transform duration-500 group-hover:scale-[1.02]" loading="lazy">
      <div v-else class="flex h-full items-center justify-center bg-gradient-to-br from-muted via-muted to-primary/10">
        <Loader2 v-if="live" class="size-6 animate-spin text-muted-foreground" />
        <InfinityIcon v-else class="size-7 text-muted-foreground" />
      </div>
      <div class="absolute left-1.5 top-1.5 hidden items-center gap-1.5 sm:left-2 sm:top-2 sm:flex">
        <EndlessStatusBadge :status="run.status" class="bg-background/85! backdrop-blur" />
      </div>
      <span
        v-if="run.film_url"
        class="absolute right-1.5 top-1.5 inline-flex items-center gap-1 rounded-full bg-primary px-1.5 py-0.5 text-2xs font-medium text-primary-foreground shadow sm:right-2 sm:top-2 sm:px-2 sm:text-xs"
        data-testid="endless-card-film"
      >
        <Film class="size-3" /> {{ t('endless.card.fullFilm') }}
      </span>
      <span class="absolute bottom-1.5 right-1.5 rounded bg-black/60 px-1.5 py-0.5 font-mono text-2xs tabular-nums text-white sm:bottom-2 sm:right-2 sm:text-xs">
        {{ endlessClock(run.seconds) }}
      </span>
      <div class="absolute inset-x-0 bottom-0 h-1 bg-black/20">
        <div class="h-full bg-primary transition-[width] duration-700" :class="live ? 'animate-pulse' : ''" :style="{ width: `${fraction * 100}%` }" />
      </div>
    </div>
    <div class="min-w-0 flex-1 px-2.5 py-2 sm:p-3">
      <p class="truncate text-sm font-medium sm:text-base">{{ run.title || t('endless.untitled') }}</p>
      <p class="mt-0.5 line-clamp-1 break-words text-xs text-muted-foreground sm:line-clamp-2 sm:text-sm">{{ run.brief }}</p>
      <p class="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-muted-foreground sm:mt-2">
        <EndlessStatusBadge :status="run.status" class="sm:hidden" />
        <span class="tabular-nums">{{ t('endless.card.scenes', { done: run.scenes_done, total: run.target_scenes }) }}</span>
        <span v-if="live && run.current?.step" class="inline-flex min-w-0 items-center gap-1 text-primary">
          · <span class="truncate">{{ t(`endless.step.${run.current.step}`) }}</span>
        </span>
        <span v-else-if="run.status === 'error' && run.error" class="min-w-0 truncate text-destructive" :title="run.error">· {{ run.error }}</span>
        <span class="ml-auto shrink-0">{{ formatRelative(run.created) }}</span>
      </p>
    </div>
  </NuxtLink>
</template>
