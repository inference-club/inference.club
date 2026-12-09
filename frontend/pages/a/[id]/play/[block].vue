<script setup lang="ts">
// One HTML piece from an artifact, filling the whole window — the link to
// share a three.js scene or an SVG toy on its own.
import { computed, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { ArrowLeft } from 'lucide-vue-next'
import { useArtifacts } from '@/composables/useArtifacts'

definePageMeta({ layout: false })

const { t } = useI18n()
const route = useRoute()
const id = computed(() => String(route.params.id || ''))
const blockId = computed(() => String(route.params.block || ''))
const api = useArtifacts()

const { data: art, error, refresh } = await useAsyncData(
  () => `artifact-${id.value}`,
  () => api.get(id.value),
)
onMounted(() => {
  if (error.value) refresh()
})
const block = computed(() => art.value?.blocks.find((b) => b.id === blockId.value && b.type === 'html'))

useSeoMeta({
  title: () => `${block.value?.title || art.value?.title || t('artifacts.untitled')} · inference.club`,
  description: () => block.value?.caption || block.value?.prompt || art.value?.summary || t('artifacts.shareFallback'),
})
</script>

<template>
  <div class="fixed inset-0 bg-black text-white">
    <ArtifactHtmlFrame v-if="block?.html" :html="block.html" fill :controls="false" :title="block.title || block.prompt" />
    <div v-else-if="error || (art && !block)" class="flex h-full flex-col items-center justify-center gap-4 p-6 text-center">
      <p>{{ t('artifacts.goneBody') }}</p>
    </div>
    <NuxtLink
      v-if="art"
      :to="`/a/${id}`"
      class="absolute left-3 top-3 inline-flex items-center gap-1.5 rounded-full bg-black/60 px-3 py-1.5 text-xs text-white/90 backdrop-blur hover:bg-black/80"
    >
      <ArrowLeft class="size-3.5" /> <span class="max-w-[50vw] truncate">{{ art.title || t('artifacts.untitled') }}</span>
    </NuxtLink>
  </div>
</template>
