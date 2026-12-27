<script setup lang="ts">
// The dashboard's front page for anyone with machines: a map you can move
// around in, the same thing in 3D, the machines as cards, or plain text.
import { AlignLeft, Box, LayoutGrid, Map as MapIcon } from 'lucide-vue-next'
import { useElementSize } from '@vueuse/core'
import { lookFor, machineName, gb, type FleetMachine, type FleetService } from '@/composables/useFleet'

const props = defineProps<{ machines: FleetMachine[]; live: boolean }>()
const emit = defineEmits<{ changed: [] }>()
const { t } = useI18n()

type View = 'map' | 'space' | 'cards' | 'list'
const VIEWS = [
  { key: 'map', icon: MapIcon }, { key: 'space', icon: Box }, { key: 'cards', icon: LayoutGrid }, { key: 'list', icon: AlignLeft },
] as const
// Cards until we know the screen, so the first paint is right on a phone.
const view = ref<View>('cards')
const KEY = 'fleet-view'
onMounted(() => {
  const saved = localStorage.getItem(KEY) as View | null
  view.value = saved && VIEWS.some(v => v.key === saved) ? saved : window.innerWidth >= 1024 ? 'map' : 'cards'
})
const pick = (v: View) => { view.value = v; localStorage.setItem(KEY, v) }

// Working machines first, biggest memory first.
const sorted = computed(() => [...props.machines].sort((a, b) =>
  Number(b.online) - Number(a.online)
  || Number(b.memory.kind === 'gpu') - Number(a.memory.kind === 'gpu')
  || (b.memory.total_gb ?? 0) - (a.memory.total_gb ?? 0)
  || a.id.localeCompare(b.id)))

// Try each column count and keep the one that shows everything largest.
const COLUMN = 440
const GAP = 36
const height = (m: FleetMachine) => {
  const parked = m.services.filter(s => s.state === 'parked').length
  const rows = (m.services.length - parked) * 70 + (m.other.length ? 52 : 0) + (parked ? 32 + Math.ceil(parked / 4) * 60 : 0)
  return 280 + Math.max(rows, (m.memory.total_gb ?? 0) * 2.7 + 56)
}
const mapBox = ref<HTMLElement | null>(null)
const { width: mapWidth, height: mapHeight } = useElementSize(mapBox)
const layout = (n: number) => {
  const cols = Array.from({ length: n }, () => ({ h: 0, items: [] as FleetMachine[] }))
  for (const m of [...sorted.value].sort((a, b) => height(b) - height(a))) {
    const col = cols.reduce((a, b) => (b.h < a.h ? b : a))
    col.items.push(m)
    col.h += height(m) + GAP
  }
  const scale = Math.min(
    (mapWidth.value || 1200) / (n * (COLUMN + GAP)), (mapHeight.value || 700) / Math.max(...cols.map(c => c.h)))
  return { scale, cols: cols.map(c => c.items) }
}
const columns = computed(() =>
  Array.from({ length: Math.min(6, sorted.value.length) }, (_, i) => layout(i + 1))
    .reduce((a, b) => (b.scale > a.scale ? b : a)).cols)

const on = computed(() => props.machines.filter(m => m.online))
const gpus = computed(() => on.value.filter(m => m.memory.kind === 'gpu'))
const sum = (k: 'total_gb' | 'used_gb') => gpus.value.reduce((n, m) => n + (m.memory[k] ?? 0), 0)
const running = computed(() => props.machines.flatMap(m => m.services).filter(s => s.state === 'running').length)
const parkedCount = computed(() => props.machines.flatMap(m => m.services).filter(s => s.state === 'parked').length)
const fill = (m: FleetMachine) => (m.online && m.memory.total_gb ? Math.min(100, ((m.memory.used_gb ?? 0) / m.memory.total_gb) * 100) : 0)

