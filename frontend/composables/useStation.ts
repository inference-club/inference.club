// What a machine card shows, worked out once for the map and for the cards.
import { prettyGpuModel } from '@/composables/useMachineForm'
import {
  OTHER_COLOR, creationsOf, describeService, gb, lookFor, type FleetMachine, type FleetService,
} from '@/composables/useFleet'
import { brandFor, logoSrc } from '@/lib/fleet/brands'

export function useStation(machine: () => FleetMachine) {
  const { t } = useI18n()
  const m = computed(machine)
  const look = computed(() => lookFor(m.value))
  const isGpu = computed(() => m.value.memory.kind === 'gpu')
  const active = ref<string | null>(null)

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

  return { m, look, active, rows, up, parked, others, layers, items, memoryLabel, rest, subtitle }
}
