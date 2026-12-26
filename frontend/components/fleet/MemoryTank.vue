<script setup lang="ts">
// A machine's memory as a glass tank, drawn at one scale for every machine, so a
// tank five times taller really holds five times as much. Each layer is one
// program, thickest at the bottom.
import { ISO_X, ISO_Y, shade } from '@/lib/fleet/hardware'

export interface TankLayer { key: string; gb: number; color: string; label: string }

const props = withDefaults(defineProps<{
  totalGb: number
  layers: TankLayer[]
  pxPerGb?: number
  active?: string | null
}>(), { pxPerGb: 3.3, active: null })
const emit = defineEmits<{ hover: [key: string | null] }>()

const S = 46
const HW = S * ISO_X
const HD = S * ISO_Y
const height = computed(() => Math.max(props.totalGb * props.pxPerGb, 26))
const view = computed(() => `${-HW - 3} ${-HD * 2 - height.value - 3} ${HW * 2 + 6} ${HD * 2 + height.value + 6}`)

const poly = (...p: number[][]) => p.map(q => q.map(v => v.toFixed(1)).join(',')).join(' ')
const left = (z0: number, z1: number) => poly([-HW, -HD - z0], [0, -z0], [0, -z1], [-HW, -HD - z1])
const right = (z0: number, z1: number) => poly([0, -z0], [HW, -HD - z0], [HW, -HD - z1], [0, -z1])
const lid = (z: number) => poly([0, -z], [HW, -HD - z], [0, -HD * 2 - z], [-HW, -HD - z])

const blocks = computed(() => {
  let z = 0
  const scale = height.value / props.totalGb
  return [...props.layers].sort((a, b) => b.gb - a.gb).map((l) => {
    const z0 = z
    // Never overfill: rounding can put the parts a hair above the whole.
    z = Math.min(z + Math.max(l.gb * scale, 1.5), height.value)
    return { ...l, z0, z1: z }
  })
})
</script>

<template>
  <svg :viewBox="view" :style="{ width: `${HW * 2 + 6}px`, maxWidth: '100%' }" class="block overflow-visible" aria-hidden="true">
    <polygon :points="lid(0)" class="fill-foreground/10" />
    <polygon :points="poly([-HW, -HD], [0, -HD * 2], [0, -HD * 2 - height], [-HW, -HD - height])" class="fill-foreground/[0.04]" />
    <polygon :points="poly([HW, -HD], [0, -HD * 2], [0, -HD * 2 - height], [HW, -HD - height])" class="fill-foreground/[0.07]" />
    <g
      v-for="b in blocks" :key="b.key"
      class="transition-opacity duration-150"
      :opacity="active && active !== b.key ? 0.35 : 1"
      @pointerenter="emit('hover', b.key)" @pointerleave="emit('hover', null)"
    >
      <title>{{ b.label }}</title>
      <polygon :points="left(b.z0, b.z1)" :fill="b.color" />
      <polygon :points="right(b.z0, b.z1)" :fill="shade(b.color, -0.24)" />
      <polygon :points="lid(b.z1)" :fill="shade(b.color, 0.32)" />
    </g>
    <g fill="none" class="stroke-foreground/45" stroke-width="1.4" stroke-linejoin="round">
      <polygon :points="left(0, height)" />
      <polygon :points="right(0, height)" />
      <polygon :points="lid(height)" />
    </g>
    <polygon :points="poly([-HW + 5, -HD + 3 - 4], [-HW + 10, -HD + 6 - 4], [-HW + 10, -HD + 6 - height + 4], [-HW + 5, -HD + 3 - height + 4])" fill="#fff" opacity="0.28" />
  </svg>
</template>
