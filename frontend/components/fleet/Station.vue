<script setup lang="ts">
// One machine: its cartoon, a screen with what it made, its memory tank, and a
// row per program. A running model's row opens its playground.
import { ChevronRight, Paintbrush } from 'lucide-vue-next'
import { prettyGpuModel } from '@/composables/useMachineForm'
import {
  OTHER_COLOR, creationsOf, describeService, gb, lookFor, machineName, type FleetMachine, type FleetService,
} from '@/composables/useFleet'
import { brandFor, logoSrc } from '@/lib/fleet/brands'

const props = defineProps<{ machine: FleetMachine }>()
const emit = defineEmits<{ edit: []; parked: [service: FleetService]; focus: [] }>()
const { t } = useI18n()
const Link = resolveComponent('NuxtLink')
const localePath = useLocalePath()

const m = computed(() => props.machine)
const look = computed(() => lookFor(m.value))
const isGpu = computed(() => m.value.memory.kind === 'gpu')
const active = ref<string | null>(null)
const screen = ref<{ show: (id: string) => void } | null>(null)

const size = (s: FleetService) => (isGpu.value ? s.memory_gb : s.ram_gb)
const rows = computed(() => m.value.services.map(s => ({ s, ...describeService(s), size: size(s) })))
const up = computed(() => rows.value.filter(r => r.s.state !== 'parked'))
const parked = computed(() => rows.value.filter(r => r.s.state === 'parked'))
const others = computed(() => m.value.other.map((o) => {
  const b = brandFor(o.name)
  return { ...o, title: b?.title || o.name, logo: b ? logoSrc(b.logo) : null }
}))

const layers = computed(() => {
  const out = up.value
    .filter(r => r.s.state === 'running' && r.size)
    .map(r => ({ key: r.s.name, gb: r.size!, color: r.color, label: `${r.title}: ${gb(r.size)} GB` }))
  for (const o of others.value)
    out.push({ key: `other:${o.name}`, gb: o.memory_gb, color: OTHER_COLOR, label: `${o.title}: ${gb(o.memory_gb)} GB` })
  const rest = (m.value.memory.used_gb ?? 0) - out.reduce((n, l) => n + l.gb, 0)
  if (rest > 0.4) out.push({ key: 'rest', gb: rest, color: '#5d6678', label: `${t('fleet.system')}: ${gb(rest)} GB` })
  return out
})
const items = computed(() => creationsOf(m.value))
const memoryLabel = computed(() =>
  t(isGpu.value ? (m.value.gpu?.unified ? 'fleet.sharedMemory' : 'fleet.gpuMemory') : 'fleet.ram'))
const rest = computed(() => (m.value.online ? layers.value.find(l => l.key === 'rest') : undefined))

const subtitle = computed(() =>
  look.value.caption || (m.value.gpu ? prettyGpuModel(m.value.gpu.model) : t('fleet.cpuOnly')))
const stateLabel = (s: FleetService) =>
  s.state === 'running' ? t(`fleet.type.${s.type || 'other'}`) : t(`fleet.state.${s.state}`)
const preview = (s: FleetService) => {
  const c = s.latest[0]
  return c ? thumb(c.image_url || c.video_url || c.cover_url, 160) : ''
}
</script>

