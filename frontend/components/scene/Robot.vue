<script setup lang="ts">
// A small friendly robot: an agent. Boxy body and head, two eyes, an antenna.
withDefaults(defineProps<{
  position: [number, number, number]
  rotation?: [number, number, number]
  color?: string
  scale?: number
}>(), {
  rotation: () => [0, 0, 0],
  color: '#a3e635',
  scale: 1,
})
</script>

<template>
  <TresGroup :position="position" :rotation="rotation" :scale="[scale, scale, scale]">
    <!-- Feet -->
    <TresMesh v-for="x in [-0.16, 0.16]" :key="x" :position="[x, 0.06, 0.02]">
      <TresBoxGeometry :args="[0.18, 0.12, 0.3]" />
      <TresMeshStandardMaterial color="#334155" :roughness="0.6" />
    </TresMesh>
    <!-- Body -->
    <TresMesh :position="[0, 0.44, 0]">
      <TresBoxGeometry :args="[0.6, 0.6, 0.44]" />
      <TresMeshStandardMaterial :color="color" :roughness="0.5" />
    </TresMesh>
    <!-- Chest light -->
    <TresMesh :position="[0, 0.44, 0.222]">
      <TresCircleGeometry :args="[0.09, 20]" />
      <TresMeshBasicMaterial color="#22d3ee" />
    </TresMesh>
    <!-- Arms -->
    <TresMesh v-for="x in [-0.37, 0.37]" :key="`arm${x}`" :position="[x, 0.42, 0]">
      <TresBoxGeometry :args="[0.1, 0.42, 0.14]" />
      <TresMeshStandardMaterial color="#334155" :roughness="0.6" />
    </TresMesh>
    <!-- Head -->
    <TresMesh :position="[0, 0.96, 0]">
      <TresBoxGeometry :args="[0.5, 0.36, 0.4]" />
      <TresMeshStandardMaterial :color="color" :roughness="0.5" />
    </TresMesh>
    <!-- Eyes -->
    <TresMesh v-for="x in [-0.12, 0.12]" :key="`eye${x}`" :position="[x, 0.98, 0.201]">
      <TresCircleGeometry :args="[0.06, 16]" />
      <TresMeshBasicMaterial color="#0f172a" />
    </TresMesh>
    <!-- Antenna -->
    <TresMesh :position="[0, 1.24, 0]">
      <TresCylinderGeometry :args="[0.015, 0.015, 0.22, 8]" />
      <TresMeshStandardMaterial color="#334155" />
    </TresMesh>
    <TresMesh :position="[0, 1.37, 0]">
      <TresSphereGeometry :args="[0.05, 12, 10]" />
      <TresMeshBasicMaterial color="#f472b6" />
    </TresMesh>
  </TresGroup>
</template>
