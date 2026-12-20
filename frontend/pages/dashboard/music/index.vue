<script setup lang="ts">
// Music home ("Listen"). The library at a glance: play everything, jump back
// in, albums and playlists, browse by the words that name the music (family,
// style, region, instrument, mood, meter), and what was added last. The other
// music pages hang off MusicNav: Library (every track, search + filters),
// Albums, Vocabulary (every tag), plus tag / album / track pages.

import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import {
  ChevronRight, Disc3, History, ListMusic, Loader2, LogIn, Music, Plus, Search, Sparkles, Tags,
} from 'lucide-vue-next'
import type { Collection, InferenceRequest } from '@/types'
import { useContentSharing } from '@/composables/useContentSharing'
import { useAuth } from '@/composables/useAuth'
import { useMusicLibrary, type MusicScope } from '@/composables/useMusicLibrary'
import { formatRuntime, recentlyPlayed, tracksFromRequests, type PlayerTrack } from '@/utils/player'
import type { FacetCounts } from '@/utils/musicTags'
import { orderFacets } from '@/utils/musicTags'

definePageMeta({ layout: 'app' })

const RECENT = 10
const CHIPS_PER_FACET = 12

const { t, te } = useI18n()
const { isAuthenticated } = useAuth()
const { listTracks, listAllTracks, facets, listAlbums } = useMusicLibrary()
const { missingCoverCount, generateMissingCovers } = useContentSharing()

const scope = computed<MusicScope>(() => (isAuthenticated.value ? 'mine' : 'all'))
const songs = ref<InferenceRequest[]>([])
const albums = ref<Collection[]>([])
const playlists = ref<Collection[]>([])
const counts = ref<FacetCounts | null>(null)
const recents = ref<PlayerTrack[]>([])
const loading = ref(true)
const query = ref('')

const tracks = computed(() => tracksFromRequests(songs.value))
const total = computed(() => counts.value?.total ?? 0)
const runtime = computed(() => formatRuntime(counts.value?.total_seconds))
const browseFacets = computed(() => {
  const f = counts.value?.facets ?? {}
  // `kind` only says rhythm vs style; worth a row only when both exist.
  return orderFacets(Object.keys(f)).filter((k) => k !== 'kind' || (f[k]?.length ?? 0) > 1)
})
const facetName = (f: string, plural = true) => {
  const key = `music.${plural ? 'facetsPlural' : 'facets'}.${f}`
  return te(key) ? t(key) : f
}

const loadSongs = async () => {
  const page = await listTracks({ scope: scope.value }, RECENT, 0)
  songs.value = page.results
}

const loadAll = () =>
  listAllTracks({ scope: scope.value }).then(tracksFromRequests)

const search = () => {
  const q = query.value.trim()
  navigateTo({ path: '/dashboard/music/library', query: q ? { q } : {} })
}

// --- cover art (made on the server after a song finishes) -------------------
const missingCovers = ref(0)
const makingCovers = ref(false)
let coverPoll: ReturnType<typeof setInterval> | null = null
let pollsLeft = 0
const stopCoverPoll = () => {
  if (coverPoll) clearInterval(coverPoll)
  coverPoll = null
  makingCovers.value = false
}
const watchForCovers = (polls = 30) => {
  pollsLeft = polls
  if (coverPoll) return
  coverPoll = setInterval(async () => {
    await loadSongs().catch(() => {})
    const waiting = songs.value.some((s) => s.is_owner && !s.cover_image_url)
    if (!waiting || --pollsLeft <= 0) {
      stopCoverPoll()
      missingCovers.value = await missingCoverCount().catch(() => 0)
    }
  }, 6000)
}
const makeCovers = async () => {
  makingCovers.value = true
  try {
    const res = await generateMissingCovers(25)
    missingCovers.value = res.missing
    if (res.queued > 0) watchForCovers()
    else makingCovers.value = false
  } catch {
    makingCovers.value = false
  }
}
onBeforeUnmount(stopCoverPoll)

onMounted(async () => {
  recents.value = recentlyPlayed().slice(0, 4)
  try {
    const [, f, cols] = await Promise.all([
      loadSongs(),
      facets({ scope: scope.value }).catch(() => null),
      isAuthenticated.value
        ? listAlbums(['album', 'playlist']).catch(() => [] as Collection[])
        : Promise.resolve([] as Collection[]),
    ])
    counts.value = f
    const music = (cols ?? []).filter((c) => (c.audio_count ?? 0) > 0)
    const byName = (a: Collection, b: Collection) => a.name.localeCompare(b.name)
    albums.value = music.filter((c) => c.kind === 'album').sort(byName)
    playlists.value = music.filter((c) => c.kind === 'playlist').sort(byName)
  } finally {
    loading.value = false
  }
  if (isAuthenticated.value) {
    missingCovers.value = await missingCoverCount().catch(() => 0)
    const fresh = songs.value.some(
      (s) => s.is_owner && !s.cover_image_url && Date.now() - new Date(s.created_on).getTime() < 5 * 60_000,
    )
    if (fresh) watchForCovers(15)
  }
})
</script>

