<script setup lang="ts">
// A song's page, built to teach the vocabulary: what it is called (title and
// tags), the words that made it (the prompt, tempo, key), and its neighbours
// (more of the same style, family, instruments, meter). "Make more like this"
// opens the music playground with the prompt and tags filled in; "Play" starts
// a radio of this track followed by its neighbours.

import { computed, ref, watch } from 'vue'
import {
  ArrowLeft, Check, ChevronRight, Copy, ListEnd, ListPlus, Music, Pause, Pencil, Play, Wand2,
} from 'lucide-vue-next'
import { toast } from 'vue-sonner'
import type { InferenceRequest } from '@/types'
import { useMusicLibrary, type MusicScope } from '@/composables/useMusicLibrary'
import { usePlaygroundPrefill } from '@/composables/usePlaygroundPrefill'
import { usePlayerStore } from '@/stores/player'
import { formatTrackTime, trackFromRequest, tracksFromRequests } from '@/utils/player'
import {
  NEIGHBOUR_FACETS, groupTags, splitTag, tagLabel, tagPath,
} from '@/utils/musicTags'

definePageMeta({ layout: 'app' })

const NEIGHBOURS_PER_ROW = 5
const MAX_ROWS = 4

const { t, te } = useI18n()
const route = useRoute()
const { getTrack, listTracks } = useMusicLibrary()
const prefill = usePlaygroundPrefill()
const player = usePlayerStore()

const song = ref<InferenceRequest | null>(null)
const loading = ref(true)
const notFound = ref(false)
const editing = ref(false)
const copied = ref(false)
const showAddToPlaylist = ref(false)
const neighbours = ref<Array<{ tag: string; facet: string; rows: InferenceRequest[]; count: number }>>([])

const payload = computed(() => (song.value?.payload ?? {}) as Record<string, unknown>)
const prompt = computed(() => String(payload.value.prompt ?? ''))
const lyrics = computed(() => String(payload.value.lyrics ?? '').trim())
const track = computed(() => (song.value ? trackFromRequest(song.value) : null))
const title = computed(() => song.value?.title || prompt.value.slice(0, 80) || t('music.untitled'))
const tagGroups = computed(() => groupTags(song.value?.tags ?? []))
const kindTag = computed(() => (song.value?.tags ?? []).find((x) => splitTag(x).facet === 'kind'))
const isCurrent = computed(() => !!track.value && player.current?.id === track.value.id)
const scope = computed<MusicScope>(() => (song.value?.is_owner ? 'mine' : 'all'))
const facetName = (f: string) => (te(`music.facets.${f}`) ? t(`music.facets.${f}`) : f)

const details = computed(() => {
  const p = payload.value
  const rows: Array<[string, string]> = []
  if (song.value?.bpm) rows.push([t('music.track.bpm'), String(song.value.bpm)])
  if (p.key_scale) rows.push([t('music.track.key'), String(p.key_scale)])
  if (song.value?.audio_seconds) rows.push([t('music.track.length'), formatTrackTime(song.value.audio_seconds)])
  if (song.value?.model_name) rows.push([t('music.track.model'), song.value.model_name])
  if (p.seed != null) rows.push([t('music.track.seed'), String(p.seed)])
  if (p.inference_steps != null) rows.push([t('music.track.steps'), String(p.inference_steps)])
  if (p.guidance_scale != null) rows.push([t('music.track.guidance'), String(p.guidance_scale)])
  if (song.value?.created_on) rows.push([t('music.track.made'), new Date(song.value.created_on).toLocaleDateString()])
  return rows
})

const neighbourTitle = (facet: string, tag: string) => {
  const key = `music.track.neighbours.${facet}`
  const name = tagLabel(tag)
  return te(key) ? t(key, { name }) : `${facetName(facet)}: ${name}`
}

// One row per most-telling tag (style first, then family, instruments, …).
const loadNeighbours = async () => {
  const s = song.value
  if (!s) return
  const picks: string[] = []
  for (const f of NEIGHBOUR_FACETS) {
    for (const tag of s.tags ?? []) {
      if (splitTag(tag).facet === f && picks.length < MAX_ROWS) picks.push(tag)
    }
  }
  const rows = await Promise.all(picks.map(async (tag) => {
    try {
      const page = await listTracks({ tags: [tag], scope: scope.value }, NEIGHBOURS_PER_ROW + 1, 0)
      return {
        tag,
        facet: splitTag(tag).facet,
        rows: page.results.filter((r) => String(r.id) !== String(s.id)).slice(0, NEIGHBOURS_PER_ROW),
        count: Math.max(0, page.count - 1),
      }
    } catch {
      return { tag, facet: splitTag(tag).facet, rows: [], count: 0 }
    }
  }))
  neighbours.value = rows.filter((r) => r.rows.length)
}

