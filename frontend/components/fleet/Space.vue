<script setup lang="ts">
// The machines as real objects on one dark floor. Drag, zoom and turn it; click
// a machine to go to it, a model to use it, a screen to play it.
import { Maximize, Minus, Plus, RotateCcw, RotateCw } from 'lucide-vue-next'
import { useTheme } from '@/composables/useTheme'
import { stationFacts } from '@/composables/useStation'
import { describeService, type FleetMachine, type FleetService } from '@/composables/useFleet'
import { nowPlaying } from '@/lib/fleet/now-playing'
import type { Hit, createSpace } from '@/lib/fleet/space'

const props = defineProps<{ machines: FleetMachine[] }>()
const emit = defineEmits<{ parked: [machine: FleetMachine, service: FleetService] }>()
const { t, locale } = useI18n()
const { isDark } = useTheme()
const localePath = useLocalePath()
const lightbox = useImageLightbox()

const host = ref<HTMLElement | null>(null)
const failed = ref(false)
const touch = ref(false)
const percent = ref(100)
const tip = ref('')
const tipBox = ref<HTMLElement | null>(null)
const at = ref({ x: 0, y: 0 })
const uid = useId()
let space: ReturnType<typeof createSpace> | undefined
let gone = false

const stations = computed(() => props.machines.map(m => ({
  key: `${m.provider_id}-${m.id}`, m, facts: stationFacts(m, t),
})))
const update = () => space?.set(stations.value, isDark.value, getComputedStyle(document.body).fontFamily)
const openRequest = (id: number) => navigateTo(localePath(`/dashboard/inference/requests/${id}`))

function pick(hit: Hit) {
  if (hit.kind === 'service' && hit.to) void navigateTo(localePath(hit.to as string))
  else if (hit.kind === 'parked') emit('parked', hit.station.m, hit.service)
  else if (hit.kind === 'screen') {
    if (hit.item.image_url && !hit.item.model_url)
      lightbox.open(hit.item.image_url, { title: describeService(hit.item.service).title, prompt: hit.item.text })
    else void openRequest(hit.item.request_id)
  }
}

onMounted(async () => {
  touch.value = matchMedia('(pointer: coarse)').matches
  try {
    const [lib] = await Promise.all([import('@/lib/fleet/space'), document.fonts.ready])
    if (gone || !host.value) return
    space = lib.createSpace(host.value, {
      t: (key, args) => t(key, args ?? {}),
      still: url => thumb(url, 960),
      calm: matchMedia('(prefers-reduced-motion: reduce)').matches,
      onHover: (hit) => { tip.value = hit?.tip ?? '' },
      onPick: pick,
      onView: (p) => { percent.value = p },
      onSound: () => { nowPlaying.value = uid },
      onStuck: item => void openRequest(item.request_id),
    })
    update()
    if (import.meta.dev) Object.assign(window, { fleetSpace: space })
  }
  catch (e) {
    console.error(e)
    failed.value = true
  }
})
onBeforeUnmount(() => { gone = true; space?.destroy() })
watch([stations, isDark, locale], update)
watch(nowPlaying, (who) => { if (who !== uid) space?.hush() })

function follow(e: PointerEvent) {
  const r = host.value!.getBoundingClientRect()
  const w = tipBox.value?.offsetWidth ?? 200
  at.value = { x: Math.max(8, Math.min(e.clientX - r.left + 14, r.width - w - 8)), y: Math.min(e.clientY - r.top + 18, r.height - 44) }
}
function key(e: KeyboardEvent) {
  const pan: Record<string, [number, number]> = { ArrowLeft: [-90, 0], ArrowRight: [90, 0], ArrowUp: [0, -140], ArrowDown: [0, 140] }
  if (pan[e.key]) space?.pan(...pan[e.key])
  else if (e.key === '+' || e.key === '=') space?.zoomBy(1.3)
  else if (e.key === '-') space?.zoomBy(0.77)
  else if (e.key === '0') space?.fit()
  else return
  e.preventDefault()
}
</script>

<template>
  <div class="relative overflow-hidden rounded-2xl border bg-[#e4e7ed] dark:bg-[#0b0d13]" data-testid="fleet-space">
    <p v-if="failed" class="grid size-full place-items-center p-6 text-center text-sm text-muted-foreground">{{ t('fleet.space.noWebgl') }}</p>
    <template v-else>
      <div
        ref="host" class="absolute inset-0 cursor-grab select-none outline-none active:cursor-grabbing focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
        tabindex="0" role="group" :aria-label="t('fleet.space.label')" @pointermove="follow" @keydown="key" @contextmenu.prevent
      />
      <p v-show="tip" ref="tipBox" class="pointer-events-none absolute left-0 top-0 max-w-[min(20rem,80%)] truncate rounded-lg bg-foreground px-2.5 py-1.5 text-sm font-medium text-background shadow-lg" :style="{ transform: `translate(${at.x}px, ${at.y}px)` }">{{ tip }}</p>
      <p class="pointer-events-none absolute bottom-3 left-4 hidden h-10 items-center text-xs text-muted-foreground md:flex">{{ t(touch ? 'fleet.space.touchHint' : 'fleet.space.hint') }}</p>
      <div class="absolute bottom-3 right-3 flex gap-2">
        <div class="flex overflow-hidden rounded-full border bg-background shadow-sm">
          <button type="button" class="grid size-10 place-items-center hover:bg-muted" :aria-label="t('fleet.space.left')" @click="space?.turn(-Math.PI / 4)"><RotateCcw class="size-4" /></button>
          <button type="button" class="grid size-10 place-items-center border-l hover:bg-muted" :aria-label="t('fleet.space.right')" @click="space?.turn(Math.PI / 4)"><RotateCw class="size-4" /></button>
        </div>
        <div class="flex overflow-hidden rounded-full border bg-background shadow-sm">
          <button type="button" class="grid size-10 place-items-center hover:bg-muted" :aria-label="t('fleet.map.out')" @click="space?.zoomBy(0.77)"><Minus class="size-4" /></button>
          <button type="button" class="grid h-10 place-items-center border-x px-3 text-xs font-medium tabular-nums hover:bg-muted" :aria-label="t('fleet.map.fit')" @click="space?.fit()"><span class="flex items-center gap-1.5"><Maximize class="size-3.5" />{{ percent }}%</span></button>
          <button type="button" class="grid size-10 place-items-center hover:bg-muted" :aria-label="t('fleet.map.in')" @click="space?.zoomBy(1.3)"><Plus class="size-4" /></button>
        </div>
      </div>
    </template>
  </div>
</template>
