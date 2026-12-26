<script setup lang="ts">
// A machine on the map: the same facts as its card, cut to what reads from far
// away. Big names, big numbers, logos for the rest. Details live in Cards.
import { Paintbrush } from 'lucide-vue-next'
import { OTHER_COLOR, gb, machineName, type FleetMachine, type FleetService } from '@/composables/useFleet'

const props = defineProps<{ machine: FleetMachine }>()
const emit = defineEmits<{ edit: []; parked: [service: FleetService]; focus: [] }>()
const { t } = useI18n()
const Link = resolveComponent('NuxtLink')
const localePath = useLocalePath()
const { m, look, active, up, parked, others, layers, items, memoryLabel, subtitle } = useStation(() => props.machine)

const helpers = computed(() => ({
  gb: others.value.reduce((n, o) => n + o.memory_gb, 0),
  names: others.value.map(o => `${o.title} ${gb(o.memory_gb)} GB`).join(', '),
  logos: others.value.slice(0, 4),
}))
const parkedHint = (r: { title: string; size: number | null; s: FleetService }) =>
  [r.title, r.size ? t('fleet.needs', { gb: gb(r.size) }) : t('fleet.sizeUnknown'),
    r.s.fits === true ? t('fleet.fits') : ''].filter(Boolean).join(' · ')
</script>

<template>
  <section
    class="station relative rounded-[28px] border-2 bg-card p-5 text-card-foreground"
    :aria-label="machineName(m)" :data-testid="`station-${m.id}`"
  >
    <header class="flex items-start gap-3">
      <button type="button" class="min-w-0 flex-1 text-left" @click="emit('focus')">
        <span class="flex items-center gap-2.5">
          <span class="size-4 shrink-0 rounded-full" :class="m.online ? 'bg-emerald-500' : 'bg-muted-foreground/40'" />
          <span class="truncate text-4xl font-bold leading-tight">{{ machineName(m) }}</span>
        </span>
        <span class="block truncate text-lg leading-snug text-muted-foreground">{{ subtitle }}</span>
      </button>
      <p v-if="m.online && m.memory.free_gb !== null" class="shrink-0 text-right">
        <span class="block text-4xl font-bold leading-tight tabular-nums">{{ gb(m.memory.free_gb) }} GB</span>
        <span class="block text-lg leading-snug text-muted-foreground">{{ t('fleet.freeOf', { total: gb(m.memory.total_gb) }) }}</span>
      </p>
      <p v-else-if="!m.online" class="shrink-0 rounded-full bg-muted px-4 py-1.5 text-xl font-semibold text-muted-foreground">{{ t('fleet.off') }}</p>
    </header>

    <div class="mt-2 grid grid-cols-[116px_minmax(0,1fr)] items-center gap-x-4 gap-y-4">
      <div class="relative flex h-36 items-end justify-center">
        <FleetIsoMachine :look="look" :online="m.online" :label="machineName(m)" />
        <button type="button" class="absolute -left-2 -top-1 grid size-11 place-items-center rounded-full text-muted-foreground hover:bg-muted hover:text-foreground" :aria-label="t('fleet.edit.open', { name: machineName(m) })" @click="emit('edit')">
          <Paintbrush class="size-5" />
        </button>
      </div>
      <FleetScreen v-if="items.length" bare :items="items" :online="m.online" />
      <span v-else />

      <div class="self-end justify-self-center" :title="memoryLabel">
        <FleetMemoryTank v-if="m.memory.total_gb" :total-gb="m.memory.total_gb" :layers="m.online ? layers : []" :px-per-gb="2.7" :active="active" @hover="active = $event" />
      </div>
      <div class="flex min-w-0 flex-col gap-2 self-start">
        <component
          :is="r.to ? Link : 'div'" v-for="r in up" :key="r.s.name" v-bind="r.to ? { to: localePath(r.to) } : {}"
          class="group flex min-h-15 min-w-0 items-center gap-2.5 rounded-2xl border-2 bg-background px-2 py-1 transition-colors hover:border-foreground/40"
          :class="active === r.s.name ? 'border-foreground/50' : ''" :data-testid="`service-${r.s.name}`"
          @pointerenter="active = r.s.name" @pointerleave="active = null"
        >
          <span class="h-9 w-2 shrink-0 rounded-full" :style="{ background: r.s.state === 'running' || r.s.state === 'external' ? r.color : 'var(--border)' }" />
          <FleetBrandLogo :src="r.logo" :alt="r.maker" :size="36" />
          <span class="line-clamp-2 min-w-0 flex-1 text-xl font-semibold leading-[1.1] [overflow-wrap:anywhere] group-hover:underline">{{ r.title }}</span>
          <span v-if="r.size && r.s.state === 'running'" class="shrink-0 text-xl font-bold tabular-nums">{{ gb(r.size) }}<span class="ml-0.5 text-sm font-medium text-muted-foreground">GB</span></span>
        </component>

        <div v-if="others.length" class="flex min-h-11 items-center gap-3 px-3" role="img" :title="helpers.names" :aria-label="helpers.names">
          <span class="h-7 w-2 shrink-0 rounded-full" :style="{ background: OTHER_COLOR }" />
          <span class="flex min-w-0 flex-1 gap-1.5"><FleetBrandLogo v-for="o in helpers.logos" :key="o.name" :src="o.logo" :size="30" /></span>
          <span class="shrink-0 text-xl font-semibold tabular-nums text-muted-foreground">{{ gb(helpers.gb) }}<span class="ml-0.5 text-sm font-medium">GB</span></span>
        </div>

        <template v-if="parked.length">
          <p class="px-1 pt-1 text-base font-medium leading-none text-muted-foreground">{{ t('fleet.parked') }}</p>
          <div class="flex flex-wrap gap-2">
            <button
              v-for="r in parked" :key="r.s.deployment ?? r.s.name" type="button"
              class="relative grid size-13 place-items-center rounded-2xl border-2 border-dashed hover:border-foreground/40 hover:bg-background"
              :title="parkedHint(r)" :aria-label="parkedHint(r)" :data-testid="`parked-${r.s.deployment}`" @click="emit('parked', r.s)"
            >
              <FleetBrandLogo :src="r.logo" :alt="r.maker" :size="34" class="opacity-75" />
              <span v-if="r.s.fits" class="absolute -right-1.5 -top-1.5 size-4 rounded-full border-2 border-card bg-emerald-500" />
            </button>
          </div>
        </template>
        <p v-if="!up.length && !parked.length && !others.length" class="px-1 text-lg text-muted-foreground">{{ t('fleet.nothing') }}</p>
      </div>
    </div>
  </section>
</template>

<style scoped>
/* A thick lower edge: the card is a slab the machine stands on. */
.station { box-shadow: 0 9px 0 -1px var(--border), 0 18px 26px -14px rgb(0 0 0 / 0.35); }
</style>
