<script setup lang="ts">
// A small tile for one thing to listen to: its cover (or a coloured plate),
// a play button, the title and a thin line showing how far it has played.
import { onBeforeUnmount, ref } from 'vue'
import { Pause, Play } from 'lucide-vue-next'
import { formatTrackTime } from '@/utils/player'

const props = defineProps<{
  src: string
  title: string
  subtitle?: string
  cover?: string
  seconds?: number | null
}>()

const { t } = useI18n()
const el = ref<HTMLAudioElement | null>(null)
const playing = ref(false)
const now = ref(0)
const total = ref(props.seconds ?? 0)

const toggle = () => {
  const a = el.value
  if (!a) return
  if (a.paused) {
    // One clip at a time on a page.
    document.querySelectorAll('audio').forEach((o) => o !== a && o.pause())
    a.play().catch(() => {})
  } else {
    a.pause()
  }
}
const onMeta = () => {
  const d = el.value?.duration
  if (d && Number.isFinite(d)) total.value = d
}
const seek = (e: MouseEvent) => {
  const bar = e.currentTarget as HTMLElement
  const r = bar.getBoundingClientRect()
  if (el.value && total.value) el.value.currentTime = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * total.value
}
onBeforeUnmount(() => el.value?.pause())
</script>

<template>
  <article class="flex min-w-0 items-center gap-3 rounded-2xl border bg-card p-2.5">
    <audio
      ref="el"
      :src="src"
      preload="none"
      @loadedmetadata="onMeta"
      @timeupdate="now = el?.currentTime ?? 0"
      @play="playing = true"
      @pause="playing = false"
      @ended="playing = false"
    />
    <button
      type="button"
      class="group relative size-14 shrink-0 overflow-hidden rounded-xl bg-gradient-to-br from-violet-500/40 via-fuchsia-500/30 to-amber-400/40 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
      :aria-label="`${playing ? t('request.pause') : t('request.play')}: ${title}`"
      @click="toggle"
    >
      <img v-if="cover" :src="thumb(cover, 640)" alt="" loading="lazy" class="absolute inset-0 size-full object-cover" />
      <span class="absolute inset-0 flex items-center justify-center bg-black/35 text-white transition-colors group-hover:bg-black/50">
        <Pause v-if="playing" class="size-5" />
        <Play v-else class="size-5 translate-x-px" />
      </span>
    </button>
    <div class="min-w-0 flex-1">
      <p class="truncate text-sm font-semibold">{{ title }}</p>
      <p v-if="subtitle" class="truncate text-xs text-muted-foreground">{{ subtitle }}</p>
      <div class="mt-1.5 flex items-center gap-2">
        <!-- Click anywhere on the line to jump there. -->
        <div class="h-3 min-w-0 flex-1 cursor-pointer py-1" role="presentation" @click="seek">
          <div class="h-1 overflow-hidden rounded-full bg-foreground/15">
            <div class="h-full rounded-full bg-primary" :style="{ width: `${total ? (now / total) * 100 : 0}%` }" />
          </div>
        </div>
        <span class="shrink-0 text-[11px] tabular-nums text-muted-foreground">{{ formatTrackTime(playing || now ? now : total) }}</span>
      </div>
    </div>
  </article>
</template>
