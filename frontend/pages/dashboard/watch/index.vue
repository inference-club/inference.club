<script setup lang="ts">
// Videos home — the YouTube-ish counterpart to /dashboard/music: your video
// playlists (collections containing videos) and a responsive thumbnail grid
// of your generated videos. No persistent player; cards open /dashboard/watch/:id.

import { computed, onMounted, ref } from 'vue'
import { ChevronRight, Clapperboard, Film, Infinity as InfinityIcon, ListVideo, Plus, LogIn } from 'lucide-vue-next'
import type { Collection, InferenceRequest } from '@/types'
import { useInferenceRequest } from '@/composables/useInferenceRequest'
import { useContentSharing } from '@/composables/useContentSharing'
import { useAuth } from '@/composables/useAuth'
import { endlessClock, useEndlessList } from '@/composables/useEndless'

definePageMeta({ layout: 'app' })

const { t } = useI18n()
const { listInferenceRequests, listAllInferenceRequests } = useInferenceRequest()
const { listCollections } = useContentSharing()
const { isAuthenticated } = useAuth()

const videos = ref<InferenceRequest[]>([])
const videoCount = ref(0)
const playlists = ref<Collection[]>([])
const loading = ref(true)

// Endless runs live on their own pages; surface them here too (finished
// films first) so "where are my videos" has one answer.
const endless = useEndlessList()
const endlessRuns = computed(() =>
  [...endless.runs.value]
    .filter((r) => r.cover_url || r.film_url || r.scenes_done)
    .sort((a, b) => Number(!!b.film_url) - Number(!!a.film_url))
    .slice(0, 12),
)

onMounted(async () => {
  if (isAuthenticated.value) void endless.load()
  try {
    if (isAuthenticated.value) {
      // Signed-in: your own videos + your video playlists.
      const [videosRes, cols] = await Promise.all([
        listInferenceRequests(50, 0, { type: 'VIDEO' }),
        listCollections().catch(() => [] as Collection[]),
      ])
      videos.value = (videosRes?.results ?? []).filter(
        (r: InferenceRequest) => r.video_url,
      )
      videoCount.value = videosRes?.count ?? videos.value.length
      playlists.value = (cols ?? []).filter((c) => (c.video_count ?? 0) > 0)
    } else {
      // Logged-out: the public network feed (PUBLIC only, server-enforced),
      // most-starred first — a showcase of what the club is making.
      const videosRes = await listAllInferenceRequests(50, 0, {
        type: 'VIDEO',
        sort: 'popular',
      })
      videos.value = (videosRes?.results ?? []).filter(
        (r: InferenceRequest) => r.video_url,
      )
      videoCount.value = videosRes?.count ?? videos.value.length
    }
  } finally {
    loading.value = false
  }
})

useHead({ title: 'Videos' })
</script>

