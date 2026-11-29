<script setup lang="ts">
// A small, dense desktop computer: a low square box in pale gold with a
// perforated front and one status light. Stands in for a compact AI
// workstation on the desk.
withDefaults(defineProps<{
  position: [number, number, number]
  rotation?: [number, number, number]
  led?: string
}>(), {
  rotation: () => [0, 0, 0],
  led: '#34d399',
})
</script>

<template>
  <TresGroup :position="position" :rotation="rotation">
    <TresMesh :position="[0, 0.11, 0]">
      <TresBoxGeometry :args="[0.56, 0.22, 0.56]" />
      <TresMeshStandardMaterial color="#c9a962" :roughness="0.35" :metalness="0.75" />
    </TresMesh>
    <!-- Perforated front: rows of small dark dots. -->
    <TresMesh v-for="i in 21" :key="i" :position="[-0.21 + ((i - 1) % 7) * 0.07, 0.06 + Math.floor((i - 1) / 7) * 0.05, 0.281]">
      <TresCircleGeometry :args="[0.016, 10]" />
      <TresMeshBasicMaterial color="#3a2f14" />
    </TresMesh>
    <TresMesh :position="[0.23, 0.18, 0.282]">
      <TresCircleGeometry :args="[0.014, 10]" />
      <TresMeshBasicMaterial :color="led" />
    </TresMesh>
  </TresGroup>
</template>
