<script setup lang="ts">
// Now playing + up next. A bottom sheet on phones, a side panel on wider
// screens. Up next follows the play order (shuffle included) and is capped on
// screen, so a queue of several hundred short tracks stays light.
import { useMediaQuery } from '@vueuse/core'
import {
  Music, Pause, Play, Repeat, Repeat1, Shuffle, SkipBack, SkipForward, X, ExternalLink,
} from 'lucide-vue-next'
import { usePlayerStore } from '@/stores/player'
import { formatTrackTime, trackPath } from '@/utils/player'

const open = defineModel<boolean>('open', { default: false })
const { t } = useI18n()
const player = usePlayerStore()
const wide = useMediaQuery('(min-width: 640px)')
const SHOWN = 60

const current = computed(() => player.current)
const upNext = computed(() => player.upNext)
const shown = computed(() => upNext.value.slice(0, SHOWN))
const repeatIcon = computed(() => (player.repeat === 'one' ? Repeat1 : Repeat))

const dragging = ref(false)
const dragValue = ref(0)
const sliderValue = computed(() => (dragging.value ? [dragValue.value] : [player.currentTime]))
const onInput = (v?: number[]) => {
  if (!v) return
  dragging.value = true
  dragValue.value = v[0] ?? 0
}
const onCommit = (v?: number[]) => {
  dragging.value = false
  if (v) player.seek(v[0] ?? 0)
}

const close = () => {
  open.value = false
}
</script>

