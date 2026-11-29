<script setup lang="ts">
// A typographic poster: a few words set large on a flat colour. Used for the
// names of things running in the room. Names only, no logos.
import * as THREE from 'three'
import { onBeforeUnmount, onMounted, shallowRef } from 'vue'

const props = withDefaults(defineProps<{
  position: [number, number, number]
  rotation?: [number, number, number]
  size?: [number, number]
  /** Lines of text, top to bottom. The first is the largest. */
  lines: string[]
  bg?: string
  fg?: string
  accent?: string
  /** How the lines are set. */
  variant?: 'stack' | 'headline'
}>(), {
  rotation: () => [0, 0, 0],
  size: () => [0.9, 1.2],
  bg: '#0f172a',
  fg: '#f8fafc',
  accent: '#f59e0b',
  variant: 'headline',
})

const tex = shallowRef<THREE.CanvasTexture | null>(null)

onMounted(() => {
  const W = 512
  const H = Math.round((W * props.size[1]) / props.size[0])
  const c = document.createElement('canvas')
  c.width = W
  c.height = H
  const g = c.getContext('2d')!
  g.fillStyle = props.bg
  g.fillRect(0, 0, W, H)
  g.textAlign = 'center'
  g.textBaseline = 'middle'
  const fit = (text: string, size: number, weight = 800) => {
    // Shrink until the line fits the poster's width.
    let px = size
    do { g.font = `${weight} ${px}px Inter, system-ui, sans-serif`; px -= 4 } while (g.measureText(text).width > W * 0.84 && px > 20)
  }
  if (props.variant === 'stack') {
    // Equal lines, alternating colours, with a rule between.
    const step = (H * 0.8) / props.lines.length
    props.lines.forEach((line, i) => {
      fit(line, step * 0.62)
      g.fillStyle = i % 2 ? props.accent : props.fg
      g.fillText(line, W / 2, H * 0.1 + step * (i + 0.5))
    })
  } else {
    fit(props.lines[0] ?? '', W * 0.42, 900)
    g.fillStyle = props.fg
    g.fillText(props.lines[0] ?? '', W / 2, H * 0.42)
    g.fillStyle = props.accent
    g.fillRect(W * 0.3, H * 0.6, W * 0.4, Math.max(6, H * 0.012))
    props.lines.slice(1).forEach((line, i) => {
      fit(line, W * 0.1, 700)
      g.fillStyle = props.accent
      g.fillText(line, W / 2, H * (0.72 + i * 0.1))
    })
  }
  const t = new THREE.CanvasTexture(c)
  t.colorSpace = THREE.SRGBColorSpace
  t.anisotropy = 8
  tex.value = t
})
onBeforeUnmount(() => {
  tex.value?.dispose()
  tex.value = null
})
</script>

<template>
  <TresGroup :position="position" :rotation="rotation">
    <TresMesh>
      <TresBoxGeometry :args="[size[0], size[1], 0.02]" />
      <TresMeshStandardMaterial :color="bg" :roughness="0.6" />
    </TresMesh>
    <TresMesh :position="[0, 0, 0.012]">
      <TresPlaneGeometry :args="[size[0] - 0.02, size[1] - 0.02]" />
      <TresMeshBasicMaterial :map="tex" :color="tex ? '#ffffff' : bg" />
    </TresMesh>
  </TresGroup>
</template>
