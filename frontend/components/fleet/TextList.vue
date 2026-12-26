<script setup lang="ts">
// The same machines as plain text: nothing to decode, easy to copy or search.
import { Check, Copy } from 'lucide-vue-next'
import { prettyGpuModel } from '@/composables/useMachineForm'
import { describeService, gb, machineName, type FleetMachine, type FleetService } from '@/composables/useFleet'

const props = defineProps<{ machines: FleetMachine[] }>()
const emit = defineEmits<{ parked: [m: FleetMachine, s: FleetService] }>()
const { t } = useI18n()
const localePath = useLocalePath()

const hardware = (m: FleetMachine) => m.appearance.caption || (m.gpu ? prettyGpuModel(m.gpu.model) : t('fleet.cpuOnly'))
const memory = (m: FleetMachine) =>
  !m.online ? t('fleet.off') : t('fleet.list.memory', { used: gb(m.memory.used_gb), total: gb(m.memory.total_gb), free: gb(m.memory.free_gb) })
const size = (m: FleetMachine, s: FleetService) => (m.memory.kind === 'gpu' ? s.memory_gb : s.ram_gb)
const sizeText = (m: FleetMachine, s: FleetService) => (size(m, s) ? `${gb(size(m, s))} GB` : '–')
const status = (s: FleetService) =>
  t(`fleet.state.${s.state}`) + (s.fits === true ? `, ${t('fleet.fits')}` : s.fits === false ? `, ${t('fleet.noRoom')}` : '')

const copied = ref(false)
const asText = () => props.machines.map(m => [
  `${machineName(m)} (${hardware(m)}): ${memory(m)}`,
  ...m.services.map(s => `  - ${describeService(s).title}: ${t(`fleet.type.${s.type || 'other'}`)}, ${status(s)}, ${sizeText(m, s)}`),
  ...m.other.map(o => `  - ${o.name}: ${gb(o.memory_gb)} GB`),
].join('\n')).join('\n\n')
const copy = async () => {
  await navigator.clipboard.writeText(asText())
  copied.value = true
  setTimeout(() => (copied.value = false), 1500)
}
</script>

<template>
  <div class="space-y-6" data-testid="fleet-list">
    <Button variant="outline" size="sm" class="h-9 gap-2" @click="copy">
      <component :is="copied ? Check : Copy" class="size-4" /> {{ copied ? t('fleet.list.copied') : t('fleet.list.copy') }}
    </Button>
    <section v-for="m in machines" :key="`${m.provider_id}/${m.id}`">
      <h2 class="flex flex-wrap items-baseline gap-x-3 border-b pb-1.5">
        <span class="text-lg font-bold">{{ machineName(m) }}</span>
        <span class="text-sm text-muted-foreground">{{ hardware(m) }}</span>
        <span class="text-sm tabular-nums sm:ml-auto">{{ memory(m) }}</span>
      </h2>
      <ul class="divide-y">
        <li v-for="s in m.services" :key="s.deployment ?? s.name" class="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 py-2 text-sm sm:grid-cols-[minmax(0,2fr)_minmax(0,1fr)_minmax(0,1.3fr)_4rem]">
          <span class="min-w-0">
            <NuxtLink v-if="describeService(s).to && s.state !== 'parked'" :to="localePath(describeService(s).to!)" class="block w-fit max-w-full truncate py-1 font-medium underline-offset-4 hover:underline">{{ describeService(s).title }}</NuxtLink>
            <button v-else-if="s.state === 'parked'" type="button" class="block max-w-full truncate py-1 text-left font-medium underline-offset-4 hover:underline" @click="emit('parked', m, s)">{{ describeService(s).title }}</button>
            <span v-else class="block truncate font-medium">{{ describeService(s).title }}</span>
          </span>
          <span class="order-3 truncate text-muted-foreground max-sm:text-xs sm:order-none">{{ t(`fleet.type.${s.type || 'other'}`) }}</span>
          <span class="order-4 truncate text-muted-foreground max-sm:text-right max-sm:text-xs sm:order-none">{{ status(s) }}</span>
          <span class="text-right font-medium tabular-nums">{{ sizeText(m, s) }}</span>
        </li>
        <li v-for="o in m.other" :key="o.name" class="flex justify-between gap-4 py-2 text-sm text-muted-foreground">
          <span class="min-w-0 truncate">{{ o.name }}</span><span class="shrink-0 tabular-nums">{{ gb(o.memory_gb) }} GB</span>
        </li>
        <li v-if="!m.services.length && !m.other.length" class="py-2 text-sm text-muted-foreground">{{ t('fleet.nothing') }}</li>
      </ul>
    </section>
  </div>
</template>
