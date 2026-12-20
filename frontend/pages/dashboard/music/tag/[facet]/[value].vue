<script setup lang="ts">
// A tag's page, e.g. /dashboard/music/tag/family/afro-cuban: what the word
// means in this library (how many tracks, how long), play everything with it,
// and its neighbourhood: the other words on those tracks ("styles in
// Afro-Cuban", "instruments used"), each of which narrows the page further
// (?and=instrument:congas, repeatable).

import { computed, ref, watch } from 'vue'
import { ArrowLeft, ArrowUpRight, Library, Loader2 } from 'lucide-vue-next'
import type { InferenceRequest } from '@/types'
import { useMusicLibrary, type MusicScope } from '@/composables/useMusicLibrary'
import { formatRuntime, tracksFromRequests } from '@/utils/player'
import {
  joinTag, normalizeTag, orderFacets, splitTag, tagLabel, tagPath, type FacetCounts,
} from '@/utils/musicTags'

definePageMeta({ layout: 'app' })

const PAGE = 50
const { t, te } = useI18n()
const route = useRoute()
const { isAuthenticated } = useAuth()
const { listTracks, listAllTracks, facets } = useMusicLibrary()

const scope = computed<MusicScope>(() => (isAuthenticated.value ? 'mine' : 'all'))
const tag = computed(() =>
  normalizeTag(joinTag(String(route.params.facet), String(route.params.value)))
  ?? joinTag(String(route.params.facet), String(route.params.value)),
)
const extra = computed(() => {
  const raw = route.query.and
  const list = (Array.isArray(raw) ? raw : raw != null ? [raw] : []).map(String)
  return [...new Set(list.map((x) => normalizeTag(x)).filter((x): x is string => !!x && x !== tag.value))]
})
const selected = computed(() => [tag.value, ...extra.value])
const facet = computed(() => splitTag(tag.value).facet)
const facetName = (f: string, plural = false) => {
  const key = `music.${plural ? 'facetsPlural' : 'facets'}.${f}`
  return te(key) ? t(key) : f
}
const title = computed(() => tagLabel(tag.value))
const contextLabel = computed(() => selected.value.map((x) => tagLabel(x)).join(' + '))

const rows = ref<InferenceRequest[]>([])
const count = ref(0)
const counts = ref<FacetCounts | null>(null)
const loading = ref(true)
const loadingMore = ref(false)

const tracks = computed(() => tracksFromRequests(rows.value))
const runtime = computed(() => formatRuntime(counts.value?.total_seconds))
const query = computed(() => ({ tags: selected.value, scope: scope.value }))
const neighbours = computed(() => {
  const f = counts.value?.facets ?? {}
  return orderFacets(Object.keys(f))
    .filter((k) => k !== 'kind')
    .map((k) => ({ facet: k, values: (f[k] ?? []).filter((v) => !selected.value.includes(v.tag)) }))
    .filter((g) => g.values.length)
})

const refineTo = (other: string) => ({ path: route.path, query: { and: [...extra.value, other] } })
const without = (other: string) => {
  const rest = extra.value.filter((x) => x !== other)
  return { path: route.path, query: rest.length ? { and: rest } : {} }
}

const load = async () => {
  loading.value = true
  try {
    const [page, f] = await Promise.all([
      listTracks(query.value, PAGE, 0),
      facets({ tags: selected.value, scope: scope.value }).catch(() => null),
    ])
    rows.value = page.results
    count.value = page.count
    counts.value = f
  } catch {
    rows.value = []
    count.value = 0
  } finally {
    loading.value = false
  }
}
const loadMore = async () => {
  loadingMore.value = true
  try {
    const page = await listTracks(query.value, PAGE, rows.value.length)
    rows.value = [...rows.value, ...page.results]
  } finally {
    loadingMore.value = false
  }
}

watch(() => route.fullPath, load, { immediate: true })
useHead(() => ({ title: `${title.value} · ${t('media.musicTitle')}` }))
</script>

