<script setup lang="ts">
// A framed print on a wall, showing a real picture (a generated one from the
// showcase). The frame is `size`; the print keeps a small margin inside it.
import * as THREE from 'three'
import { onBeforeUnmount, onMounted, shallowRef } from 'vue'
import { useScenePalette } from '@/composables/useScenePalette'

const props = withDefaults(defineProps<{
  position: [number, number, number]
  rotation?: [number, number, number]
  size?: [number, number]
  src: string
}>(), {
  rotation: () => [0, 0, 0],
  size: () => [0.9, 1.2],
})

const { palette } = useScenePalette()
const tex = shallowRef<THREE.Texture | null>(null)

onMounted(() => {
  new THREE.TextureLoader().load(props.src, (t) => {
    t.colorSpace = THREE.SRGBColorSpace
    t.anisotropy = 8
    // Centre-crop the picture to the print's shape.
    const want = (props.size[0] - 0.08) / (props.size[1] - 0.08)
    const have = t.image.width / t.image.height
    if (have > want) { t.repeat.set(want / have, 1); t.offset.set((1 - want / have) / 2, 0) }
    else { t.repeat.set(1, have / want); t.offset.set(0, (1 - have / want) / 2) }
    tex.value = t
  })
})
onBeforeUnmount(() => {
  tex.value?.dispose()
  tex.value = null
})
</script>

<template>
  <TresGroup :position="position" :rotation="rotation">
    <TresMesh>
      <TresBoxGeometry :args="[size[0], size[1], 0.03]" />
      <TresMeshStandardMaterial :color="palette.pictureFrame" :roughness="0.5" />
    </TresMesh>
    <!-- The print is made once its picture has loaded, so the material is
         built with the picture rather than patched afterwards. -->
    <TresMesh v-if="tex" :position="[0, 0, 0.017]">
      <TresPlaneGeometry :args="[size[0] - 0.08, size[1] - 0.08]" />
      <TresMeshBasicMaterial :map="tex" />
    </TresMesh>
    <TresMesh v-else :position="[0, 0, 0.017]">
      <TresPlaneGeometry :args="[size[0] - 0.08, size[1] - 0.08]" />
      <TresMeshBasicMaterial :color="palette.pictureArt" />
    </TresMesh>
  </TresGroup>
</template>
