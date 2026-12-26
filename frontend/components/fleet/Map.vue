<script setup lang="ts">
// A surface you can drag, scroll and zoom. Plain HTML under one CSS transform:
// text stays sharp, links stay links, and there is no WebGL to load.
import { Maximize, Minus, Plus } from 'lucide-vue-next'

const props = defineProps<{ columns: number }>()
const { t } = useI18n()
const frame = ref<HTMLElement | null>(null)
const world = ref<HTMLElement | null>(null)
const x = ref(0)
const y = ref(0)
const k = ref(1)
const smooth = ref(false)
const dragging = ref(false)
const MIN = 0.2
const MAX = 2.2
const PAD = 20
const FOOT = 60 // clear of the zoom buttons

const clamp = (v: number, a: number, b: number) => Math.min(Math.max(v, a), b)
// Always keep a good piece of the world in the frame.
function settle(nx: number, ny: number, nk = k.value) {
  const f = frame.value!
  const w = world.value!
  const edge = 120
  k.value = nk
  x.value = clamp(nx, edge - w.offsetWidth * nk, f.clientWidth - edge)
  y.value = clamp(ny, edge - w.offsetHeight * nk, f.clientHeight - edge)
}
function zoomAt(px: number, py: number, factor: number) {
  const nk = clamp(k.value * factor, MIN, MAX)
  const r = nk / k.value
  settle(px - (px - x.value) * r, py - (py - y.value) * r, nk)
}
function glide(fn: () => void) {
  smooth.value = true
  fn()
  setTimeout(() => (smooth.value = false), 320)
}
let touched = false // stop re-fitting once someone has moved the map
function fit() {
  const f = frame.value
  const w = world.value
  if (!f || !w || !w.offsetWidth) return
  const nk = clamp(Math.min((f.clientWidth - PAD * 2) / w.offsetWidth, (f.clientHeight - PAD - FOOT) / w.offsetHeight), MIN, 1)
  settle((f.clientWidth - w.offsetWidth * nk) / 2, (f.clientHeight + PAD - FOOT - w.offsetHeight * nk) / 2, nk)
}
const reset = () => { touched = false; glide(fit) }
const step = (factor: number) => {
  touched = true
  glide(() => zoomAt(frame.value!.clientWidth / 2, frame.value!.clientHeight / 2, factor))
}
/** Bring one child up close. */
function focus(el: HTMLElement) {
  const f = frame.value!
  const box = el.getBoundingClientRect()
  const fr = f.getBoundingClientRect()
  const [w, h] = [box.width / k.value, box.height / k.value]
  const wx = (box.left - fr.left - x.value) / k.value
  const wy = (box.top - fr.top - y.value) / k.value
  const nk = clamp(Math.min((f.clientWidth - PAD) / w, (f.clientHeight - PAD) / h), MIN, 1.25)
  touched = true
  glide(() => settle((f.clientWidth - w * nk) / 2 - wx * nk, (f.clientHeight - h * nk) / 2 - wy * nk, nk))
}
defineExpose({ focus, fit: reset })