<template>
  <section
    class="station @container relative flex min-w-0 flex-col rounded-3xl border-2 bg-card p-4 text-card-foreground"
    :aria-label="machineName(m)" :data-testid="`station-${m.id}`"
  >
    <header class="flex items-start gap-2">
      <button type="button" class="min-w-0 flex-1 text-left" @click="emit('focus')">
        <span class="flex items-center gap-2">
          <span class="size-2.5 shrink-0 rounded-full" :class="m.online ? 'bg-emerald-500' : 'bg-muted-foreground/40'" />
          <span class="truncate text-xl font-bold leading-tight @[400px]:text-2xl">{{ machineName(m) }}</span>
        </span>
        <span class="block truncate text-xs text-muted-foreground @[400px]:text-sm">{{ subtitle }}</span>
      </button>
      <p v-if="m.online && m.memory.total_gb" class="shrink-0 text-right">
        <span class="block text-xl font-bold leading-tight tabular-nums @[400px]:text-2xl">{{ gb(m.memory.free_gb) }} GB</span>
        <span class="block text-xs text-muted-foreground">
          {{ t(m.memory.measured ? 'fleet.freeOf' : 'fleet.aboutFreeOf', { total: gb(m.memory.total_gb) }) }}
        </span>
      </p>
      <p v-else class="shrink-0 rounded-full bg-muted px-2.5 py-1 text-xs font-medium text-muted-foreground">{{ t('fleet.off') }}</p>
      <button type="button" class="-mr-1 -mt-1 grid size-9 shrink-0 place-items-center rounded-full text-muted-foreground hover:bg-muted hover:text-foreground" :aria-label="t('fleet.edit.open', { name: machineName(m) })" @click="emit('edit')">
        <Paintbrush class="size-4" />
      </button>
    </header>

    <!-- Wide: machine and tank on the left, screen and programs on the right.
         Narrow (phones): machine beside screen, a flat memory bar, then full-width rows. -->
    <div class="station-body mt-1 flex-1" :class="items.length ? '' : 'no-screen'">
      <div class="area-machine flex h-28 items-end justify-center @[400px]:h-40">
        <FleetIsoMachine :look="look" :online="m.online" :label="machineName(m)" />
      </div>
      <FleetScreen v-if="items.length" ref="screen" class="area-screen" :items="items" :online="m.online" />
      <p v-else class="area-screen self-center text-xs text-muted-foreground @[400px]:hidden">{{ m.online ? t('fleet.screen.empty') : t('fleet.screen.off') }}</p>

      <div v-if="m.memory.total_gb" class="area-tank">
        <div class="hidden flex-col items-center @[400px]:flex">
          <FleetMemoryTank :total-gb="m.memory.total_gb" :layers="m.online ? layers : []" :active="active" @hover="active = $event" />
          <p class="mt-1 text-center text-2xs leading-tight text-muted-foreground">
            {{ memoryLabel }}<br><span class="tabular-nums">{{ gb(m.memory.total_gb) }} GB</span>
          </p>
        </div>
        <div class="@[400px]:hidden">
          <div class="flex h-5 overflow-hidden rounded-md bg-muted ring-1 ring-inset ring-border" role="img" :aria-label="memoryLabel">
            <span v-for="l in (m.online ? layers : [])" :key="l.key" class="h-full border-r border-background/60 last:border-0" :style="{ width: `${(l.gb / m.memory.total_gb) * 100}%`, background: l.color }" />
          </div>
          <p class="mt-1 flex justify-between text-2xs text-muted-foreground"><span>{{ memoryLabel }}</span><span class="tabular-nums">{{ gb(m.memory.total_gb) }} GB</span></p>
        </div>
      </div>

      <div class="area-rows flex min-w-0 flex-col gap-1.5">
        <div
          v-for="r in up" :key="r.s.name"
          class="flex min-w-0 items-center rounded-xl border bg-background transition-colors hover:border-foreground/30"
          :class="active === r.s.name ? 'border-foreground/40' : ''"
          @pointerenter="active = r.s.name" @pointerleave="active = null"
        >
          <component
            :is="r.to ? Link : 'div'" v-bind="r.to ? { to: localePath(r.to) } : {}"
            class="group flex min-h-12 min-w-0 flex-1 items-center gap-2.5 py-1.5 pl-2 pr-2" :data-testid="`service-${r.s.name}`"
          >
            <span class="h-8 w-1.5 shrink-0 rounded-full" :style="{ background: r.s.state === 'running' ? r.color : 'var(--border)' }" />
            <FleetBrandLogo :src="r.logo" :alt="r.maker" :size="32" />
            <span class="min-w-0 flex-1">
              <span class="block truncate text-sm font-semibold leading-tight @[400px]:text-base @[400px]:leading-tight group-hover:underline">{{ r.title }}</span>
              <span class="block truncate text-xs text-muted-foreground">{{ stateLabel(r.s) }}<template v-if="r.maker && r.maker !== r.title"> · {{ r.maker }}</template></span>
            </span>
            <span v-if="r.size && r.s.state === 'running'" class="shrink-0 text-xs font-semibold tabular-nums @[400px]:text-sm">{{ gb(r.size) }} GB</span>
            <ChevronRight v-if="r.to && !preview(r.s)" class="-mr-1 size-4 shrink-0 text-muted-foreground" />
          </component>
          <button
            v-if="preview(r.s)" type="button" class="mr-1.5 size-10 shrink-0 overflow-hidden rounded-lg bg-muted ring-1 ring-border"
            :aria-label="t('fleet.showLatest', { name: r.title })" @click="screen?.show(r.s.latest[0].id)"
          >
            <img :src="preview(r.s)" alt="" loading="lazy" class="size-full object-cover">
          </button>
        </div>

        <div v-for="o in others" :key="o.name" class="flex min-h-9 min-w-0 items-center gap-2.5 px-2" @pointerenter="active = `other:${o.name}`" @pointerleave="active = null">
          <span class="h-5 w-1.5 shrink-0 rounded-full" :style="{ background: OTHER_COLOR }" />
          <FleetBrandLogo :src="o.logo" :size="22" />
          <span class="min-w-0 flex-1 truncate text-xs text-muted-foreground">{{ o.title }}</span>
          <span class="shrink-0 text-xs tabular-nums text-muted-foreground">{{ gb(o.memory_gb) }} GB</span>
        </div>
        <div v-if="rest" class="flex min-h-7 min-w-0 items-center gap-2.5 px-2">
          <span class="h-4 w-1.5 shrink-0 rounded-full bg-[#5d6678]" />
          <span class="min-w-0 flex-1 truncate text-xs text-muted-foreground">{{ t('fleet.system') }}</span>
          <span class="shrink-0 text-xs tabular-nums text-muted-foreground">{{ gb(rest.gb) }} GB</span>
        </div>

        <template v-if="parked.length">
          <p class="mt-1.5 px-1 text-xs font-medium text-muted-foreground">{{ t('fleet.parked') }}</p>
          <button
            v-for="r in parked" :key="r.s.deployment ?? r.s.name" type="button"
            class="flex min-h-11 min-w-0 items-center gap-2.5 rounded-xl border border-dashed px-2 py-1 text-left hover:border-foreground/40 hover:bg-background"
            :data-testid="`parked-${r.s.deployment}`" @click="emit('parked', r.s)"
          >
            <FleetBrandLogo :src="r.logo" :alt="r.maker" :size="26" class="opacity-70" />
            <span class="min-w-0 flex-1">
              <span class="block truncate text-xs font-medium @[400px]:text-sm">{{ r.title }}</span>
              <span class="block truncate text-2xs text-muted-foreground">{{ t(`fleet.type.${r.s.type || 'other'}`) }}</span>
            </span>
            <span class="shrink-0 text-right text-2xs leading-tight">
              <span class="block font-semibold tabular-nums">{{ r.size ? t('fleet.needs', { gb: gb(r.size) }) : t('fleet.sizeUnknown') }}</span>
              <span v-if="r.s.fits === true" class="block text-emerald-600 dark:text-emerald-400">{{ t('fleet.fits') }}</span>
              <span v-else-if="r.s.fits === false" class="block text-amber-700 dark:text-amber-400">{{ t('fleet.short', { gb: gb((r.size ?? 0) - (m.memory.free_gb ?? 0)) }) }}</span>
            </span>
          </button>
        </template>
        <p v-if="!rows.length && !others.length" class="px-1 text-xs text-muted-foreground">{{ t('fleet.nothing') }}</p>
      </div>
    </div>
  </section>
</template>

<style scoped>
.station-body {
  display: grid;
  gap: 0.75rem;
  grid-template: 'machine screen' auto 'tank tank' auto 'rows rows' auto / 104px minmax(0, 1fr);
}
@container (min-width: 400px) {
  .station-body {
    column-gap: 1.1rem;
    align-items: start;
    grid-template: 'machine screen' auto 'tank rows' auto / 120px minmax(0, 1fr);
  }
  /* Nothing to show: the programs move up beside the machine. */
  .station-body.no-screen { grid-template: 'machine rows' auto 'tank rows' 1fr / 120px minmax(0, 1fr); }
  .no-screen .area-screen { display: none; }
}
.area-machine { grid-area: machine; }
.area-screen { grid-area: screen; }
.area-tank { grid-area: tank; }
.area-rows { grid-area: rows; }

/* A thick lower edge: the card is a slab the machine stands on. */
.station { box-shadow: 0 7px 0 -1px var(--border), 0 16px 24px -14px rgb(0 0 0 / 0.35); }
</style>