const load = async () => {
  loading.value = true
  notFound.value = false
  editing.value = false
  neighbours.value = []
  try {
    const s = await getTrack(String(route.params.id))
    if (s.inference_type !== 'MUSIC') throw new Error('not music')
    song.value = s
    loadNeighbours()
  } catch {
    notFound.value = true
    song.value = null
  } finally {
    loading.value = false
  }
}
watch(() => route.params.id, load, { immediate: true })

// Play = this track, then its neighbours (a small radio).
const play = () => {
  if (!track.value) return
  if (isCurrent.value) return player.toggle()
  const seen = new Set([track.value.id])
  const rest = tracksFromRequests(neighbours.value.flatMap((n) => n.rows)).filter((x) => {
    if (seen.has(x.id)) return false
    seen.add(x.id)
    return true
  })
  player.playQueue([track.value, ...rest], 0, {
    shuffle: false,
    context: { label: t('music.track.radio', { name: title.value }), to: route.fullPath },
  })
}
const playNext = () => {
  if (!track.value) return
  player.playNext(track.value)
  toast.success(t('music.track.queuedNext'))
}

const copyPrompt = async () => {
  try {
    await navigator.clipboard.writeText(prompt.value)
    copied.value = true
    setTimeout(() => (copied.value = false), 1500)
  } catch {
    /* clipboard blocked */
  }
}

const makeMore = () => {
  if (!song.value) return
  prefill.set('MUSIC', {
    ...payload.value,
    model: song.value.model_name,
    title: song.value.title || '',
    tags: song.value.tags ?? [],
    // A fresh take, not a copy: let the seed roll.
    use_random_seed: true,
  })
  navigateTo('/dashboard/playground/music')
}

const onTagsSaved = (tags: string[]) => {
  if (song.value) song.value = { ...song.value, tags }
  editing.value = false
  loadNeighbours()
}

useHead(() => ({ title: `${title.value} · ${t('media.musicTitle')}` }))
</script>

