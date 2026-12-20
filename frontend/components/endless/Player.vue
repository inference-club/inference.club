<script setup lang="ts">
// The run as one continuous video. In "scenes" mode it plays the finished
// clips back to back with two stacked <video> elements: the visible one plays
// while the hidden one has already loaded the next clip, and on `ended` they
// swap, so the join does not stall. In "film" mode it plays the assembled MP4.
// Either way the bar below is cut into one segment per scene, the current
// scene's beat runs as a caption, and a live run keeps playing as new clips
// arrive.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  Captions, Clapperboard, Film, Loader2, Maximize, Pause, Play, SkipBack, SkipForward, Volume2, VolumeX,
} from 'lucide-vue-next'
import type { EndlessScene } from '@/types/endless'
import { endlessClock } from '@/composables/useEndless'

const props = withDefaults(
  defineProps<{ scenes: EndlessScene[]; filmUrl?: string | null; live?: boolean; poster?: string | null }>(),
  { filmUrl: null, live: false, poster: null },
)
const emit = defineEmits<{ (e: 'scene', index: number | null): void; (e: 'mode', mode: 'scenes' | 'film'): void }>()
const { t: tr } = useI18n()

interface Clip { index: number; url: string; seconds: number; beat: string; kind: string | null }
const clips = computed<Clip[]>(() =>
  props.scenes
    .filter((s) => s.status === 'done' && s.clip?.url)
    .sort((x, y) => x.index - y.index)
    .map((s) => ({ index: s.index, url: s.clip!.url, seconds: s.seconds || 5, beat: s.beat, kind: s.kind })),
)

type Slot = 0 | 1
const mode = ref<'scenes' | 'film'>(props.filmUrl ? 'film' : 'scenes')
const wrap = ref<HTMLElement | null>(null)
const a = ref<HTMLVideoElement | null>(null)
const b = ref<HTMLVideoElement | null>(null)
const film = ref<HTMLVideoElement | null>(null)
const el = (slot: Slot) => (slot === 0 ? a.value : b.value)
const other = (slot: Slot): Slot => (slot === 0 ? 1 : 0)
const SLOTS: Slot[] = [0, 1]
const setVideo = (slot: Slot, r: unknown) => {
  const v = typeof HTMLVideoElement !== 'undefined' && r instanceof HTMLVideoElement ? r : null
  if (slot === 0) a.value = v
  else b.value = v
}

const active = ref<Slot>(0)
const src = ref<[string, string]>(['', ''])
const at = ref<[number, number]>([-1, -1]) // which clip (position in `clips`) each slot holds
const pos = ref(0)
const time = ref(0) // seconds into the clip (scenes) or into the film
const playing = ref(false)
const waiting = ref(false) // reached the newest clip of a live run; resumes when the next lands
const muted = ref(false)
const captions = ref(true)
const durations = ref<Record<number, number>>({})
const filmDuration = ref(0)

const durOf = (p: number) => {
  const c = clips.value[p]
  return c ? durations.value[c.index] || c.seconds : 0
}
const starts = computed(() => {
  let acc = 0
  return clips.value.map((_, p) => {
    const s = acc
    acc += durOf(p)
    return s
  })
})
const total = computed(() => clips.value.reduce((s, _, p) => s + durOf(p), 0))
const filmPos = computed(() => {
  let p = 0
  starts.value.forEach((s, i) => {
    if (time.value >= s - 0.01) p = i
  })
  return p
})
const curPos = computed(() => (mode.value === 'film' ? filmPos.value : pos.value))
const current = computed(() => clips.value[curPos.value] ?? null)
const globalTime = computed(() => (mode.value === 'film' ? time.value : (starts.value[pos.value] ?? 0) + time.value))
const totalTime = computed(() => (mode.value === 'film' ? filmDuration.value || total.value : total.value))
const segFill = (p: number) => {
  if (p < curPos.value) return 100
  if (p > curPos.value) return 0
  const into = mode.value === 'film' ? time.value - (starts.value[p] ?? 0) : time.value
  return Math.max(0, Math.min(100, (into / (durOf(p) || 1)) * 100))
}

watch(() => current.value?.index ?? null, (i) => emit('scene', i), { immediate: true })