<template>
  <div class="mx-auto w-full max-w-6xl space-y-8 px-3 py-6 sm:px-6">
    <div class="space-y-4">
      <DashboardPageHeader
        :title="t('media.musicTitle')"
        :description="isAuthenticated ? t('music.homeSubtitle') : t('media.musicSubtitlePublic')"
      >
        <NuxtLink v-if="isAuthenticated" to="/dashboard/playground/music">
          <Button class="gap-2"><Plus class="size-4" /> {{ t('media.createSong') }}</Button>
        </NuxtLink>
        <NuxtLink v-else to="/login">
          <Button class="gap-2"><LogIn class="size-4" /> {{ t('media.signInToCreate') }}</Button>
        </NuxtLink>
      </DashboardPageHeader>
      <MusicNav />
    </div>

    <!-- Search + play everything -->
    <section class="flex flex-col gap-3 sm:flex-row sm:items-center">
      <form v-if="isAuthenticated" class="relative min-w-0 flex-1" role="search" @submit.prevent="search">
        <Search class="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
        <Input
          v-model="query"
          type="search"
          class="h-10 pl-9"
          :placeholder="t('music.searchPlaceholder')"
          :aria-label="t('music.searchPlaceholder')"
          data-testid="music-search"
        />
      </form>
      <div class="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2" :class="isAuthenticated ? '' : 'flex-1'">
        <span v-if="total" class="text-sm text-muted-foreground">
          {{ t('music.tracks', { n: total }, total) }}<template v-if="runtime"> · {{ runtime }}</template>
        </span>
        <MusicPlayButtons
          :load="loadAll"
          :context="{ label: isAuthenticated ? t('music.yourLibrary') : t('media.musicFromClub'), to: isAuthenticated ? '/dashboard/music/library' : '/dashboard/music' }"
          :disabled="!total"
          class="ml-auto"
        />
      </div>
    </section>

    <div v-if="loading" class="space-y-3">
      <div class="h-40 animate-pulse rounded-xl bg-muted" />
      <div v-for="n in 4" :key="n" class="h-14 animate-pulse rounded-xl bg-muted" />
    </div>

    <template v-else>
      <!-- Empty library -->
      <section
        v-if="!total && !songs.length"
        class="flex flex-col items-center gap-3 rounded-xl border px-6 py-12 text-center"
        data-testid="music-empty"
      >
        <Music class="size-10 text-muted-foreground" />
        <p class="font-medium">{{ isAuthenticated ? t('music.emptyLibrary') : t('media.noPublicSongsYet') }}</p>
        <p v-if="isAuthenticated" class="max-w-md text-sm text-muted-foreground">{{ t('music.emptyLibraryHint') }}</p>
        <NuxtLink v-if="isAuthenticated" to="/dashboard/playground/music">
          <Button class="gap-2"><Plus class="size-4" /> {{ t('media.createFirstSong') }}</Button>
        </NuxtLink>
      </section>

      <!-- Jump back in (client-side recently played) -->
      <section v-if="recents.length">
        <h2 class="mb-3 flex items-center gap-2 text-lg font-semibold">
          <History class="size-5" /> {{ t('music.jumpBackIn') }}
        </h2>
        <TrackList :tracks="recents" :context="{ label: t('media.recentlyPlayed') }" />
      </section>

      <!-- Albums -->
      <section v-if="albums.length" data-testid="music-albums-shelf">
        <div class="mb-3 flex items-center justify-between gap-3">
          <h2 class="flex items-center gap-2 text-lg font-semibold">
            <Disc3 class="size-5" /> {{ t('music.albums') }}
          </h2>
          <NuxtLink to="/dashboard/music/albums" class="flex items-center gap-0.5 text-sm text-muted-foreground hover:text-foreground">
            {{ t('music.seeAll') }} <ChevronRight class="size-4" />
          </NuxtLink>
        </div>
        <div class="-mx-3 flex snap-x gap-3 overflow-x-auto px-3 pb-2 sm:mx-0 sm:px-0">
          <MusicAlbumCard v-for="a in albums" :key="a.id" :album="a" class="w-36 shrink-0 snap-start sm:w-44" />
        </div>
      </section>

      <!-- Playlists -->
      <section v-if="playlists.length">
        <div class="mb-3 flex items-center justify-between gap-3">
          <h2 class="flex items-center gap-2 text-lg font-semibold">
            <ListMusic class="size-5" /> {{ t('music.playlists') }}
          </h2>
          <NuxtLink to="/dashboard/music/albums#playlists" class="flex items-center gap-0.5 text-sm text-muted-foreground hover:text-foreground">
            {{ t('music.seeAll') }} <ChevronRight class="size-4" />
          </NuxtLink>
        </div>
        <div class="-mx-3 flex snap-x gap-3 overflow-x-auto px-3 pb-2 sm:mx-0 sm:px-0">
          <MusicAlbumCard v-for="p in playlists" :key="p.id" :album="p" class="w-36 shrink-0 snap-start sm:w-44" />
        </div>
      </section>

      <!-- Browse by facet -->
      <section v-if="browseFacets.length" data-testid="music-browse">
        <div class="mb-3 flex items-center justify-between gap-3">
          <h2 class="flex items-center gap-2 text-lg font-semibold">
            <Tags class="size-5" /> {{ t('music.browseBy') }}
          </h2>
          <NuxtLink to="/dashboard/music/tags" class="flex items-center gap-0.5 text-sm text-muted-foreground hover:text-foreground">
            {{ t('music.nav.vocabulary') }} <ChevronRight class="size-4" />
          </NuxtLink>
        </div>
        <div class="divide-y rounded-xl border">
          <div
            v-for="f in browseFacets"
            :key="f"
            class="flex flex-col gap-2 px-3 py-3 sm:flex-row sm:items-start sm:gap-4"
          >
            <NuxtLink
              :to="`/dashboard/music/tags#${f}`"
              class="w-28 shrink-0 pt-1 text-sm font-medium text-muted-foreground hover:text-foreground"
            >{{ facetName(f) }}</NuxtLink>
            <div class="-mx-3 flex min-w-0 flex-1 gap-1.5 overflow-x-auto px-3 pb-1 sm:mx-0 sm:flex-wrap sm:overflow-visible sm:px-0 sm:pb-0">
              <MusicTagChip
                v-for="v in (counts?.facets[f] ?? []).slice(0, CHIPS_PER_FACET)"
                :key="v.tag"
                :tag="v.tag"
                :count="v.count"
                class="shrink-0"
              />
              <NuxtLink
                v-if="(counts?.facets[f]?.length ?? 0) > CHIPS_PER_FACET"
                :to="`/dashboard/music/tags#${f}`"
                class="inline-flex h-8 shrink-0 items-center px-2 text-sm text-muted-foreground hover:text-foreground"
              >+{{ (counts?.facets[f]?.length ?? 0) - CHIPS_PER_FACET }}</NuxtLink>
            </div>
          </div>
        </div>
      </section>

      <!-- Recently added -->
      <section v-if="tracks.length">
        <div class="mb-3 flex items-center justify-between gap-3">
          <h2 class="flex items-center gap-2 text-lg font-semibold">
            <Music class="size-5" /> {{ isAuthenticated ? t('music.recentlyAdded') : t('media.musicFromClub') }}
          </h2>
          <NuxtLink
            v-if="isAuthenticated"
            to="/dashboard/music/library"
            class="flex items-center gap-0.5 text-sm text-muted-foreground hover:text-foreground"
          >
            {{ t('music.openLibrary') }} <ChevronRight class="size-4" />
          </NuxtLink>
        </div>

        <div
          v-if="missingCovers > 0 || makingCovers"
          class="mb-3 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-xl border bg-muted/40 px-3 py-2 text-sm"
          data-testid="missing-covers"
        >
          <span class="min-w-0 flex-1 text-muted-foreground">
            {{ makingCovers ? t('media.makingCovers') : t('media.missingCovers', { n: missingCovers }, missingCovers) }}
          </span>
          <Button size="sm" variant="outline" class="gap-1.5" :disabled="makingCovers" @click="makeCovers">
            <Loader2 v-if="makingCovers" class="size-4 animate-spin" />
            <Sparkles v-else class="size-4" />
            {{ t('media.makeCovers') }}
          </Button>
        </div>

        <TrackList
          :tracks="tracks"
          :requests="songs"
          show-tags
          :hide-owner="isAuthenticated"
          :context="{ label: t('music.recentlyAdded'), to: isAuthenticated ? '/dashboard/music/library' : undefined }"
        />
      </section>
    </template>
  </div>
</template>
