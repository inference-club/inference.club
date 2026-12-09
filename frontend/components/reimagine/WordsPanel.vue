<script setup lang="ts">
// What the describer saw: the prompt the painter heard, and the seven lenses
// it looked through on the way (subject, composition, light…). While the
// description streams, the lens being written lights up and follows along.
import { computed, ref, watch } from 'vue'
import { toast } from 'vue-sonner'
import { Brush, Copy, Fingerprint, Frame, Heart, Palette, Shapes, Sun } from 'lucide-vue-next'
import { LENSES, parseDescription, type LensKey } from '@/utils/reimagine'

const props = withDefaults(defineProps<{ text: string; live?: boolean; prompt?: string }>(), { live: false, prompt: '' })
const { t } = useI18n()

const ICONS: Record<LensKey, typeof Sun> = {
  subject: Shapes,
  composition: Frame,
  light: Sun,
  color: Palette,
  medium: Brush,
  texture: Fingerprint,
  mood: Heart,
}

const parsed = computed(() => parseDescription(props.text))
const promptText = computed(() => props.prompt || parsed.value.prompt)
const words = computed(() => (promptText.value ? promptText.value.split(/\s+/).filter(Boolean).length : 0))
const available = computed(() => LENSES.filter((k) => parsed.value.lenses[k]))
const picked = ref<LensKey>('subject')
const writingPrompt = computed(() => props.live && parsed.value.current === 'prompt')

watch(
  () => parsed.value.current,
  (c) => {
    if (props.live && c && c !== 'prompt' && c !== 'title') picked.value = c
  },
)

const copy = async () => {
  try {
    await navigator.clipboard.writeText(promptText.value)
    toast.success(t('reimagine.words.copied'))
  } catch {
    /* clipboard blocked */
  }
}
</script>

<template>
  <div class="flex min-w-0 flex-col gap-3" data-testid="reimagine-words">
    <!-- The prompt the painter got -->
    <figure
      class="relative min-w-0 rounded-xl border bg-primary/5 p-3 sm:p-4"
      :class="writingPrompt ? 'border-primary/60' : 'border-primary/25'"
    >
      <figcaption class="mb-2 flex items-center gap-2 text-xs font-medium uppercase tracking-wide text-primary">
        <span class="min-w-0 flex-1 truncate">{{ t('reimagine.words.prompt') }}</span>
        <span v-if="words" class="shrink-0 font-normal normal-case tracking-normal text-muted-foreground">
          {{ t('reimagine.words.count', { n: words }) }}
        </span>
        <button
          v-if="promptText && !live"
          type="button"
          class="shrink-0 rounded p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
          :title="t('reimagine.words.copy')"
          :aria-label="t('reimagine.words.copy')"
          @click="copy"
        >
          <Copy class="size-3.5" />
        </button>
      </figcaption>
      <blockquote v-if="promptText" class="break-words font-serif text-[0.95rem] leading-relaxed">
        “{{ promptText }}<span v-if="writingPrompt" class="ml-0.5 inline-block h-4 w-1.5 animate-pulse bg-primary align-middle" />”
      </blockquote>
      <p v-else class="text-sm text-muted-foreground">
        {{ live ? t('reimagine.words.looking') : t('reimagine.words.none') }}
      </p>
    </figure>

    <!-- The lenses -->
    <div v-if="available.length || live" class="min-w-0">
      <div class="mb-2 flex flex-wrap gap-1.5" role="tablist" :aria-label="t('reimagine.words.lenses')">
        <button
          v-for="k in LENSES"
          :key="k"
          type="button"
          role="tab"
          :aria-selected="picked === k"
          :disabled="!parsed.lenses[k]"
          class="inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs transition-colors disabled:opacity-40"
          :class="[
            picked === k ? 'border-primary bg-primary text-primary-foreground' : 'bg-card hover:bg-muted',
            live && parsed.current === k ? 'animate-pulse' : '',
          ]"
          @click="picked = k"
        >
          <component :is="ICONS[k]" class="size-3.5" />
          {{ t(`reimagine.lens.${k}`) }}
        </button>
      </div>
      <p class="min-h-[4.5rem] whitespace-pre-line break-words rounded-xl border bg-card p-3 text-sm leading-relaxed text-muted-foreground">
        {{ parsed.lenses[picked] || (live ? '…' : '') }}
      </p>
    </div>
  </div>
</template>
