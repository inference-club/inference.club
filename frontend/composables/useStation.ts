// What a machine card shows, worked out once for the map and for the cards.
import { prettyGpuModel } from '@/composables/useMachineForm'
import {
  OTHER_COLOR, creationsOf, describeService, gb, lookFor, type FleetMachine, type FleetService,
} from '@/composables/useFleet'
import { brandFor, logoSrc } from '@/lib/fleet/brands'

type Translate = (key: string) => string

/** Everything a machine shows, as plain data. */
export function stationFacts(m: FleetMachine, t: Translate) {
  const look = lookFor(m)
  const isGpu = m.memory.kind === 'gpu'
  const size = (s: FleetService) => (isGpu ? s.memory_gb : s.ram_gb)
  const rows = m.services.map(s => ({ s, ...describeService(s), size: size(s) }))
  const up = rows.filter(r => r.s.state !== 'parked')
  const parked = rows.filter(r => r.s.state === 'parked')
  const others = m.other.map((o) => {
    const b = brandFor(o.name)
    return { ...o, title: b?.title || o.name, logo: b ? logoSrc(b.logo) : null }
  })

  const layers = up
    .filter(r => r.s.state === 'running' && r.size)
    .map(r => ({ key: r.s.name, gb: r.size!, color: r.color, label: `${r.title}: ${gb(r.size)} GB` }))
  for (const o of others)
    layers.push({ key: `other:${o.name}`, gb: o.memory_gb, color: OTHER_COLOR, label: `${o.title}: ${gb(o.memory_gb)} GB` })
  const rest = (m.memory.used_gb ?? 0) - layers.reduce((n, l) => n + l.gb, 0)
  if (rest > 0.4) layers.push({ key: 'rest', gb: rest, color: '#5d6678', label: `${t('fleet.system')}: ${gb(rest)} GB` })

  return {
    look, isGpu, rows, up, parked, others, layers,
    items: creationsOf(m),
    subtitle: look.caption || (m.gpu ? prettyGpuModel(m.gpu.model) : t('fleet.cpuOnly')),
  }
}

export function useStation(machine: () => FleetMachine) {
  const { t } = useI18n()
  const m = computed(machine)
  const facts = computed(() => stationFacts(m.value, t))
  const pick = <K extends keyof ReturnType<typeof stationFacts>>(k: K) => computed(() => facts.value[k])
  const active = ref<string | null>(null)
  const layers = pick('layers')
  const memoryLabel = computed(() =>
    t(facts.value.isGpu ? (m.value.gpu?.unified ? 'fleet.sharedMemory' : 'fleet.gpuMemory') : 'fleet.ram'))
  const rest = computed(() => (m.value.online ? layers.value.find(l => l.key === 'rest') : undefined))

  return {
    m, active, layers, memoryLabel, rest,
    look: pick('look'), rows: pick('rows'), up: pick('up'), parked: pick('parked'),
    others: pick('others'), items: pick('items'), subtitle: pick('subtitle'),
  }
}
