<script setup lang="ts">
// An album / playlist tile: square cover with a play button over it, name,
// kind and size. Playing fetches the album's songs and queues them in order.
import { Loader2, Music, Play } from 'lucide-vue-next'
import { toast } from 'vue-sonner'
import type { Collection } from '@/types'
import { usePlayerStore } from '@/stores/player'
import { formatRuntime, tracksFromRequests } from '@/utils/player'
import { useMusicLibrary } from '@/composables/useMusicLibrary'

const props = defineProps<{ album: Collection }>()
const { t } = useI18n()
const player = usePlayerStore()
const { getAlbum } = useMusicLibrary()
const busy = ref(false)
const to = computed(() => `/dashboard/music/album/${props.album.slug}`)

const play = async () => {
  if (busy.value) return
  busy.value = true
  try {
    const full = await getAlbum(props.album.slug)
    const tracks = tracksFromRequests(full.items ?? [])
    if (!tracks.length) return void toast(t('music.nothingToPlay'))
    player.playQueue(tracks, 0, { shuffle: false, context: { label: props.album.name, to: to.value } })
  } catch {
    toast.error(t('music.loadFailed'))
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="group min-w-0">
    <div class="relative">
      <!-- The title link below names the album; this one is a mouse target only. -->
      <NuxtLink :to="to" class="block" tabindex="-1" :aria-label="album.name">
        <div class="aspect-square overflow-hidden rounded-lg border bg-muted shadow-sm transition-shadow group-hover:shadow-md">
          <img
            v-if="album.cover_image_url"
            :src="thumb(album.cover_image_url, 640)"
            class="size-full object-cover"
            :alt="album.name"
            loading="lazy"
          />
          <div v-else class="flex size-full items-center justify-center">
            <Music class="size-8 text-muted-foreground" />
          </div>
        </div>
      </NuxtLink>
      <Button
        size="icon"
        class="absolute right-2 bottom-2 size-10 rounded-full shadow-lg transition sm:translate-y-1 sm:opacity-0 sm:group-hover:translate-y-0 sm:group-hover:opacity-100 sm:focus-visible:opacity-100"
        :aria-label="t('music.playName', { name: album.name })"
        @click="play"
      >
        <Loader2 v-if="busy" class="size-4 animate-spin" />
        <Play v-else class="size-4 fill-current" />
      </Button>
    </div>
    <NuxtLink :to="to" class="mt-2 block truncate text-sm font-medium hover:underline" :title="album.name">
      {{ album.name }}
    </NuxtLink>
    <p class="truncate text-xs text-muted-foreground">
      {{ t(`music.kind.${album.kind || 'collection'}`) }} ·
      {{ t('music.tracks', { n: album.audio_count ?? 0 }, album.audio_count ?? 0) }}
      <template v-if="formatRuntime(album.total_audio_seconds)"> · {{ formatRuntime(album.total_audio_seconds) }}</template>
    </p>
  </div>
</template>
