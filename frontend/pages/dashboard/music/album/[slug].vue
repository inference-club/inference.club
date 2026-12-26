<script setup lang="ts">
// One album or playlist: cover, name, description, the words its tracks share,
// play / shuffle and the track list in the owner's order. Reordering, sharing
// and deleting stay on the collection manager (linked as "Manage").

import { computed, onMounted, ref } from 'vue'
import { ArrowLeft, Disc3, Loader2, Music, Settings2 } from 'lucide-vue-next'
import { toast } from 'vue-sonner'
import type { Collection, CollectionKind } from '@/types'
import { useMusicLibrary } from '@/composables/useMusicLibrary'
import { formatRuntime, tracksFromRequests } from '@/utils/player'
import { orderFacets, splitTag } from '@/utils/musicTags'

definePageMeta({ layout: 'app', requireAuth: true, gateTitleKey: 'dashboard.items.music' })

const { t } = useI18n()
const route = useRoute()
const { getAlbum, updateAlbum } = useMusicLibrary()

const slug = computed(() => String(route.params.slug))
const album = ref<Collection | null>(null)
const loading = ref(true)
const notFound = ref(false)
const saving = ref(false)

const songs = computed(() => (album.value?.items ?? []).filter((r) => r.inference_type === 'MUSIC'))
const tracks = computed(() => tracksFromRequests(songs.value))
const runtime = computed(() => formatRuntime(tracks.value.reduce((s, x) => s + (x.duration ?? 0), 0)))
const context = computed(() => (album.value ? { label: album.value.name, to: route.fullPath } : null))

// The words most of this album's tracks share, most common first (at most 8).
const sharedTags = computed(() => {
  const n = new Map<string, number>()
  for (const s of songs.value) for (const tag of new Set(s.tags ?? [])) n.set(tag, (n.get(tag) ?? 0) + 1)
  const facets = orderFacets([...new Set([...n.keys()].map((x) => splitTag(x).facet))])
  return [...n.entries()]
    .filter(([tag]) => splitTag(tag).facet !== 'kind')
    .sort((a, b) => b[1] - a[1] || facets.indexOf(splitTag(a[0]).facet) - facets.indexOf(splitTag(b[0]).facet))
    .slice(0, 8)
})

const setKind = async (kind: CollectionKind) => {
  if (!album.value || saving.value) return
  saving.value = true
  try {
    const updated = await updateAlbum(slug.value, { kind })
    album.value = { ...album.value, kind: updated.kind }
  } catch {
    toast.error(t('music.loadFailed'))
  } finally {
    saving.value = false
  }
}

onMounted(async () => {
  try {
    album.value = await getAlbum(slug.value)
  } catch {
    notFound.value = true
  } finally {
    loading.value = false
  }
})
</script>

<template>
  <div class="mx-auto w-full max-w-5xl space-y-6 px-3 py-6 sm:px-6">
    <NuxtLink to="/dashboard/music/albums" class="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
      <ArrowLeft class="size-4" /> {{ t('music.nav.albums') }}
    </NuxtLink>

    <div v-if="loading" class="flex flex-col gap-6 sm:flex-row">
      <div class="aspect-square w-48 animate-pulse rounded-xl bg-muted sm:w-56" />
      <div class="flex-1 space-y-3"><div class="h-8 w-2/3 animate-pulse rounded bg-muted" /><div class="h-4 w-1/2 animate-pulse rounded bg-muted" /></div>
    </div>

    <div v-else-if="notFound || !album" class="rounded-xl border px-6 py-12 text-center text-muted-foreground">
      {{ t('media.collectionNotFound') }}
    </div>

    <template v-else>
      <header class="flex flex-col gap-5 sm:flex-row sm:items-end" data-testid="album-header">
        <div class="aspect-square w-44 shrink-0 overflow-hidden rounded-xl border bg-muted shadow-sm sm:w-56">
          <img v-if="album.cover_image_url" :src="thumb(album.cover_image_url, 640)" :alt="album.name" class="size-full object-cover" />
          <div v-else class="flex size-full items-center justify-center"><Disc3 class="size-12 text-muted-foreground" /></div>
        </div>
        <div class="min-w-0 flex-1 space-y-2">
          <p class="text-xs font-medium tracking-wider text-muted-foreground uppercase">{{ t(`music.kind.${album.kind || 'collection'}`) }}</p>
          <h1 class="text-2xl font-bold tracking-tight break-words sm:text-4xl">{{ album.name }}</h1>
          <p v-if="album.description" class="max-w-2xl text-sm text-muted-foreground">{{ album.description }}</p>
          <p class="text-sm text-muted-foreground">
            {{ album.github_login || album.owner }} · {{ t('music.tracks', { n: tracks.length }, tracks.length) }}<template v-if="runtime"> · {{ runtime }}</template>
          </p>
        </div>
      </header>

      <div v-if="sharedTags.length" class="flex flex-wrap gap-1.5" data-testid="album-tags">
        <MusicTagChip v-for="[tag, n] in sharedTags" :key="tag" :tag="tag" :count="n" />
      </div>

      <div class="flex flex-wrap items-center gap-2">
        <MusicPlayButtons :load="async () => tracks" :context="context" :disabled="!tracks.length" />
        <div v-if="album.is_owner" class="ml-auto flex flex-wrap items-center gap-2">
          <Select :model-value="album.kind || 'collection'" :disabled="saving" @update:model-value="(v) => setKind(v as CollectionKind)">
            <SelectTrigger class="h-9 w-36" :aria-label="t('music.kindLabel')">
              <Loader2 v-if="saving" class="size-4 animate-spin" />
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem v-for="k in ['album', 'playlist', 'collection']" :key="k" :value="k">{{ t(`music.kind.${k}`) }}</SelectItem>
            </SelectContent>
          </Select>
          <NuxtLink :to="`/dashboard/inference/collections/${album.slug}`">
            <Button variant="outline" size="sm" class="h-9 gap-1.5"><Settings2 class="size-4" /> {{ t('music.manage') }}</Button>
          </NuxtLink>
        </div>
      </div>

      <TrackList
        v-if="tracks.length"
        :tracks="tracks"
        :requests="songs"
        show-tags
        :hide-owner="album.is_owner"
        :context="context"
      />
      <div v-else class="flex flex-col items-center gap-2 rounded-xl border px-6 py-12 text-center text-muted-foreground">
        <Music class="size-8" />
        <p>{{ t('music.albumEmpty') }}</p>
      </div>
    </template>
  </div>
</template>
