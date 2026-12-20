<script setup lang="ts">
// Play / Shuffle for a whole set of songs (a tag, a filter, an album) rather
// than the page on screen. `load` fetches the full set on click, so a tag with
// hundreds of 40-second rhythms plays straight through.
import { Loader2, Play, Shuffle } from 'lucide-vue-next'
import { toast } from 'vue-sonner'
import { usePlayerStore } from '@/stores/player'
import type { PlayContext, PlayerTrack } from '@/utils/player'

const props = withDefaults(
  defineProps<{
    load: () => Promise<PlayerTrack[]>
    context?: PlayContext | null
    disabled?: boolean
    size?: 'default' | 'sm'
  }>(),
  { context: null, disabled: false, size: 'default' },
)
const { t } = useI18n()
const player = usePlayerStore()
const busy = ref<'play' | 'shuffle' | null>(null)

const start = async (mode: 'play' | 'shuffle') => {
  if (busy.value) return
  busy.value = mode
  try {
    const tracks = await props.load()
    if (!tracks.length) {
      toast(t('music.nothingToPlay'))
      return
    }
    player.playQueue(tracks, mode === 'shuffle' ? -1 : 0, {
      shuffle: mode === 'shuffle',
      context: props.context,
    })
  } catch {
    toast.error(t('music.loadFailed'))
  } finally {
    busy.value = null
  }
}
</script>

<template>
  <div class="flex items-center gap-2">
    <Button
      class="gap-2 rounded-full"
      :size="size"
      :disabled="disabled || !!busy"
      data-testid="music-play-all"
      @click="start('play')"
    >
      <Loader2 v-if="busy === 'play'" class="size-4 animate-spin" />
      <Play v-else class="size-4" />
      {{ t('music.playAll') }}
    </Button>
    <Button
      variant="outline"
      class="gap-2 rounded-full"
      :size="size"
      :disabled="disabled || !!busy"
      data-testid="music-shuffle-all"
      @click="start('shuffle')"
    >
      <Loader2 v-if="busy === 'shuffle'" class="size-4 animate-spin" />
      <Shuffle v-else class="size-4" />
      {{ t('media.shuffle') }}
    </Button>
  </div>
</template>
