<script setup lang="ts">
// The standard way a saved audio effect is shown anywhere (request page,
// cards, collections): the A/B player over original and result, the chain as
// coloured chips, and a link back into the effects board with the same
// source and knobs.
import { computed, onMounted, ref } from 'vue'
import { SlidersHorizontal } from 'lucide-vue-next'
import type { EffectType, Preset, Stage } from '@/utils/audioEffects'
import { groupStyle } from '@/utils/audioEffects'

const props = defineProps<{
  originalSrc: string | null
  effectSrc: string | null
  payload?: Record<string, unknown> | null
  results?: Record<string, unknown> | null
  /** The list serializer's slim `effect` field, used when payload/results are absent. */
  summary?: { preset?: string | null; chain?: Stage[]; peaks_in?: number[]; peaks_out?: number[] } | null
  requestRef?: string | null
  compact?: boolean
  downloadName?: string
}>()

const { t } = useI18n()
const { loadCatalog } = useAudioEffects()
const { fxEffectLabel, fxPresetName } = useFxText()
const effects = ref<EffectType[]>([])
const presets = ref<Preset[]>([])
onMounted(async () => {
  try {
    const c = await loadCatalog()
    effects.value = c.effects
    presets.value = c.presets
  } catch { /* chips fall back to raw type names */ }
})

const effect = computed(() => (props.results?.effect ?? props.summary ?? {}) as { peaks_in?: number[]; peaks_out?: number[] })
const chain = computed(() => ((props.payload?.chain as Stage[]) ?? props.summary?.chain ?? []).filter((s) => !s.bypass))
const presetSlug = computed(() => (props.payload?.preset as string) || props.summary?.preset || '')
const preset = computed(() => presets.value.find((p) => p.slug === presetSlug.value))
const label = computed(() => (preset.value ? fxPresetName(preset.value) : t('audioFx.custom')))
const typeOf = (s: Stage) => effects.value.find((e) => e.type === s.type)
const accent = computed(() => {
  const first = chain.value.map(typeOf).find((e) => e && !['filter', 'eq', 'dynamics', 'utility'].includes(e.group))
  return groupStyle(first?.group ?? 'space').hex
})
</script>

<template>
  <div class="min-w-0 space-y-2">
    <FxAbPlayer
      :original-src="originalSrc"
      :effect-src="effectSrc"
      :original-peaks="effect.peaks_in"
      :effect-peaks="effect.peaks_out"
      :effect-label="label"
      :color="accent"
      :compact="compact"
      :download-name="downloadName"
    />
    <div class="flex min-w-0 flex-wrap items-center gap-1.5">
      <span
        v-for="(s, i) in chain"
        :key="i"
        class="inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px]"
      >
        <span class="size-1.5 rounded-full" :class="groupStyle(typeOf(s)?.group ?? 'utility').dot" />
        {{ typeOf(s) ? fxEffectLabel(typeOf(s)!) : s.type }}
      </span>
      <NuxtLink
        v-if="requestRef && !compact"
        :to="`/dashboard/audio-effects?from=${requestRef}`"
        class="ml-auto inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-medium hover:bg-muted"
        @click.stop
      >
        <SlidersHorizontal class="size-3.5" /> {{ t('audioFx.openInBoard') }}
      </NuxtLink>
    </div>
  </div>
</template>