// ---- pointers: one drags, two pinch ---------------------------------------
const points = new Map<number, { x: number; y: number }>()
let moved = 0
let pinch = 0
const local = (e: { clientX: number; clientY: number }) => {
  const r = frame.value!.getBoundingClientRect()
  return { x: e.clientX - r.left, y: e.clientY - r.top }
}
const gap = () => {
  const [a, b] = [...points.values()]
  return { d: Math.hypot(a.x - b.x, a.y - b.y), x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }
}
let last = { x: 0, y: 0 }
function down(e: PointerEvent) {
  if (e.button !== 0 || (e.target as HTMLElement).closest('video, input, [data-no-drag]')) return
  points.set(e.pointerId, local(e))
  if (points.size === 1) moved = 0
  if (points.size === 2) { const g = gap(); pinch = g.d; last = g }
  else last = local(e)
}
function move(e: PointerEvent) {
  if (!points.has(e.pointerId)) return
  const p = local(e)
  points.set(e.pointerId, p)
  if (points.size === 2) {
    const g = gap()
    moved = 99
    settle(x.value + g.x - last.x, y.value + g.y - last.y)
    zoomAt(g.x, g.y, g.d / (pinch || g.d))
    pinch = g.d
    last = g
  }
  else {
    moved += Math.hypot(p.x - last.x, p.y - last.y)
    // Capture only once it is clearly a drag, or clicks would never land.
    if (moved > 6) {
      if (!dragging.value) { dragging.value = true; frame.value!.setPointerCapture(e.pointerId) }
      settle(x.value + p.x - last.x, y.value + p.y - last.y)
      touched = true
    }
    last = p
  }
}
function upPointer(e: PointerEvent) {
  points.delete(e.pointerId)
  if (points.size === 1) last = [...points.values()][0]
  if (!points.size) setTimeout(() => (dragging.value = false))
}
const swallow = (e: MouseEvent) => {
  if (moved > 6) { e.preventDefault(); e.stopPropagation(); moved = 0 }
}
function wheel(e: WheelEvent) {
  const [ox, oy, ok] = [x.value, y.value, k.value]
  if (e.ctrlKey || e.metaKey) {
    const p = local(e)
    zoomAt(p.x, p.y, Math.exp(-clamp(e.deltaY, -60, 60) * 0.01))
  }
  else settle(x.value - e.deltaX, y.value - e.deltaY)
  // At the edge, let the page scroll on.
  if (ox !== x.value || oy !== y.value || ok !== k.value || e.ctrlKey) e.preventDefault()
  touched = true
}
function key(e: KeyboardEvent) {
  if (e.target !== frame.value) return
  const pan: Record<string, [number, number]> = { ArrowLeft: [70, 0], ArrowRight: [-70, 0], ArrowUp: [0, 70], ArrowDown: [0, -70] }
  if (pan[e.key]) { touched = true; glide(() => settle(x.value + pan[e.key][0], y.value + pan[e.key][1])) }
  else if (e.key === '+' || e.key === '=') step(1.25)
  else if (e.key === '-') step(0.8)
  else if (e.key === '0') reset()
  else return
  e.preventDefault()
}
// Tabbing to a link off-screen makes the browser scroll the frame; undo that
// and move the map instead.
function follow(e: FocusEvent) {
  const f = frame.value!
  f.scrollTo(0, 0)
  if (e.target === f || !(e.target as HTMLElement).matches(':focus-visible')) return
  const b = (e.target as HTMLElement).getBoundingClientRect()
  const r = f.getBoundingClientRect()
  if (b.left < r.left || b.right > r.right || b.top < r.top || b.bottom > r.bottom)
    glide(() => settle(x.value + (r.left + r.width / 2) - (b.left + b.width / 2), y.value + (r.top + r.height / 2) - (b.top + b.height / 2)))
}

let watcher: ResizeObserver | undefined
onMounted(() => {
  fit()
  watcher = new ResizeObserver(() => { if (!touched) fit() })
  watcher.observe(frame.value!)
  watcher.observe(world.value!)
})
onBeforeUnmount(() => watcher?.disconnect())
watch(() => props.columns, () => nextTick(reset))
</script>

<template>
  <div class="relative overflow-hidden rounded-2xl border bg-muted/40">
    <div
      ref="frame" class="absolute inset-0 touch-none select-none overflow-hidden outline-none focus-visible:ring-2 focus-visible:ring-ring"
      :class="dragging ? 'cursor-grabbing' : 'cursor-grab'"
      tabindex="0" role="group" :aria-label="t('fleet.map.label')" data-testid="fleet-map"
      @pointerdown="down" @pointermove="move" @pointerup="upPointer" @pointercancel="upPointer"
      @click.capture="swallow" @wheel="wheel" @keydown="key" @focusin="follow" @dragstart.prevent
    >
      <div class="floor pointer-events-none absolute inset-0" :style="{ backgroundPosition: `${x}px ${y}px`, backgroundSize: `${96 * k}px ${55.4 * k}px` }" />
      <div
        ref="world" class="absolute left-0 top-0 flex items-start gap-9"
        :class="smooth ? 'transition-transform duration-300 ease-out motion-reduce:transition-none' : ''"
        :style="{ transform: `translate(${x}px, ${y}px) scale(${k})`, transformOrigin: '0 0' }"
      >
        <slot />
      </div>
    </div>
    <div class="absolute bottom-3 right-3 flex overflow-hidden rounded-full border bg-background shadow-sm">
      <button type="button" class="grid size-10 place-items-center hover:bg-muted" :aria-label="t('fleet.map.out')" @click="step(0.77)"><Minus class="size-4" /></button>
      <button type="button" class="grid h-10 place-items-center border-x px-3 text-xs font-medium tabular-nums hover:bg-muted" :aria-label="t('fleet.map.fit')" @click="reset"><span class="flex items-center gap-1.5"><Maximize class="size-3.5" />{{ Math.round(k * 100) }}%</span></button>
      <button type="button" class="grid size-10 place-items-center hover:bg-muted" :aria-label="t('fleet.map.in')" @click="step(1.3)"><Plus class="size-4" /></button>
    </div>
  </div>
</template>

<style scoped>
/* Isometric floor tiles. */
.floor {
  opacity: 0.6;
  background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='96' height='55.4' viewBox='0 0 96 55.4'%3E%3Cpath d='M0 27.7 48 0l48 27.7L48 55.4z' fill='none' stroke='%238a93a6' stroke-opacity='.35'/%3E%3C/svg%3E");
}
</style>