// ---- scenes mode -----------------------------------------------------------
const setSlot = (slot: Slot, p: number) => {
  at.value[slot] = p
  src.value[slot] = clips.value[p]?.url ?? ''
}
const whenReady = (v: HTMLVideoElement, fn: () => void) => {
  if (v.readyState >= 1) fn()
  else v.addEventListener('loadedmetadata', fn, { once: true })
}
const preloadNext = () => {
  const o = other(active.value)
  const p = pos.value + 1
  if (p < clips.value.length && at.value[o] !== p) setSlot(o, p)
}
const startPlayback = async (v: HTMLVideoElement | null) => {
  if (!v) return
  v.muted = muted.value
  playing.value = true
  try {
    await v.play()
  } catch {
    playing.value = false
  }
}
const go = async (p: number, offset = 0, autoplay = playing.value) => {
  if (!clips.value[p]) return
  waiting.value = false
  el(active.value)?.pause()
  if (at.value[active.value] !== p) {
    if (at.value[other(active.value)] === p) active.value = other(active.value)
    else setSlot(active.value, p)
  }
  pos.value = p
  time.value = offset
  await nextTick()
  el(other(active.value))?.pause()
  const v = el(active.value)
  if (!v) return
  whenReady(v, () => {
    try {
      v.currentTime = offset
    } catch {
      /* not seekable yet */
    }
  })
  if (autoplay) await startPlayback(v)
  else playing.value = false
  preloadNext()
}
const onEnded = (slot: Slot) => {
  if (mode.value !== 'scenes' || slot !== active.value) return
  const next = pos.value + 1
  if (next < clips.value.length) {
    const o = other(slot)
    if (at.value[o] === next) {
      const v = el(o)
      active.value = o
      pos.value = next
      time.value = 0
      if (v) {
        try {
          v.currentTime = 0
        } catch {
          /* fine */
        }
        void startPlayback(v)
      }
      void nextTick(preloadNext)
    } else {
      void go(next, 0, true)
    }
  } else if (props.live) {
    waiting.value = true
  } else {
    playing.value = false
  }
}
const onSlotTime = (slot: Slot) => {
  const v = el(slot)
  if (slot === active.value && v) time.value = v.currentTime
}
const onFilmMeta = () => {
  const d = film.value?.duration ?? 0
  filmDuration.value = Number.isFinite(d) ? d : 0
}
const onFilmTime = () => {
  if (film.value) time.value = film.value.currentTime
}
const onMeta = (v: HTMLVideoElement | null, p: number) => {
  const c = clips.value[p]
  if (c && v && Number.isFinite(v.duration) && v.duration > 0) durations.value = { ...durations.value, [c.index]: v.duration }
}

// New clips from a live run: show the first one, keep the next one loaded,
// and carry on if playback was waiting at the end.
watch(
  () => clips.value.map((c) => c.url).join('|'),
  () => {
    if (!clips.value.length) return
    if (at.value[active.value] < 0 || !clips.value[at.value[active.value]]) {
      pos.value = Math.min(pos.value, clips.value.length - 1)
      setSlot(active.value, pos.value)
    }
    if (waiting.value && pos.value + 1 < clips.value.length) void go(pos.value + 1, 0, true)
    else preloadNext()
  },
  { immediate: true },
)

// ---- shared controls -------------------------------------------------------
let raf = 0
const tickTime = () => {
  const v = mode.value === 'film' ? film.value : el(active.value)
  if (v && !v.paused) time.value = v.currentTime
  raf = requestAnimationFrame(tickTime)
}
onMounted(() => (raf = requestAnimationFrame(tickTime)))
onBeforeUnmount(() => {
  cancelAnimationFrame(raf)
  a.value?.pause()
  b.value?.pause()
  film.value?.pause()
})

const play = async () => {
  if (mode.value === 'film') return startPlayback(film.value)
  if (!clips.value.length || waiting.value) return
  const last = clips.value.length - 1
  if (pos.value === last && time.value >= durOf(last) - 0.1 && !props.live) return go(0, 0, true)
  return startPlayback(el(active.value))
}
const pause = () => {
  ;(mode.value === 'film' ? film.value : el(active.value))?.pause()
  playing.value = false
  waiting.value = false
}
const toggle = () => (playing.value || waiting.value ? pause() : play())

