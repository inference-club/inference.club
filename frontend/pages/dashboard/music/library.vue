<script setup lang="ts">
// Library: every finished song, searchable, sortable and filterable by tags
// (all selected tags must match). State lives in the URL (?q, ?sort, ?tag) so
// a filtered view can be shared or bookmarked. Play / Shuffle queue the whole
// filtered set, not just the loaded rows.

import { computed, onMounted, ref, watch } from 'vue'
import { ListFilter, Loader2, Plus, Search, X } from 'lucide-vue-next'
import type { InferenceRequest } from '@/types'
import { useMusicLibrary, type TrackSort } from '@/composables/useMusicLibrary'
import { formatRuntime, tracksFromRequests } from '@/utils/player'
import { orderFacets, tagLabel, type FacetCounts } from '@/utils/musicTags'

definePageMeta({ layout: 'app', requireAuth: true, gateTitleKey: 'dashboard.items.music' })

const PAGE = 50
const SORTS: TrackSort[] = ['newest', 'oldest', 'title', 'popular']

const { t, te } = useI18n()
const route = useRoute()
const router = useRouter()
const { listTracks, listAllTracks, facets } = useMusicLibrary()

const asList = (v: unknown): string[] =>
  (Array.isArray(v) ? v : v != null ? [v] : []).map(String).filter(Boolean)

const q = ref(String(route.query.q ?? ''))
const sort = ref<TrackSort>(SORTS.includes(route.query.sort as TrackSort) ? (route.query.sort as TrackSort) : 'newest')
const tags = ref<string[]>(asList(route.query.tag))

const rows = ref<InferenceRequest[]>([])
const count = ref(0)
const loading = ref(true)
const loadingMore = ref(false)
const counts = ref<FacetCounts | null>(null)
const filterOpen = ref(false)

const tracks = computed(() => tracksFromRequests(rows.value))
const runtime = computed(() => formatRuntime(counts.value?.total_seconds))
const query = computed(() => ({ tags: tags.value, search: q.value, sort: sort.value }))
const filtered = computed(() => !!(q.value.trim() || tags.value.length))
const contextLabel = computed(() =>
  tags.value.length ? tags.value.map((x) => tagLabel(x)).join(' + ') : t('music.yourLibrary'),
)
const facetOptions = computed(() => {
  const f = counts.value?.facets ?? {}
  return orderFacets(Object.keys(f)).map((facet) => ({
    facet,
    values: (f[facet] ?? []).filter((v) => !tags.value.includes(v.tag)),
  })).filter((g) => g.values.length)
})
const facetName = (f: string) => (te(`music.facets.${f}`) ? t(`music.facets.${f}`) : f)

const load = async () => {
  loading.value = true
  try {
    const [page, f] = await Promise.all([
      listTracks(query.value, PAGE, 0),
      facets({ tags: tags.value, search: q.value }).catch(() => null),
    ])
    rows.value = page.results
    count.value = page.count
    counts.value = f
  } finally {
    loading.value = false
  }
}

const loadMore = async () => {
  loadingMore.value = true
  try {
    const page = await listTracks(query.value, PAGE, rows.value.length)
    rows.value = [...rows.value, ...page.results]
    count.value = page.count
  } finally {
    loadingMore.value = false
  }
}

const syncUrl = () => {
  router.replace({
    query: {
      ...(q.value.trim() ? { q: q.value.trim() } : {}),
      ...(sort.value !== 'newest' ? { sort: sort.value } : {}),
      ...(tags.value.length ? { tag: tags.value } : {}),
    },
  })
}

let debounce: ReturnType<typeof setTimeout> | null = null
watch(q, () => {
  if (debounce) clearTimeout(debounce)
  debounce = setTimeout(() => {
    syncUrl()
    load()
  }, 300)
})
watch([sort, tags], () => {
  syncUrl()
  load()
}, { deep: true })

const addTag = (tag: string) => {
  if (!tags.value.includes(tag)) tags.value = [...tags.value, tag]
  filterOpen.value = false
}
const removeTag = (tag: string) => {
  tags.value = tags.value.filter((x) => x !== tag)
}
const clearAll = () => {
  q.value = ''
  tags.value = []
}

onMounted(load)
</script>

