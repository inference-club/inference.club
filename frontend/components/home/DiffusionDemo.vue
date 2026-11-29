<script setup lang="ts">
// Diffusion, step by step. A picture the club really generated is taken back
// to pure noise and then walked forward again the way a sampler does it: a
// fixed field of random noise, a little less of it at every step, coarse
// shapes settling before fine detail (the maths is in lib/scenes/diffusion.ts).
// The real model predicts the picture from the noise with a neural network
// at each step; here the answer is already known, so this shows the walk.
//
// It plays by itself while on screen. Drag the slider to scrub through the
// steps, or pick another picture.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Pause, Play } from 'lucide-vue-next'
import showcase from '~/public/showcase/index.json'
import { alphaBar, blockSize, epsilon, noised } from '@/lib/scenes/diffusion'
import { prettyGpuModel } from '@/composables/useMachineForm'

interface Piece { id: string; kind: string; title: string; model: string; prompt?: string; seed?: number | null; gpu?: string | null; seconds?: number | null; src?: string; thumb?: string }

const props = withDefaults(defineProps<{
  /** Showcase ids to offer, first one shown first. */
  ids?: string[]
}>(), { ids: () => ['still-life-with-gpu', 'couriers', 'rooftop-8bit', 'stitched-fox', 'neon-jellyfish'] })

const { t } = useI18n()
const RES = 96 // pixels per side the walk is computed at
const STEPS = 20
const all = showcase.items as Piece[]
const choices = props.ids.map((id) => all.find((p) => p.id === id)).filter((p): p is Piece => !!p?.thumb)

const root = ref<HTMLElement | null>(null)
const canvas = ref<HTMLCanvasElement | null>(null)
const strip = ref<HTMLCanvasElement[]>([])
const which = ref(0)
const step = ref(STEPS) // 0 = all noise … STEPS = the picture
const playing = ref(false)
const piece = computed(() => choices[which.value])
const progress = computed(() => step.value / STEPS)
const noisePct = computed(() => Math.round((1 - alphaBar(progress.value)) * 100))
// Which line of the little program is running.
const line = computed(() => (step.value === 0 ? 0 : step.value >= STEPS ? 4 : step.value % 2 ? 2 : 3))
const SNAPSHOTS = [0, 3, 6, 9, 12, 15, 18, 20]

let clean: Float32Array | null = null // r,g,b per pixel, 0..1
const noise = new Float32Array(RES * RES * 3)
let timer: ReturnType<typeof setTimeout> | null = null
let io: IntersectionObserver | null = null

/** Draw the picture at `p` (0 noise … 1 picture) into a context of side `size`. */
const draw = (g: CanvasRenderingContext2D, size: number, p: number) => {
  if (!clean) return
  const img = g.createImageData(size, size)
  // Blocks are sized for RES and scaled to the canvas being drawn.
  const block = Math.max(1, Math.round((blockSize(p) * 4 * size) / RES))
  const k = RES / size
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      // The picture comes through in coarse blocks first; the noise stays fine.
      const bx = Math.min(RES - 1, Math.floor((x - (x % block) + block / 2) * k))
      const by = Math.min(RES - 1, Math.floor((y - (y % block) + block / 2) * k))
      const src = (by * RES + bx) * 3
      const n = (Math.floor(y * k) * RES + Math.floor(x * k)) * 3
      const o = (y * size + x) * 4
      for (let c = 0; c < 3; c++) img.data[o + c] = Math.round(noised(clean[src + c], noise[n + c], p) * 255)
      img.data[o + 3] = 255
    }
  }
  g.putImageData(img, 0, 0)
}
const paint = () => {
  const g = canvas.value?.getContext('2d')
  if (g) draw(g, RES, progress.value)
}
const paintStrip = () => {
  strip.value.forEach((cv, i) => {
    const g = cv?.getContext('2d')
    if (g) draw(g, 32, SNAPSHOTS[i] / STEPS)
  })
}