const seekTo = (p: number, frac = 0) => {
  if (!clips.value[p]) return
  const offset = Math.max(0, Math.min(0.999, frac)) * durOf(p)
  if (mode.value === 'film') {
    const v = film.value
    time.value = (starts.value[p] ?? 0) + offset
    if (v) v.currentTime = time.value
    return
  }
  void go(p, offset)
}
const onSegment = (p: number, e: MouseEvent) => {
  const r = (e.currentTarget as HTMLElement).getBoundingClientRect()
  seekTo(p, r.width ? (e.clientX - r.left) / r.width : 0)
}
const step = (d: number) => {
  const p = curPos.value + d
  if (d < 0 && (mode.value === 'film' ? time.value - (starts.value[curPos.value] ?? 0) : time.value) > 1.5) {
    seekTo(curPos.value, 0)
    return
  }
  if (p >= 0 && p < clips.value.length) seekTo(p, 0)
}

const setMode = async (m: 'scenes' | 'film') => {
  if (m === mode.value || (m === 'film' && !props.filmUrl)) return
  const wasPlaying = playing.value
  const p = curPos.value
  const into = mode.value === 'film' ? time.value - (starts.value[p] ?? 0) : time.value
  pause()
  mode.value = m
  await nextTick()
  if (m === 'film') {
    const v = film.value
    time.value = (starts.value[p] ?? 0) + into
    if (v) whenReady(v, () => (v.currentTime = time.value))
    if (wasPlaying) await startPlayback(v)
  } else {
    await go(p, into, wasPlaying)
  }
}
watch(mode, (m) => emit('mode', m), { immediate: true })

/** Switch to the assembled film and play it from the start. */
const playFilm = async () => {
  if (!props.filmUrl) return
  if (mode.value !== 'film') await setMode('film')
  await nextTick()
  const v = film.value
  if (!v) return
  time.value = 0
  whenReady(v, () => (v.currentTime = 0))
  await startPlayback(v)
}

// A film that arrives while nothing is playing becomes the default view.
watch(
  () => props.filmUrl,
  (url, prev) => {
    if (url && !prev && !playing.value) void setMode('film')
    if (!url && mode.value === 'film') void setMode('scenes')
  },
)

watch(muted, (m) => {
  const v = mode.value === 'film' ? film.value : el(active.value)
  if (v) v.muted = m
})

const fullscreen = () => {
  const w = wrap.value as (HTMLElement & { webkitRequestFullscreen?: () => void }) | null
  if (document.fullscreenElement) return void document.exitFullscreen()
  if (w?.requestFullscreen) return void w.requestFullscreen().catch(() => {})
  if (w?.webkitRequestFullscreen) return w.webkitRequestFullscreen()
  const v = (mode.value === 'film' ? film.value : el(active.value)) as (HTMLVideoElement & { webkitEnterFullscreen?: () => void }) | null
  v?.webkitEnterFullscreen?.()
}

const onKey = (e: KeyboardEvent) => {
  if (e.key === ' ' || e.key === 'k') {
    e.preventDefault()
    void toggle()
  } else if (e.key === 'ArrowRight') {
    e.preventDefault()
    step(1)
  } else if (e.key === 'ArrowLeft') {
    e.preventDefault()
    step(-1)
  }
}

/** Play from the start of a scene (by scene index). */
const playScene = (index: number) => {
  const p = clips.value.findIndex((c) => c.index === index)
  if (p < 0) return false
  if (mode.value === 'film') {
    seekTo(p, 0)
    void startPlayback(film.value)
  } else {
    void go(p, 0, true)
  }
  return true
}
defineExpose({ playScene, pause, playFilm })
</script>