const map = ref<{ focus: (el: HTMLElement) => void } | null>(null)
const key = (m: FleetMachine) => `${m.provider_id}-${m.id}`
const jump = (m: FleetMachine) => {
  const el = document.getElementById(`machine-${key(m)}`)
  if (!el) return
  if (view.value === 'map') map.value?.focus(el)
  else el.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

const editing = ref<FleetMachine | null>(null)
const editOpen = ref(false)
const edit = (m: FleetMachine) => { editing.value = m; editOpen.value = true }
const chosen = ref<{ m: FleetMachine; s: FleetService } | null>(null)
const parkedOpen = ref(false)
const showParked = (m: FleetMachine, s: FleetService) => { chosen.value = { m, s }; parkedOpen.value = true }
</script>

<template>
  <div class="flex min-w-0 flex-col gap-3" data-testid="fleet-home">
    <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
      <div class="min-w-0 flex-1 basis-56">
        <h1 class="text-xl font-bold sm:text-2xl">{{ t('fleet.title') }}</h1>
        <p class="text-sm text-muted-foreground">
          {{ t('fleet.summary', { on: on.length, all: machines.length, running, parked: parkedCount }) }}
          <span v-if="gpus.length" class="tabular-nums">{{ t('fleet.memorySummary', { used: gb(sum('used_gb')), total: gb(sum('total_gb')) }) }}</span>
        </p>
      </div>
      <div class="flex rounded-full border bg-muted/50 p-1" role="group" :aria-label="t('fleet.view.label')">
        <button v-for="v in VIEWS" :key="v.key" type="button" class="inline-flex h-9 items-center gap-1.5 rounded-full px-3 text-sm font-medium" :class="view === v.key ? 'bg-background shadow-sm' : 'text-muted-foreground hover:text-foreground'" :aria-pressed="view === v.key" :data-testid="`view-${v.key}`" @click="pick(v.key)">
          <component :is="v.icon" class="size-4" />{{ t(`fleet.view.${v.key}`) }}
        </button>
      </div>
    </div>
    <p v-if="!live" class="rounded-lg bg-amber-500/10 px-3 py-2 text-sm text-amber-800 dark:text-amber-300">{{ t('fleet.notLive') }}</p>

    <!-- Everything at a glance; tap one to go to it. -->
    <ul v-if="view === 'cards'" class="grid grid-cols-4 gap-1.5 sm:flex sm:flex-wrap sm:gap-2">
      <li v-for="m in sorted" :key="key(m)" class="min-w-0 sm:w-24">
        <button type="button" class="flex w-full min-w-0 flex-col items-center gap-1 rounded-xl border bg-card px-0.5 pb-1.5 pt-1 hover:border-foreground/30" :aria-label="t('fleet.goTo', { name: machineName(m) })" @click="jump(m)">
          <span class="h-11 w-full"><FleetIsoMachine :look="lookFor(m)" :online="m.online" /></span>
          <span class="max-w-full truncate text-xs font-semibold leading-none">{{ machineName(m) }}</span>
          <span class="h-1.5 w-4/5 overflow-hidden rounded-full bg-muted"><span class="block h-full rounded-full bg-sky-500" :style="{ width: `${fill(m)}%` }" /></span>
          <span class="max-w-full truncate text-2xs leading-none text-muted-foreground">{{ m.online ? t('fleet.gbFree', { gb: gb(m.memory.free_gb) }) : t('fleet.off') }}</span>
        </button>
      </li>
    </ul>

    <div v-if="view === 'map'" ref="mapBox" class="h-[calc(100dvh-13.5rem)] min-h-[440px]">
    <FleetMap ref="map" :columns="columns.length" class="size-full">
      <div v-for="(col, i) in columns" :key="i" class="flex w-[440px] shrink-0 flex-col gap-9">
        <FleetMapStation v-for="m in col" :id="`machine-${key(m)}`" :key="key(m)" :machine="m" @edit="edit(m)" @focus="jump(m)" @parked="showParked(m, $event)" />
      </div>
    </FleetMap>
    </div>
    <LazyFleetSpace v-else-if="view === 'space'" :machines="sorted" class="h-[calc(100dvh-13.5rem)] min-h-[440px]" @parked="showParked" />
    <div v-else-if="view === 'cards'" class="grid items-start gap-5 md:grid-cols-2 2xl:grid-cols-3">
      <FleetStation v-for="m in sorted" :id="`machine-${key(m)}`" :key="key(m)" class="scroll-mt-16" :machine="m" @edit="edit(m)" @focus="jump(m)" @parked="showParked(m, $event)" />
    </div>
    <FleetTextList v-else :machines="sorted" @parked="showParked" />

    <FleetMachineEditor v-model:open="editOpen" :machine="editing" />
    <FleetParkedSheet v-model:open="parkedOpen" :machine="chosen?.m ?? null" :service="chosen?.s ?? null" @changed="emit('changed')" />
  </div>
</template>
