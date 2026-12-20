<script setup lang="ts">
// Vocabulary: every word that names this music, by facet, with how many
// tracks carry it. The index you build by generating and tagging; each word
// opens its tag page.

import { computed, onMounted, ref } from 'vue'
import { Search, Tags } from 'lucide-vue-next'
import { useMusicLibrary, type MusicScope } from '@/composables/useMusicLibrary'
import { orderFacets, tagLabel, type FacetCounts } from '@/utils/musicTags'

definePageMeta({ layout: 'app' })

const { t, te } = useI18n()
const { isAuthenticated } = useAuth()
const { facets } = useMusicLibrary()

const scope = computed<MusicScope>(() => (isAuthenticated.value ? 'mine' : 'all'))
const counts = ref<FacetCounts | null>(null)
const loading = ref(true)
const filter = ref('')
const order = ref<'count' | 'name'>('count')

const groups = computed(() => {
  const f = counts.value?.facets ?? {}
  const needle = filter.value.trim().toLowerCase()
  return orderFacets(Object.keys(f)).map((facet) => {
    let values = (f[facet] ?? []).filter(
      (v) => !needle || v.value.includes(needle.replace(/\s+/g, '-')) || tagLabel(v.tag).toLowerCase().includes(needle),
    )
    if (order.value === 'name') values = [...values].sort((a, b) => a.value.localeCompare(b.value))
    return { facet, values, total: f[facet]?.length ?? 0 }
  }).filter((g) => g.values.length)
})
const facetName = (f: string) => (te(`music.facetsPlural.${f}`) ? t(`music.facetsPlural.${f}`) : f)

onMounted(async () => {
  try {
    counts.value = await facets({ scope: scope.value })
  } finally {
    loading.value = false
  }
})
</script>

<template>
  <div class="mx-auto w-full max-w-6xl space-y-6 px-3 py-6 sm:px-6">
    <div class="space-y-4">
      <DashboardPageHeader :title="t('music.vocabularyTitle')" :description="t('music.vocabularySubtitle')" />
      <MusicNav />
    </div>

    <div v-if="loading" class="space-y-3">
      <div v-for="n in 4" :key="n" class="h-24 animate-pulse rounded-xl bg-muted" />
    </div>

    <div
      v-else-if="!counts || !Object.keys(counts.facets).length"
      class="flex flex-col items-center gap-3 rounded-xl border px-6 py-12 text-center"
    >
      <Tags class="size-10 text-muted-foreground" />
      <p class="max-w-md text-sm text-muted-foreground">{{ t('music.noTagsYet') }}</p>
    </div>

    <template v-else>
      <div class="flex flex-col gap-2 sm:flex-row sm:items-center">
        <div class="relative min-w-0 flex-1">
          <Search class="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input v-model="filter" type="search" class="h-10 pl-9" :placeholder="t('music.filterWords')" :aria-label="t('music.filterWords')" />
        </div>
        <ToggleGroup :model-value="order" type="single" @update:model-value="(v) => v && (order = v as typeof order)" variant="outline" class="shrink-0 self-start" :aria-label="t('music.sort.label')">
          <ToggleGroupItem value="count" class="h-10 px-3">{{ t('music.byCount') }}</ToggleGroupItem>
          <ToggleGroupItem value="name" class="h-10 px-3">{{ t('music.byName') }}</ToggleGroupItem>
        </ToggleGroup>
      </div>

      <p class="text-sm text-muted-foreground">
        {{ t('music.tracks', { n: counts.total }, counts.total) }}
      </p>

      <section
        v-for="g in groups"
        :id="g.facet"
        :key="g.facet"
        class="scroll-mt-20 space-y-3"
        data-testid="vocabulary-facet"
      >
        <h2 class="flex items-baseline gap-2 text-lg font-semibold">
          {{ facetName(g.facet) }}
          <span class="text-sm font-normal text-muted-foreground">{{ g.total }}</span>
        </h2>
        <div class="flex flex-wrap gap-1.5">
          <MusicTagChip v-for="v in g.values" :key="v.tag" :tag="v.tag" :count="v.count" />
        </div>
      </section>
      <p v-if="!groups.length" class="text-sm text-muted-foreground">{{ t('music.noResults') }}</p>
    </template>
  </div>
</template>