<template>
  <Sheet v-model:open="open">
    <SheetContent
      :side="wide ? 'right' : 'bottom'"
      class="flex max-h-[90dvh] flex-col gap-0 p-0 sm:max-h-none sm:w-[24rem] sm:max-w-[24rem]"
      data-testid="now-playing-sheet"
    >
      <SheetHeader class="border-b px-4 py-3 text-left">
        <SheetTitle class="text-base">{{ t('music.nowPlaying') }}</SheetTitle>
        <SheetDescription v-if="player.context" class="min-w-0 truncate">
          <NuxtLink
            v-if="player.context.to"
            :to="player.context.to"
            class="hover:underline"
            @click="close"
          >{{ t('music.playingFrom', { name: player.context.label }) }}</NuxtLink>
          <template v-else>{{ t('music.playingFrom', { name: player.context.label }) }}</template>
        </SheetDescription>
        <SheetDescription v-else class="sr-only">{{ t('music.nowPlaying') }}</SheetDescription>
      </SheetHeader>

      <div class="min-h-0 flex-1 overflow-y-auto">
        <div v-if="current" class="space-y-4 px-4 pt-4 pb-3">
          <div class="flex items-center gap-4 sm:flex-col sm:items-stretch">
            <img
              v-if="current.coverUrl"
              :src="thumb(current.coverUrl, 640)"
              :alt="current.title"
              class="size-24 shrink-0 rounded-lg border object-cover sm:size-auto sm:aspect-square sm:w-full"
            />
            <div
              v-else
              class="flex size-24 shrink-0 items-center justify-center rounded-lg border bg-muted sm:size-auto sm:aspect-square sm:w-full"
            >
              <Music class="size-8 text-muted-foreground" />
            </div>
            <div class="min-w-0 flex-1">
              <p class="truncate text-lg font-semibold" :title="current.title">{{ current.title }}</p>
              <p class="truncate text-sm text-muted-foreground">
                {{ current.owner }}<template v-if="current.bpm"> · {{ t('music.bpm', { n: current.bpm }) }}</template>
              </p>
              <NuxtLink
                :to="trackPath(current.requestId)"
                class="mt-1 inline-flex items-center gap-1 text-sm text-primary hover:underline"
                @click="close"
              >
                <ExternalLink class="size-3.5" /> {{ t('music.openTrack') }}
              </NuxtLink>
            </div>
          </div>

          <div v-if="current.tags?.length" class="flex flex-wrap gap-1.5" @click="close">
            <MusicTagChip v-for="tag in current.tags" :key="tag" :tag="tag" size="sm" />
          </div>

          <div class="space-y-1">
            <Slider
              :model-value="sliderValue"
              :max="Math.max(player.duration, 1)"
              :step="1"
              @update:model-value="onInput"
              @value-commit="onCommit"
            />
            <div class="flex justify-between text-xs tabular-nums text-muted-foreground">
              <span>{{ formatTrackTime(player.currentTime) }}</span>
              <span>{{ formatTrackTime(player.duration) }}</span>
            </div>
          </div>

          <div class="flex items-center justify-center gap-2">
            <Button
              variant="ghost" size="icon" class="size-10"
              :class="player.shuffle ? 'text-primary' : 'text-muted-foreground'"
              :aria-label="t('player.shuffle')" :aria-pressed="player.shuffle"
              @click="player.toggleShuffle()"
            >
              <Shuffle class="size-4" />
            </Button>
            <Button variant="ghost" size="icon" class="size-10" :disabled="!player.hasPrev" :aria-label="t('player.previous')" @click="player.prev()">
              <SkipBack class="size-5" />
            </Button>
            <Button size="icon" class="size-12 rounded-full" :aria-label="player.playing ? t('player.pause') : t('player.play')" @click="player.toggle()">
              <Pause v-if="player.playing" class="size-5" />
              <Play v-else class="size-5" />
            </Button>
            <Button variant="ghost" size="icon" class="size-10" :disabled="!player.hasNext" :aria-label="t('player.next')" @click="player.next()">
              <SkipForward class="size-5" />
            </Button>
            <Button
              variant="ghost" size="icon" class="size-10"
              :class="player.repeat !== 'off' ? 'text-primary' : 'text-muted-foreground'"
              :aria-label="t('player.repeat')"
              @click="player.cycleRepeat()"
            >
              <component :is="repeatIcon" class="size-4" />
            </Button>
          </div>
        </div>

        <div class="border-t px-2 pt-3 pb-4">
          <p class="px-2 pb-2 text-xs font-medium tracking-wider text-muted-foreground uppercase">
            {{ t('music.upNext') }} · {{ upNext.length }}
          </p>
          <p v-if="!upNext.length" class="px-2 text-sm text-muted-foreground">{{ t('music.queueEmpty') }}</p>
          <div class="space-y-0.5" data-testid="up-next">
            <div
              v-for="qi in shown"
              :key="`${player.queueVersion}-${player.queue[qi]?.id}`"
              class="group flex min-w-0 items-center gap-2 rounded-md px-2 py-1.5 hover:bg-accent"
            >
              <button class="flex min-w-0 flex-1 items-center gap-2 text-left" @click="player.jumpTo(qi)">
                <img
                  v-if="player.queue[qi]?.coverUrl"
                  :src="thumb(player.queue[qi]?.coverUrl!, 160)"
                  alt=""
                  class="size-9 shrink-0 rounded border object-cover"
                  loading="lazy"
                />
                <span v-else class="flex size-9 shrink-0 items-center justify-center rounded border bg-muted">
                  <Music class="size-3.5 text-muted-foreground" />
                </span>
                <span class="min-w-0 flex-1 truncate text-sm">{{ player.queue[qi]?.title }}</span>
              </button>
              <span class="shrink-0 text-xs tabular-nums text-muted-foreground">
                {{ formatTrackTime(player.queue[qi]?.duration) }}
              </span>
              <Button
                variant="ghost" size="icon" class="size-8 shrink-0 text-muted-foreground"
                :aria-label="t('player.removeFromQueue')"
                @click="player.removeFromQueue(qi)"
              >
                <X class="size-3.5" />
              </Button>
            </div>
          </div>
          <p v-if="upNext.length > SHOWN" class="px-2 pt-2 text-xs text-muted-foreground">
            {{ t('music.andMore', { n: upNext.length - SHOWN }) }}
          </p>
        </div>
      </div>
    </SheetContent>
  </Sheet>
</template>
