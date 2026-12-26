<script setup lang="ts">
// Draws one cartoon computer from lib/fleet/hardware.ts.
import {
  HARDWARE, ISO_X, ISO_Y, isLight, project, shade, type Appearance, type Art, type IsoBox,
} from '@/lib/fleet/hardware'

const props = withDefaults(defineProps<{ look: Appearance; online?: boolean; label?: string }>(), {
  online: true,
  label: '',
})

const spec = computed(() => HARDWARE[props.look.model as keyof typeof HARDWARE] ?? HARDWARE.mini)
const body = computed(() => props.look.color || spec.value.color)
const glow = computed(() => (props.online && props.look.glow) || '#566074')
const ink = computed(() => (isLight(body.value) ? '#4a5160' : '#07080c'))
const boxes = computed<IsoBox[]>(() => spec.value.build(props.look))

const paint = (p?: string) =>
  p === 'body' ? body.value : p === 'glow' ? glow.value : p === 'ink' ? ink.value : p ?? 'none'

const pts = (...p: Array<[number, number, number]>) =>
  p.map(([x, y, z]) => project(x, y, z).map(v => v.toFixed(2)).join(',')).join(' ')

interface Face { points: string; fill: string; art: Art[]; matrix: string }
const faces = computed<Face[]>(() =>
  boxes.value.flatMap((b) => {
    const c = paint(b.fill ?? 'body')
    const light = isLight(c)
    const x1 = b.x + b.w
    const y1 = b.y + b.d
    const z1 = b.z + b.h
    const m = (a: number[], o: [number, number]) =>
      `matrix(${[...a, ...o].map(v => v.toFixed(4)).join(' ')})`
    return [
      {
        points: pts([b.x, b.y, z1], [x1, b.y, z1], [x1, y1, z1], [b.x, y1, z1]),
        fill: shade(c, light ? 0.5 : 0.2),
        art: b.top ?? [],
        matrix: m([ISO_X, ISO_Y, -ISO_X, ISO_Y], project(b.x, b.y, z1)),
      },
      {
        points: pts([b.x, y1, z1], [x1, y1, z1], [x1, y1, b.z], [b.x, y1, b.z]),
        fill: shade(c, light ? -0.05 : 0.07),
        art: b.front ?? [],
        matrix: m([ISO_X, ISO_Y, 0, 1], project(b.x, y1, z1)),
      },
      {
        points: pts([x1, y1, z1], [x1, b.y, z1], [x1, b.y, b.z], [x1, y1, b.z]),
        fill: shade(c, light ? -0.16 : -0.22),
        art: b.side ?? [],
        matrix: m([ISO_X, -ISO_Y, 0, 1], project(x1, y1, z1)),
      },
    ]
  }),
)

const view = computed(() => {
  const all = boxes.value.flatMap(b =>
    [b.x, b.x + b.w].flatMap(x => [b.y, b.y + b.d].flatMap(y => [b.z, b.z + b.h].map(z => project(x, y, z)))))
  const xs = all.map(p => p[0])
  const ys = all.map(p => p[1])
  const pad = 7
  const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)]
  return { box: `${x0 - pad} ${y0 - pad} ${x1 - x0 + pad * 2} ${y1 - y0 + pad * 2}`, cx: (x0 + x1) / 2, w: x1 - x0, base: y1 }
})
const outline = computed(() => (isLight(body.value) ? '#7b8496' : '#050609'))
</script>

<template>
  <img
    v-if="look.model === 'picture' && look.picture_url"
    :src="look.picture_url"
    :alt="label"
    class="size-full object-contain"
    :class="online ? '' : 'opacity-50 grayscale'"
  >
  <svg
    v-else
    :viewBox="view.box"
    class="size-full overflow-visible"
    :class="online ? '' : 'opacity-50 grayscale'"
    :role="label ? 'img' : undefined"
    :aria-label="label || undefined"
    :aria-hidden="label ? undefined : 'true'"
  >
    <ellipse :cx="view.cx" :cy="view.base - view.w * 0.23" :rx="view.w * 0.54" :ry="view.w * 0.28" fill="#000" opacity="0.16" />
    <g v-for="(f, i) in faces" :key="i">
      <polygon :points="f.points" :fill="f.fill" :stroke="outline" stroke-width="1.3" stroke-linejoin="round" />
      <g :transform="f.matrix">
        <template v-for="(a, j) in f.art" :key="j">
          <rect
            v-if="a.t === 'rect'" :x="a.x" :y="a.y" :width="a.w" :height="a.h" :rx="a.r"
            :fill="paint(a.fill)" :stroke="paint(a.stroke)" :stroke-width="a.sw" :opacity="a.o"
          />
          <circle
            v-else-if="a.t === 'circle'" :cx="a.x" :cy="a.y" :r="a.r"
            :fill="paint(a.fill)" :stroke="paint(a.stroke)" :stroke-width="a.sw" :opacity="a.o"
          />
          <path
            v-else :d="a.d" :fill="paint(a.fill)" :stroke="paint(a.stroke)" :stroke-width="a.sw"
            stroke-linecap="round" :opacity="a.o"
          />
        </template>
      </g>
    </g>
  </svg>
</template>