<template>
  <div class="mx-auto w-full max-w-6xl space-y-6 px-3 py-6 sm:px-6">
    <div class="space-y-4">
      <DashboardPageHeader :title="t('music.nav.library')" :description="t('music.librarySubtitle')" />
      <MusicNav />
    </div>

    <!-- Search, sort, filter -->
    <section class="space-y-3">
      <div class="flex flex-col gap-2 sm:flex-row">
        <div class="relative min-w-0 flex-1">
          <Search class="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            v-model="q"
            type="search"
            class="h-10 pl-9"
            :placeholder="t('music.searchPlaceholder')"
            :aria-label="t('music.searchPlaceholder')"
            data-testid="library-search"
          />
        </div>
        <div class="flex gap-2">
          <Select v-model="sort">
            <SelectTrigger class="h-10 min-w-0 flex-1 sm:w-44" :aria-label="t('music.sort.label')">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem v-for="s in SORTS" :key="s" :value="s">{{ t(`music.sort.${s}`) }}</SelectItem>
            </SelectContent>
          </Select>
          <Popover v-model:open="filterOpen">
            <PopoverTrigger as-child>
              <Button variant="outline" class="h-10 shrink-0 gap-2" data-testid="library-filter">
                <ListFilter class="size-4" /> {{ t('music.filter') }}
              </Button>
            </PopoverTrigger>
            <PopoverContent align="end" class="w-[min(22rem,calc(100vw-1.5rem))] p-0">
              <div class="max-h-[60vh] space-y-3 overflow-y-auto p-3">
                <p v-if="!facetOptions.length" class="text-sm text-muted-foreground">{{ t('music.noMoreFilters') }}</p>
                <div v-for="g in facetOptions" :key="g.facet">
                  <p class="mb-1.5 text-xs font-medium tracking-wider text-muted-foreground uppercase">{{ facetName(g.facet) }}</p>
                  <div class="flex flex-wrap gap-1.5">
                    <button
                      v-for="v in g.values"
                      :key="v.tag"
                      type="button"
                      class="inline-flex h-8 max-w-full items-center gap-1.5 rounded-full border px-3 text-sm hover:border-primary/50 hover:bg-accent"
                      @click="addTag(v.tag)"
                    >
                      <Plus class="size-3 shrink-0 text-muted-foreground" />
                      <span class="min-w-0 truncate">{{ tagLabel(v.tag) }}</span>
                      <span class="shrink-0 tabular-nums text-muted-foreground">{{ v.count }}</span>
                    </button>
                  </div>
                </div>
              </div>
            </PopoverContent>
          </Popover>
        </div>
      </div>

      <div v-if="tags.length" class="flex flex-wrap items-center gap-1.5" data-testid="library-active-tags">
        <MusicTagChip v-for="tag in tags" :key="tag" :tag="tag" show-facet removable active @remove="removeTag" />
        <Button variant="ghost" size="sm" class="h-8 gap-1 text-muted-foreground" @click="clearAll">
          <X class="size-3.5" /> {{ t('music.clearFilters') }}
        </Button>
      </div>
    </section>

    <!-- Count + play the whole result -->
    <section class="flex flex-wrap items-center gap-x-3 gap-y-2">
      <span class="text-sm text-muted-foreground">
        {{ t('music.tracks', { n: count }, count) }}<template v-if="runtime"> · {{ runtime }}</template>
      </span>
      <MusicPlayButtons
        class="ml-auto"
        :load="() => listAllTracks(query).then(tracksFromRequests)"
        :context="{ label: contextLabel, to: route.fullPath }"
        :disabled="!count"
      />
    </section>

    <div v-if="loading" class="space-y-2">
      <div v-for="n in 8" :key="n" class="h-14 animate-pulse rounded-xl bg-muted" />
    </div>
    <template v-else>
      <TrackList
        v-if="tracks.length"
        :tracks="tracks"
        :requests="rows"
        show-tags
        hide-owner
        :context="{ label: contextLabel, to: route.fullPath }"
      />
      <div v-else class="flex flex-col items-center gap-3 rounded-xl border px-6 py-12 text-center">
        <p class="font-medium">{{ filtered ? t('music.noResults') : t('music.emptyLibrary') }}</p>
        <Button v-if="filtered" variant="outline" size="sm" @click="clearAll">{{ t('music.clearFilters') }}</Button>
        <NuxtLink v-else to="/dashboard/playground/music">
          <Button class="gap-2"><Plus class="size-4" /> {{ t('media.createFirstSong') }}</Button>
        </NuxtLink>
      </div>
      <div v-if="rows.length < count" class="flex justify-center">
        <Button variant="outline" class="gap-2" :disabled="loadingMore" @click="loadMore">
          <Loader2 v-if="loadingMore" class="size-4 animate-spin" />
          {{ t('music.loadMore', { n: rows.length, total: count }) }}
        </Button>
      </div>
    </template>
  </div>
</template>