<template>
  <div class="mx-auto w-full max-w-5xl space-y-6 px-3 py-6 sm:px-6">
    <NuxtLink to="/dashboard/music/tags" class="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
      <ArrowLeft class="size-4" /> {{ t('music.nav.vocabulary') }}
    </NuxtLink>

    <header class="space-y-3" data-testid="tag-header">
      <p class="text-xs font-medium tracking-wider text-muted-foreground uppercase">{{ facetName(facet) }}</p>
      <h1 class="text-3xl font-bold tracking-tight break-words sm:text-4xl">{{ title }}</h1>
      <div v-if="extra.length" class="flex flex-wrap items-center gap-1.5">
        <span class="text-sm text-muted-foreground">{{ t('music.tag.with') }}</span>
        <MusicTagChip
          v-for="x in extra"
          :key="x"
          :tag="x"
          :to="false"
          show-facet
          removable
          active
          @remove="navigateTo(without(x))"
        />
      </div>
      <p class="font-mono text-xs break-all text-muted-foreground">{{ selected.join(' + ') }}</p>
      <div class="flex flex-wrap items-center gap-x-3 gap-y-2">
        <span class="text-sm text-muted-foreground">
          {{ t('music.tracks', { n: count }, count) }}<template v-if="runtime"> · {{ runtime }}</template>
        </span>
        <MusicPlayButtons
          :load="() => listAllTracks(query).then(tracksFromRequests)"
          :context="{ label: contextLabel, to: route.fullPath }"
          :disabled="!count"
        />
        <NuxtLink
          v-if="isAuthenticated"
          :to="{ path: '/dashboard/music/library', query: { tag: selected } }"
          class="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground"
        >
          <Library class="size-4" /> {{ t('music.tag.openInLibrary') }}
        </NuxtLink>
      </div>
    </header>

    <!-- The neighbourhood: other words on these tracks -->
    <section v-if="neighbours.length" class="space-y-3" data-testid="tag-neighbours">
      <div>
        <h2 class="text-lg font-semibold">{{ t('music.tag.narrowDown') }}</h2>
        <p class="text-sm text-muted-foreground">{{ t('music.tag.narrowHint', { name: contextLabel }) }}</p>
      </div>
      <div class="divide-y rounded-xl border">
        <div v-for="g in neighbours" :key="g.facet" class="flex flex-col gap-2 px-3 py-3 sm:flex-row sm:items-start sm:gap-4">
          <p class="w-28 shrink-0 pt-1 text-sm font-medium text-muted-foreground">{{ facetName(g.facet, true) }}</p>
          <div class="-mx-3 flex min-w-0 flex-1 gap-1.5 overflow-x-auto px-3 pb-1 sm:mx-0 sm:flex-wrap sm:overflow-visible sm:px-0 sm:pb-0">
            <div v-for="v in g.values" :key="v.tag" class="flex max-w-full shrink-0 items-center">
              <MusicTagChip :tag="v.tag" :count="v.count" :to="refineTo(v.tag)" class="rounded-r-none" />
              <NuxtLink
                :to="tagPath(v.tag)"
                class="inline-flex h-8 shrink-0 items-center rounded-r-full border border-l-0 px-2 text-xs text-muted-foreground hover:bg-accent hover:text-foreground"
                :title="t('music.tag.openTag', { name: tagLabel(v.tag) })"
                :aria-label="t('music.tag.openTag', { name: tagLabel(v.tag) })"
              ><ArrowUpRight class="size-3.5" /></NuxtLink>
            </div>
          </div>
        </div>
      </div>
    </section>

    <section class="space-y-3">
      <div v-if="loading" class="space-y-2">
        <div v-for="n in 6" :key="n" class="h-14 animate-pulse rounded-xl bg-muted" />
      </div>
      <template v-else>
        <TrackList
          v-if="tracks.length"
          :tracks="tracks"
          :requests="rows"
          show-tags
          :hide-owner="isAuthenticated"
          :context="{ label: contextLabel, to: route.fullPath }"
        />
        <div v-else class="rounded-xl border px-6 py-12 text-center text-muted-foreground">
          {{ t('music.tag.empty') }}
        </div>
        <div v-if="rows.length < count" class="flex justify-center">
          <Button variant="outline" class="gap-2" :disabled="loadingMore" @click="loadMore">
            <Loader2 v-if="loadingMore" class="size-4 animate-spin" />
            {{ t('music.loadMore', { n: rows.length, total: count }) }}
          </Button>
        </div>
      </template>
    </section>
  </div>
</template>