<template>
  <div class="mx-auto w-full max-w-6xl px-3 sm:px-6 py-6">
    <div class="mb-4 flex flex-wrap items-center justify-between gap-x-3 gap-y-2 sm:mb-6">
      <div class="min-w-0">
        <h1 class="text-2xl font-bold">{{ t('media.videosTitle') }}</h1>
        <p class="text-sm text-muted-foreground">
          {{ isAuthenticated ? t('media.videosSubtitle') : t('media.videosSubtitlePublic') }}
        </p>
      </div>
      <div v-if="isAuthenticated" class="flex flex-wrap items-center gap-2">
        <Button class="gap-2" as-child>
          <NuxtLink to="/dashboard/playground/videos">
            <Plus class="size-4" /> {{ t('media.createVideo') }}
          </NuxtLink>
        </Button>
        <Button variant="outline" class="gap-2" as-child>
          <NuxtLink to="/dashboard/endless">
            <InfinityIcon class="size-4" /> {{ t('endless.title') }}
          </NuxtLink>
        </Button>
      </div>
      <NuxtLink v-else to="/login">
        <Button class="gap-2">
          <LogIn class="size-4" /> {{ t('media.signInToCreate') }}
        </Button>
      </NuxtLink>
    </div>

    <div v-if="loading" class="grid grid-cols-2 gap-x-2 gap-y-4 sm:gap-x-4 sm:gap-y-6 lg:grid-cols-3">
      <div v-for="i in 6" :key="i">
        <div class="aspect-video animate-pulse rounded-xl bg-muted" />
        <div class="mt-2 h-4 w-3/4 animate-pulse rounded bg-muted" />
      </div>
    </div>

    <template v-else>
      <!-- Endless films and runs: a sideways shelf, finished films first -->
      <section v-if="endlessRuns.length" class="mb-6 sm:mb-8" data-testid="watch-endless-shelf">
        <div class="mb-2 flex items-center justify-between gap-2 sm:mb-3">
          <h2 class="flex min-w-0 items-center gap-2 text-lg font-semibold">
            <InfinityIcon class="size-5 shrink-0" /> <span class="truncate">{{ t('media.endlessShelf') }}</span>
          </h2>
          <NuxtLink to="/dashboard/endless" class="inline-flex shrink-0 items-center gap-0.5 text-sm text-muted-foreground hover:text-foreground">
            {{ t('media.allRuns') }} <ChevronRight class="size-4" />
          </NuxtLink>
        </div>
        <div class="-mx-3 flex snap-x gap-2 overflow-x-auto px-3 pb-1 sm:mx-0 sm:gap-4 sm:px-0">
          <NuxtLink
            v-for="r in endlessRuns"
            :key="r.id"
            :to="`/dashboard/endless/${r.id}`"
            class="group w-40 shrink-0 snap-start sm:w-56"
            :data-testid="`watch-endless-${r.id}`"
          >
            <div class="relative aspect-video overflow-hidden rounded-xl border bg-muted">
              <img v-if="r.cover_url" :src="thumb(r.cover_url, 640)" alt="" class="size-full object-cover transition-transform group-hover:scale-[1.03]" loading="lazy">
              <div v-else class="flex size-full items-center justify-center"><InfinityIcon class="size-6 text-muted-foreground" /></div>
              <span
                v-if="r.film_url"
                class="absolute left-1.5 top-1.5 inline-flex items-center gap-1 rounded-full bg-primary px-1.5 py-0.5 text-2xs font-medium text-primary-foreground shadow"
              >
                <Film class="size-3" /> {{ t('endless.card.fullFilm') }}
              </span>
              <span class="absolute bottom-1.5 right-1.5 rounded bg-black/70 px-1.5 py-0.5 font-mono text-2xs tabular-nums text-white">
                {{ endlessClock(r.seconds) }}
              </span>
            </div>
            <p class="mt-1.5 truncate text-sm font-medium">{{ r.title || t('endless.untitled') }}</p>
            <p class="truncate text-xs text-muted-foreground">
              {{ r.film_url ? t('media.endlessFilmReady', { n: r.scenes_done }) : t('endless.card.scenes', { done: r.scenes_done, total: r.target_scenes }) }}
            </p>
          </NuxtLink>
        </div>
      </section>

      <!-- Playlists (collections containing videos) -->
      <section v-if="playlists.length" class="mb-6 sm:mb-8">
        <h2 class="mb-3 flex items-center gap-2 text-lg font-semibold">
          <ListVideo class="size-5" /> {{ t('media.yourPlaylists') }}
        </h2>
        <div class="grid grid-cols-2 gap-2 sm:grid-cols-3 sm:gap-4 lg:grid-cols-4">
          <NuxtLink
            v-for="col in playlists"
            :key="col.id"
            :to="`/dashboard/inference/collections/${col.slug}`"
            class="group"
          >
            <div class="aspect-video overflow-hidden rounded-xl border bg-muted shadow-sm transition-shadow group-hover:shadow-md">
              <img
                v-if="col.cover_image_url"
                :src="thumb(col.cover_image_url, 640)"
                class="size-full object-cover transition-transform group-hover:scale-[1.03]"
                :alt="col.name"
                loading="lazy"
              />
              <div v-else class="flex size-full items-center justify-center">
                <Clapperboard class="size-8 text-muted-foreground" />
              </div>
            </div>
            <p class="mt-2 truncate text-sm font-medium" :title="col.name">{{ col.name }}</p>
            <p class="truncate text-xs text-muted-foreground">
              {{ col.video_count }} {{ t('media.videos', col.video_count ?? 0) }}
            </p>
          </NuxtLink>
        </div>
      </section>

      <!-- All your videos -->
      <section>
        <div class="mb-3 flex flex-wrap items-center gap-3">
          <h2 class="flex items-center gap-2 text-lg font-semibold">
            <Clapperboard class="size-5" /> {{ isAuthenticated ? t('media.yourVideos') : t('media.videosFromClub') }}
          </h2>
          <span v-if="videos.length" class="text-sm text-muted-foreground">
            {{ videoCount }} {{ t('media.videos', videoCount) }}
          </span>
        </div>

        <div
          v-if="videos.length"
          class="grid grid-cols-2 gap-x-2 gap-y-4 sm:gap-x-4 sm:gap-y-6 lg:grid-cols-3"
          data-testid="video-grid"
        >
          <VideoCard v-for="r in videos" :key="r.id" :request="r" compact />
        </div>
        <div v-else-if="isAuthenticated" class="rounded-xl border py-12 text-center text-muted-foreground">
          {{ t('media.noVideosYet') }}
          <NuxtLink to="/dashboard/playground/videos" class="underline">
            {{ t('media.createFirstVideo') }}
          </NuxtLink>
        </div>
        <div v-else class="rounded-xl border py-12 text-center text-muted-foreground">
          {{ t('media.noPublicVideosYet') }}
        </div>
      </section>
    </template>
  </div>
</template>