<template>
  <div class="min-w-0" data-testid="endless-player">
    <div
      ref="wrap"
      class="group relative aspect-video w-full overflow-hidden rounded-xl bg-black outline-none ring-offset-background focus-visible:ring-2 focus-visible:ring-ring"
      tabindex="0"
      :aria-label="tr('endless.player.label')"
      @keydown="onKey"
    >
      <!-- Scenes: two stacked clips, the hidden one preloading the next -->
      <template v-if="mode === 'scenes'">
        <video
          v-for="slot in SLOTS"
          :key="slot"
          :ref="(r) => setVideo(slot, r)"
          :src="src[slot] || undefined"
          class="absolute inset-0 h-full w-full object-contain transition-opacity duration-150"
          :class="slot === active ? 'z-[1] opacity-100' : 'z-0 opacity-0'"
          :muted="slot !== active || muted"
          :aria-hidden="slot !== active"
          playsinline
          preload="auto"
          @loadedmetadata="onMeta(el(slot), at[slot])"
          @timeupdate="onSlotTime(slot)"
          @ended="onEnded(slot)"
          @click="toggle"
        />
      </template>
      <video
        v-else
        ref="film"
        :src="filmUrl || undefined"
        class="absolute inset-0 h-full w-full object-contain"
        :muted="muted"
        playsinline
        preload="auto"
        data-testid="endless-film"
        @loadedmetadata="onFilmMeta"
        @timeupdate="onFilmTime"
        @ended="playing = false"
        @click="toggle"
      />

      <!-- Nothing to play yet -->
      <div
        v-if="mode === 'scenes' && !clips.length"
        class="absolute inset-0 z-[2] flex flex-col items-center justify-center gap-3 p-6 text-center text-white/80"
      >
        <img v-if="poster" :src="poster" alt="" class="absolute inset-0 h-full w-full object-cover opacity-40">
        <div v-else class="absolute inset-0 animate-pulse bg-gradient-to-br from-primary/30 via-black to-primary/10" />
        <Loader2 v-if="live" class="relative size-6 animate-spin" />
        <Clapperboard v-else class="relative size-6" />
        <p class="relative max-w-sm text-sm">{{ live ? tr('endless.player.firstOnWay') : tr('endless.player.noClips') }}</p>
      </div>

      <!-- Scene chip -->
      <div v-if="current" class="pointer-events-none absolute left-2 top-2 z-[3] flex items-center gap-1.5 sm:left-3 sm:top-3">
        <span class="rounded-full bg-black/60 px-2 py-0.5 text-xs font-medium tabular-nums text-white backdrop-blur">
          {{ tr('endless.sceneN', { n: current.index + 1 }) }}
        </span>
        <span v-if="current.kind" class="rounded-full bg-black/60 px-2 py-0.5 text-xs text-white/90 backdrop-blur">
          {{ tr(`endless.kind.${current.kind}.label`) }}
        </span>
      </div>

      <!-- Film mode: say plainly that this is the whole film, not one clip -->
      <div
        v-if="mode === 'film' && filmUrl"
        class="pointer-events-none absolute right-2 top-2 z-[3] inline-flex items-center gap-1 rounded-full bg-primary px-2 py-0.5 text-xs font-medium text-primary-foreground shadow sm:right-3 sm:top-3"
        data-testid="endless-film-chip"
      >
        <Film class="size-3" /> {{ tr('endless.player.fullFilm') }}
      </div>

      <!-- Waiting for the next clip of a live run -->
      <div v-if="waiting" class="pointer-events-none absolute right-2 top-2 z-[3] inline-flex items-center gap-1.5 rounded-full bg-black/60 px-2 py-0.5 text-xs text-white backdrop-blur sm:right-3 sm:top-3">
        <Loader2 class="size-3 animate-spin" /> {{ tr('endless.player.waiting') }}
      </div>

      <!-- Big play button when paused -->
      <button
        v-if="!playing && !waiting && (clips.length || (mode === 'film' && filmUrl))"
        type="button"
        class="absolute left-1/2 top-1/2 z-[3] flex size-14 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full bg-black/55 text-white backdrop-blur transition hover:scale-105 hover:bg-black/70"
        :aria-label="tr('endless.player.play')"
        data-testid="endless-play"
        @click="play"
      >
        <Play class="ml-0.5 size-6" />
      </button>

      <!-- Caption: the beat of the scene on screen -->
      <div
        v-if="captions && current?.beat"
        class="pointer-events-none absolute inset-x-0 bottom-0 z-[3] bg-gradient-to-t from-black/85 via-black/40 to-transparent px-3 pb-2.5 pt-8 sm:px-5 sm:pb-4"
      >
        <p class="mx-auto line-clamp-2 max-w-3xl text-center text-xs leading-snug text-white sm:line-clamp-3 sm:text-base" data-testid="endless-caption">
          {{ current.beat }}
        </p>
      </div>
    </div>

    <!-- Scene-aware scrubber: one segment per scene -->
    <div
      v-if="clips.length"
      class="mt-2 flex h-2.5 w-full items-stretch gap-0.5"
      role="group"
      :aria-label="tr('endless.player.scrubber')"
    >
      <button
        v-for="(c, p) in clips"
        :key="c.index"
        type="button"
        class="relative min-w-[3px] overflow-hidden rounded-sm bg-muted transition-[height] hover:bg-muted-foreground/30"
        :style="{ flex: `${durOf(p)} 1 0%` }"
        :title="`${tr('endless.sceneN', { n: c.index + 1 })}: ${c.beat}`"
        :aria-label="tr('endless.sceneN', { n: c.index + 1 })"
        @click="onSegment(p, $event)"
      >
        <span class="absolute inset-y-0 left-0 bg-primary" :style="{ width: `${segFill(p)}%` }" />
      </button>
      <span
        v-if="live && mode === 'scenes'"
        class="min-w-6 flex-[2_1_0%] animate-pulse rounded-sm border border-dashed border-muted-foreground/30"
        :title="tr('endless.player.moreComing')"
      />
    </div>

    <!-- Transport -->
    <div class="mt-1.5 flex flex-wrap items-center gap-x-1 gap-y-1.5">
      <Button
        variant="ghost"
        size="icon"
        class="size-8"
        :disabled="!clips.length && !(mode === 'film' && filmUrl)"
        :aria-label="playing || waiting ? tr('endless.player.pause') : tr('endless.player.play')"
        @click="toggle"
      >
        <Pause v-if="playing || waiting" class="size-4" />
        <Play v-else class="size-4" />
      </Button>
      <Button variant="ghost" size="icon" class="size-8" :disabled="!clips.length" :aria-label="tr('endless.player.prev')" @click="step(-1)">
        <SkipBack class="size-4" />
      </Button>
      <Button variant="ghost" size="icon" class="size-8" :disabled="curPos >= clips.length - 1" :aria-label="tr('endless.player.next')" @click="step(1)">
        <SkipForward class="size-4" />
      </Button>
      <span class="px-1 font-mono text-xs tabular-nums text-muted-foreground">
        {{ endlessClock(globalTime) }} / {{ endlessClock(totalTime) }}
      </span>

      <div class="ml-auto flex items-center gap-1">
        <div v-if="filmUrl" class="mr-1 inline-flex rounded-lg border p-0.5 text-xs" role="tablist" :aria-label="tr('endless.player.view')">
          <button
            type="button"
            role="tab"
            :aria-selected="mode === 'film'"
            class="inline-flex items-center gap-1 rounded-md px-2 py-1"
            :class="mode === 'film' ? 'bg-muted font-medium' : 'text-muted-foreground'"
            data-testid="endless-mode-film"
            @click="setMode('film')"
          >
            <Film class="size-3.5" /> {{ tr('endless.player.fullFilm') }}
          </button>
          <button
            type="button"
            role="tab"
            :aria-selected="mode === 'scenes'"
            class="inline-flex items-center gap-1 rounded-md px-2 py-1"
            :class="mode === 'scenes' ? 'bg-muted font-medium' : 'text-muted-foreground'"
            data-testid="endless-mode-scenes"
            @click="setMode('scenes')"
          >
            <Clapperboard class="size-3.5" /> {{ tr('endless.player.sceneByScene') }}
          </button>
        </div>
        <Button
          variant="ghost"
          size="icon"
          class="size-8"
          :class="captions ? 'text-foreground' : 'text-muted-foreground'"
          :aria-pressed="captions"
          :aria-label="tr('endless.player.captions')"
          :title="tr('endless.player.captions')"
          @click="captions = !captions"
        >
          <Captions class="size-4" />
        </Button>
        <Button
          variant="ghost"
          size="icon"
          class="size-8"
          :aria-label="muted ? tr('endless.player.unmute') : tr('endless.player.mute')"
          @click="muted = !muted"
        >
          <VolumeX v-if="muted" class="size-4" />
          <Volume2 v-else class="size-4" />
        </Button>
        <Button variant="ghost" size="icon" class="size-8" :aria-label="tr('endless.player.fullscreen')" @click="fullscreen">
          <Maximize class="size-4" />
        </Button>
      </div>
    </div>
  </div>
</template>