const load = (i: number) => new Promise<void>((resolve) => {
  const p = choices[i]
  const seed = p.seed ?? i + 1
  for (let k = 0; k < noise.length; k++) noise[k] = epsilon(k * 0.731 + seed * 0.013)
  const img = new Image()
  img.onload = () => {
    const cv = document.createElement('canvas')
    cv.width = cv.height = RES
    const g = cv.getContext('2d', { willReadFrequently: true })!
    // Centre-crop to a square.
    const side = Math.min(img.width, img.height)
    g.drawImage(img, (img.width - side) / 2, (img.height - side) / 2, side, side, 0, 0, RES, RES)
    const data = g.getImageData(0, 0, RES, RES).data
    const out = new Float32Array(RES * RES * 3)
    for (let k = 0; k < RES * RES; k++) for (let c = 0; c < 3; c++) out[k * 3 + c] = data[k * 4 + c] / 255
    clean = out
    paintStrip()
    paint()
    resolve()
  }
  img.onerror = () => resolve()
  img.src = `/showcase/${p.thumb}`
})

const stop = () => {
  playing.value = false
  if (timer) clearTimeout(timer)
  timer = null
}
const tick = () => {
  if (!playing.value) return
  if (step.value >= STEPS) {
    // Rest on the finished picture, then start the next one from noise.
    timer = setTimeout(async () => {
      if (!playing.value) return
      which.value = (which.value + 1) % choices.length
      await load(which.value)
      step.value = 0
      timer = setTimeout(tick, 900)
    }, 2600)
    return
  }
  step.value += 1
  timer = setTimeout(tick, step.value < 3 ? 520 : 330)
}
const play = () => {
  stop()
  playing.value = true
  if (step.value >= STEPS) step.value = 0
  timer = setTimeout(tick, 500)
}
const toggle = () => (playing.value ? stop() : play())
const scrub = (e: Event) => {
  stop()
  step.value = Number((e.target as HTMLInputElement).value)
}
const choose = async (i: number) => {
  stop()
  which.value = i
  await load(i)
  step.value = 0
  play()
}
watch(step, paint)

onMounted(async () => {
  if (!choices.length) return
  await load(0)
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
  io = new IntersectionObserver(([entry]) => {
    if (entry.isIntersecting && !playing.value && !timer) play()
    else if (!entry.isIntersecting) stop()
  }, { threshold: 0.35 })
  if (root.value) io.observe(root.value)
})
onBeforeUnmount(() => { stop(); io?.disconnect() })

// The walk as a five-line program. Code is not translated.
const PROGRAM = [
  'x = noise(seed)',
  `for step in 1..${STEPS}:`,
  '    guess = model(x, prompt)',
  '    x = mix(guess, noise, step)',
  'show(x)',
]
</script>