<template>
  <div class="mx-auto w-full max-w-5xl space-y-8 px-3 py-6 sm:px-6">
    <NuxtLink to="/dashboard/music" class="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
      <ArrowLeft class="size-4" /> {{ t('media.musicTitle') }}
    </NuxtLink>

    <div v-if="loading" class="flex flex-col gap-6 sm:flex-row">
      <div class="aspect-square w-full max-w-xs animate-pulse rounded-xl bg-muted" />
      <div class="flex-1 space-y-3"><div class="h-9 w-2/3 animate-pulse rounded bg-muted" /><div class="h-24 animate-pulse rounded bg-muted" /></div>
    </div>

    <div v-else-if="notFound || !song" class="rounded-xl border px-6 py-12 text-center text-muted-foreground">
      {{ t('music.track.notFound') }}
    </div>

    <template v-else>
      <!-- Identity -->
      <header class="grid gap-6 sm:grid-cols-[minmax(0,16rem)_minmax(0,1fr)] sm:items-end" data-testid="track-header">
        <div class="mx-auto aspect-square w-full max-w-[16rem] overflow-hidden rounded-xl border bg-muted shadow-sm sm:mx-0">
          <img v-if="song.cover_image_url" :src="thumb(song.cover_image_url, 640)" :alt="title" class="size-full object-cover" />
          <div v-else class="flex size-full items-center justify-center"><Music class="size-12 text-muted-foreground" /></div>
        </div>
        <div class="min-w-0 space-y-3">
          <p class="text-xs font-medium tracking-wider text-muted-foreground uppercase">
            {{ kindTag ? tagLabel(kindTag) : t('music.track.song') }}
          </p>
          <h1 class="text-3xl font-bold tracking-tight break-words sm:text-4xl">{{ title }}</h1>
          <p class="text-sm text-muted-foreground">
            {{ song.github_login || song.owner }}
            <template v-if="song.audio_seconds"> · {{ formatTrackTime(song.audio_seconds) }}</template>
            <template v-if="song.bpm"> · {{ t('music.bpm', { n: song.bpm }) }}</template>
            <template v-if="payload.key_scale"> · {{ payload.key_scale }}</template>
          </p>
          <div class="flex flex-wrap items-center gap-2">
            <Button class="gap-2 rounded-full" :disabled="!track" data-testid="track-play" @click="play">
              <Pause v-if="isCurrent && player.playing" class="size-4" />
              <Play v-else class="size-4" />
              {{ isCurrent && player.playing ? t('player.pause') : t('player.play') }}
            </Button>
            <Button variant="outline" class="gap-2 rounded-full" data-testid="make-more" @click="makeMore">
              <Wand2 class="size-4" /> {{ t('music.track.makeMore') }}
            </Button>
            <Button variant="ghost" size="icon" class="size-9" :disabled="!track" :title="t('music.track.playNext')" :aria-label="t('music.track.playNext')" @click="playNext">
              <ListEnd class="size-4" />
            </Button>
            <Button variant="ghost" size="icon" class="size-9" :title="t('music.track.addToPlaylist')" :aria-label="t('music.track.addToPlaylist')" @click="showAddToPlaylist = true">
              <ListPlus class="size-4" />
            </Button>
            <RequestQuickActions :request="song" />
            <SongRowMenu :request="song" />
          </div>
        </div>
      </header>

      <div class="grid gap-8 lg:grid-cols-[minmax(0,1fr)_18rem]">
        <div class="min-w-0 space-y-8">
          <!-- What it's called -->
          <section class="space-y-3" data-testid="track-tags">
            <div class="flex items-center justify-between gap-3">
              <h2 class="text-lg font-semibold">{{ t('music.track.whatItsCalled') }}</h2>
              <Button v-if="song.is_owner && !editing" variant="ghost" size="sm" class="gap-1.5" data-testid="edit-tags" @click="editing = true">
                <Pencil class="size-3.5" /> {{ t('music.track.editTags') }}
              </Button>
            </div>
            <MusicTagEditor
              v-if="editing"
              :request-id="song.id"
              :tags="song.tags ?? []"
              @saved="onTagsSaved"
              @cancel="editing = false"
            />
            <template v-else>
              <dl v-if="tagGroups.length" class="divide-y rounded-xl border">
                <div v-for="g in tagGroups" :key="g.facet" class="flex items-start gap-3 px-3 py-2 sm:gap-4">
                  <dt class="w-20 shrink-0 pt-1.5 text-sm text-muted-foreground sm:w-24">{{ facetName(g.facet) }}</dt>
                  <dd class="flex min-w-0 flex-wrap gap-1.5">
                    <MusicTagChip v-for="tag in g.tags" :key="tag" :tag="tag" />
                  </dd>
                </div>
              </dl>
              <p v-else class="rounded-xl border px-3 py-4 text-sm text-muted-foreground">
                {{ song.is_owner ? t('music.track.noTagsOwner') : t('music.track.noTags') }}
              </p>
            </template>
          </section>

          <!-- The words that made it -->
          <section class="space-y-3">
            <div class="flex items-center justify-between gap-3">
              <h2 class="text-lg font-semibold">{{ t('music.track.words') }}</h2>
              <Button v-if="prompt" variant="ghost" size="sm" class="gap-1.5" @click="copyPrompt">
                <Check v-if="copied" class="size-3.5" />
                <Copy v-else class="size-3.5" />
                {{ copied ? t('music.track.copied') : t('music.track.copyPrompt') }}
              </Button>
            </div>
            <blockquote class="rounded-xl border-l-4 border-primary/60 bg-muted/40 px-4 py-3 text-base leading-relaxed break-words" data-testid="track-prompt">
              {{ prompt || '—' }}
            </blockquote>
            <details v-if="lyrics" class="rounded-xl border px-4 py-3">
              <summary class="cursor-pointer text-sm font-medium">{{ t('music.track.lyrics') }}</summary>
              <pre class="mt-2 font-mono text-sm whitespace-pre-wrap break-words text-muted-foreground">{{ lyrics }}</pre>
            </details>
            <p v-else class="text-xs text-muted-foreground">{{ t('music.track.instrumental') }}</p>
          </section>
        </div>

        <!-- Details -->
        <aside class="space-y-3">
          <h2 class="text-lg font-semibold">{{ t('music.track.details') }}</h2>
          <dl class="divide-y rounded-xl border text-sm">
            <div v-for="[k, v] in details" :key="k" class="flex items-center justify-between gap-3 px-3 py-2">
              <dt class="shrink-0 text-muted-foreground">{{ k }}</dt>
              <dd class="min-w-0 truncate text-right font-mono text-xs" :title="v">{{ v }}</dd>
            </div>
          </dl>
        </aside>
      </div>

      <!-- Neighbours -->
      <section class="space-y-5" data-testid="track-neighbours">
        <h2 class="text-lg font-semibold">{{ t('music.track.neighboursTitle') }}</h2>
        <p v-if="!neighbours.length" class="text-sm text-muted-foreground">{{ t('music.track.noNeighbours') }}</p>
        <div v-for="n in neighbours" :key="n.tag" class="space-y-2">
          <div class="flex items-center justify-between gap-3">
            <h3 class="min-w-0 truncate text-sm font-medium">{{ neighbourTitle(n.facet, n.tag) }}</h3>
            <NuxtLink :to="tagPath(n.tag)" class="flex shrink-0 items-center gap-0.5 text-sm text-muted-foreground hover:text-foreground">
              {{ t('music.seeAllN', { n: n.count }) }} <ChevronRight class="size-4" />
            </NuxtLink>
          </div>
          <TrackList
            :tracks="tracksFromRequests(n.rows)"
            :requests="n.rows"
            show-tags
            :hide-owner="song.is_owner"
            :context="{ label: neighbourTitle(n.facet, n.tag), to: tagPath(n.tag) }"
          />
        </div>
      </section>
    </template>

    <AddToCollectionDialog v-if="song" v-model:open="showAddToPlaylist" :request="song" />
  </div>
</template>