<template>
  <div
    v-if="choices.length"
    ref="root"
    class="diffusion grid gap-6 rounded-3xl border bg-card p-4 sm:p-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] lg:gap-10 lg:p-8"
    data-testid="diffusion-demo"
  >
    <!-- The picture, at the step in hand. -->
    <div class="min-w-0">
      <div class="relative mx-auto aspect-square w-full max-w-[30rem] overflow-hidden rounded-2xl border bg-black">
        <canvas ref="canvas" :width="RES" :height="RES" class="pixels absolute inset-0 size-full" role="img" :aria-label="t('landing.scenes.diffusion.label')" />
        <!-- At the last step the full-size picture takes over. -->
        <img
          v-if="piece"
          :src="`/showcase/${piece.thumb}`"
          alt=""
          class="absolute inset-0 size-full object-cover transition-opacity duration-700"
          :class="step >= STEPS ? 'opacity-100' : 'opacity-0'"
        />
        <p class="absolute left-3 top-3 rounded-full bg-black/60 px-2.5 py-1 font-mono text-[11px] tabular-nums text-white backdrop-blur" data-testid="diffusion-step">
          {{ t('landing.scenes.diffusion.step', { n: step, total: STEPS }) }}
        </p>
      </div>
    </div>

    <!-- How it got there. -->
    <div class="flex min-w-0 flex-col gap-5">
      <!-- Snapshots along the way. -->
      <div class="grid grid-cols-8 gap-1.5">
        <button
          v-for="(s, i) in SNAPSHOTS"
          :key="s"
          type="button"
          class="overflow-hidden rounded-md border-2 transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
          :class="step >= s && (i === SNAPSHOTS.length - 1 || step < SNAPSHOTS[i + 1]) ? 'border-amber-500' : 'border-transparent'"
          :aria-label="t('landing.scenes.diffusion.step', { n: s, total: STEPS })"
          @click="() => { stop(); step = s }"
        >
          <canvas :ref="(el) => { if (el) strip[i] = el as HTMLCanvasElement }" width="32" height="32" class="pixels block aspect-square w-full" />
        </button>
      </div>

      <!-- Noise against picture. -->
      <div>
        <div class="flex h-2.5 overflow-hidden rounded-full bg-muted">
          <div class="h-full bg-gradient-to-r from-fuchsia-500 to-violet-500 transition-[width] duration-300" :style="{ width: `${noisePct}%` }" />
          <div class="h-full flex-1 bg-gradient-to-r from-amber-400 to-amber-500" />
        </div>
        <div class="mt-1.5 flex justify-between font-mono text-[11px] tabular-nums text-muted-foreground">
          <span>{{ t('landing.scenes.diffusion.noise') }} {{ noisePct }}%</span>
          <span>{{ t('landing.scenes.diffusion.picture') }} {{ 100 - noisePct }}%</span>
        </div>
      </div>

      <!-- The walk, as a program; the running line is lit. -->
      <pre class="overflow-x-auto rounded-xl bg-neutral-950 p-4 font-mono text-[12.5px] leading-6 text-neutral-400"><code><span
        v-for="(text, i) in PROGRAM"
        :key="i"
        class="program-line block rounded px-2"
        :class="line === i ? 'is-running' : ''"
      >{{ text }}</span></code></pre>

      <!-- Scrub, play, choose. -->
      <div class="flex min-w-0 items-center gap-3">
        <button
          type="button"
          class="flex size-10 shrink-0 items-center justify-center rounded-full bg-primary text-primary-foreground transition hover:scale-105 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
          :aria-label="playing ? t('request.pause') : t('request.play')"
          @click="toggle"
        >
          <Pause v-if="playing" class="size-4" />
          <Play v-else class="size-4 translate-x-px" />
        </button>
        <input
          type="range"
          class="step-range min-w-0 flex-1"
          min="0"
          :max="STEPS"
          step="1"
          :value="step"
          :style="{ '--pct': `${progress * 100}%` }"
          :aria-label="t('landing.scenes.diffusion.scrub')"
          @input="scrub"
        />
      </div>
      <div class="flex flex-wrap gap-2">
        <button
          v-for="(p, i) in choices"
          :key="p.id"
          type="button"
          class="size-12 overflow-hidden rounded-lg border-2 transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
          :class="i === which ? 'border-primary' : 'border-transparent opacity-70 hover:opacity-100'"
          :aria-label="p.title"
          :aria-pressed="i === which"
          @click="choose(i)"
        >
          <img :src="`/showcase/${p.thumb}`" alt="" loading="lazy" class="size-full object-cover" />
        </button>
      </div>
      <p v-if="piece" class="min-w-0 break-words text-xs leading-relaxed text-muted-foreground">
        <span class="font-medium text-foreground">{{ piece.title }}</span>
        · {{ piece.model }}<template v-if="piece.gpu"> · {{ prettyGpuModel(piece.gpu) }}</template><template v-if="piece.seconds"> · {{ t('landing.gallery.seconds', { n: piece.seconds }) }}</template><template v-if="piece.seed != null"> · {{ t('landing.gallery.facts.seed') }} {{ piece.seed }}</template>
      </p>
    </div>
  </div>
</template>

<style scoped>
.pixels {
  image-rendering: pixelated;
}
.program-line.is-running {
  background: rgb(245 158 11 / 0.18);
  color: #fde68a;
  box-shadow: inset 2px 0 0 #f59e0b;
}
.step-range {
  appearance: none;
  height: 4px;
  border-radius: 9999px;
  cursor: pointer;
  background: linear-gradient(to right, var(--primary) var(--pct, 0%), color-mix(in oklab, var(--foreground) 15%, transparent) var(--pct, 0%));
}
.step-range::-webkit-slider-thumb {
  appearance: none;
  width: 14px;
  height: 14px;
  border-radius: 9999px;
  background: var(--primary);
}
.step-range::-moz-range-thumb {
  width: 14px;
  height: 14px;
  border: 0;
  border-radius: 9999px;
  background: var(--primary);
}
</style>
