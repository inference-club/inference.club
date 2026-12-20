<script setup lang="ts">
// "Under the hood": every setting a run takes, grouped the way the loop uses
// them. Empty model fields mean "the first one that is reachable".
import { computed } from 'vue'
import { RotateCcw } from 'lucide-vue-next'
import type { ModelInfo } from '@/composables/usePlayground'
import type { EndlessSettings } from '@/types/endless'
import { ENDLESS_KIND_SOLID } from '@/composables/useEndless'

const settings = defineModel<EndlessSettings>({ required: true })
const seed = defineModel<string>('seed', { default: '' })
const props = withDefaults(defineProps<{ models: ModelInfo[]; loadingModels?: boolean }>(), { loadingModels: false })
const emit = defineEmits<{ (e: 'reset'): void }>()
const { t } = useI18n()

const byRole = computed(() => ({
  language: props.models.filter((m) => m.service_type === 'llm'),
  vision: props.models.filter((m) => m.service_type === 'llm' && m.input_modalities?.includes('image')),
  image: props.models.filter((m) => m.service_type === 'image'),
  video: props.models.filter((m) => m.service_type === 'video'),
}))
const ROLES = ['language', 'vision', 'image', 'video'] as const
/** Keep a chosen id in the list even when it is not reachable right now. */
const choices = (role: (typeof ROLES)[number]) => {
  const ids = byRole.value[role].map((m) => m.id)
  const cur = settings.value.models[role]
  return cur && !ids.includes(cur) ? [cur, ...ids] : ids
}

const SIZES = ['768x432', '1024x576', '1344x768'] as const
const size = computed({
  get: () => `${settings.value.clip.width}x${settings.value.clip.height}`,
  set: (v: string) => {
    const [w, h] = v.split('x').map(Number)
    settings.value.clip.width = w
    settings.value.clip.height = h
  },
})

const KINDS = ['continue', 'camera', 'cut', 'callback'] as const
const BOLD = ['subtle', 'clear', 'bold'] as const
const kindTotal = computed(() => KINDS.reduce((s, k) => s + (Number(settings.value.dice[k]) || 0), 0) || 1)
const BOLD_CLASS: Record<string, string> = { subtle: 'bg-muted-foreground/30', clear: 'bg-muted-foreground/55', bold: 'bg-foreground/80' }
const boldTotal = computed(() => BOLD.reduce((s, k) => s + (Number(settings.value.dice[k]) || 0), 0) || 1)

const field = 'h-9 w-full min-w-0 rounded-md border bg-background px-2 text-sm dark:bg-input/30'
</script>

<template>
  <div class="space-y-6" data-testid="endless-settings">
    <!-- Models -->
    <fieldset class="min-w-0">
      <legend class="mb-2 text-sm font-semibold">{{ t('endless.settings.models') }}</legend>
      <div class="grid gap-3 sm:grid-cols-2">
        <label v-for="role in ROLES" :key="role" class="min-w-0 space-y-1">
          <span class="text-xs font-medium text-muted-foreground">{{ t(`endless.settings.model.${role}`) }}</span>
          <select v-model="settings.models[role]" :class="field" class="truncate" :disabled="loadingModels">
            <option value="">{{ t('endless.settings.auto') }}</option>
            <option v-for="id in choices(role)" :key="id" :value="id">{{ id }}</option>
          </select>
        </label>
      </div>
    </fieldset>

    <!-- The clip -->
    <fieldset class="min-w-0">
      <legend class="mb-2 text-sm font-semibold">{{ t('endless.settings.clip') }}</legend>
      <div class="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <label class="min-w-0 space-y-1">
          <span class="text-xs font-medium text-muted-foreground">{{ t('endless.settings.seconds') }}</span>
          <input v-model.number="settings.clip.seconds" type="number" min="2" max="10" step="1" :class="field">
        </label>
        <label class="min-w-0 space-y-1">
          <span class="text-xs font-medium text-muted-foreground">{{ t('endless.settings.size') }}</span>
          <select v-model="size" :class="field">
            <option v-if="!SIZES.includes(size as (typeof SIZES)[number])" :value="size">{{ size.replace('x', ' × ') }}</option>
            <option v-for="s in SIZES" :key="s" :value="s">{{ s.replace('x', ' × ') }}</option>
          </select>
        </label>
        <label class="min-w-0 space-y-1">
          <span class="text-xs font-medium text-muted-foreground">{{ t('endless.settings.fps') }}</span>
          <select v-model.number="settings.clip.fps" :class="field">
            <option v-for="f in [16, 24, 25, 30]" :key="f" :value="f">{{ f }}</option>
          </select>
        </label>
        <label class="min-w-0 space-y-1">
          <span class="text-xs font-medium text-muted-foreground">{{ t('endless.settings.quality') }}</span>
          <select v-model="settings.clip.quality" :class="field">
            <option value="fast">{{ t('endless.settings.qualityFast') }}</option>
            <option value="hq">{{ t('endless.settings.qualityHq') }}</option>
          </select>
        </label>
        <label class="min-w-0 space-y-1">
          <span class="text-xs font-medium text-muted-foreground">{{ t('endless.settings.steps') }}</span>
          <input v-model.number="settings.clip.steps" type="number" min="1" max="100" :placeholder="t('endless.settings.default')" :class="field">
        </label>
        <label class="min-w-0 space-y-1">
          <span class="text-xs font-medium text-muted-foreground">{{ t('endless.settings.guidance') }}</span>
          <input v-model.number="settings.clip.guidance" type="number" min="0" max="20" step="0.5" :placeholder="t('endless.settings.default')" :class="field">
        </label>
        <label class="min-w-0 space-y-1">
          <span class="text-xs font-medium text-muted-foreground">{{ t('endless.settings.imageStrength') }}</span>
          <input v-model.number="settings.clip.image_strength" type="number" min="0" max="1" step="0.05" :placeholder="t('endless.settings.default')" :class="field">
        </label>
        <label class="min-w-0 space-y-1">
          <span class="text-xs font-medium text-muted-foreground">{{ t('endless.settings.seed') }}</span>
          <input v-model="seed" type="text" inputmode="numeric" :placeholder="t('endless.settings.random')" :class="field">
        </label>
        <label class="col-span-2 min-w-0 space-y-1 sm:col-span-4">
          <span class="text-xs font-medium text-muted-foreground">{{ t('endless.settings.negative') }}</span>
          <input v-model="settings.clip.negative_prompt" type="text" :placeholder="t('endless.settings.negativeHint')" :class="field">
        </label>
      </div>
    </fieldset>

    <!-- Ideas and writing -->
    <fieldset class="min-w-0">
      <legend class="mb-1 text-sm font-semibold">{{ t('endless.settings.ideas') }}</legend>
      <p class="mb-2 text-xs text-muted-foreground">{{ t('endless.settings.ideasHint') }}</p>
      <div class="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <label class="min-w-0 space-y-1">
          <span class="text-xs font-medium text-muted-foreground">{{ t('endless.settings.ideaCount') }}</span>
          <input v-model.number="settings.ideas.count" type="number" min="3" max="40" :class="field">
        </label>
        <label class="min-w-0 space-y-1">
          <span class="text-xs font-medium text-muted-foreground">{{ t('endless.settings.ideaTemperature') }}</span>
          <input v-model.number="settings.ideas.temperature" type="number" min="0" max="2" step="0.05" :class="field">
        </label>
        <label class="min-w-0 space-y-1">
          <span class="text-xs font-medium text-muted-foreground">{{ t('endless.settings.topP') }}</span>
          <input v-model.number="settings.ideas.top_p" type="number" min="0" max="1" step="0.01" :class="field">
        </label>
        <label class="min-w-0 space-y-1">
          <span class="text-xs font-medium text-muted-foreground">{{ t('endless.settings.writingTemperature') }}</span>
          <input v-model.number="settings.writing.temperature" type="number" min="0" max="2" step="0.05" :class="field">
        </label>
      </div>
    </fieldset>

    <!-- Dice -->
    <fieldset class="min-w-0">
      <legend class="mb-1 text-sm font-semibold">{{ t('endless.settings.dice') }}</legend>
      <p class="mb-2 text-xs text-muted-foreground">{{ t('endless.settings.diceHint') }}</p>
      <div class="mb-2 flex h-2 overflow-hidden rounded-full" aria-hidden="true">
        <span
          v-for="k in KINDS"
          :key="k"
          class="h-full border-r border-background last:border-r-0"
          :class="ENDLESS_KIND_SOLID[k]"
          :style="{ width: `${((Number(settings.dice[k]) || 0) / kindTotal) * 100}%` }"
        />
      </div>
      <div class="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <label v-for="k in KINDS" :key="k" class="min-w-0 space-y-1">
          <span class="flex items-center gap-1 text-xs font-medium text-muted-foreground"><EndlessKindBadge :kind="k" compact /></span>
          <input v-model.number="settings.dice[k]" type="number" min="0" max="100" :class="field">
        </label>
      </div>
      <div class="mb-2 mt-4 flex h-2 overflow-hidden rounded-full" aria-hidden="true">
        <span
          v-for="k in BOLD"
          :key="k"
          class="h-full border-r border-background last:border-r-0"
          :class="BOLD_CLASS[k]"
          :style="{ width: `${((Number(settings.dice[k]) || 0) / boldTotal) * 100}%` }"
        />
      </div>
      <div class="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <label v-for="k in BOLD" :key="k" class="min-w-0 space-y-1">
          <span class="text-xs font-medium text-muted-foreground">{{ t(`endless.boldness.${k}`) }}</span>
          <input v-model.number="settings.dice[k]" type="number" min="0" max="100" :class="field">
        </label>
        <label class="min-w-0 space-y-1">
          <span class="text-xs font-medium text-muted-foreground">{{ t('endless.settings.cards') }}</span>
          <input v-model.number="settings.dice.cards" type="number" min="0" max="6" :class="field">
        </label>
      </div>
    </fieldset>

    <!-- Refresh -->
    <fieldset class="min-w-0">
      <legend class="mb-1 text-sm font-semibold">{{ t('endless.settings.refresh') }}</legend>
      <p class="mb-2 text-xs text-muted-foreground">{{ t('endless.settings.refreshHint') }}</p>
      <div class="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <label class="col-span-2 min-w-0 space-y-1">
          <span class="text-xs font-medium text-muted-foreground">{{ t('endless.settings.policy') }}</span>
          <select v-model="settings.refresh.policy" :class="field">
            <option v-for="p in ['never', 'auto', 'every_n', 'always']" :key="p" :value="p">{{ t(`endless.settings.policies.${p}`) }}</option>
          </select>
        </label>
        <label v-if="settings.refresh.policy === 'auto'" class="min-w-0 space-y-1">
          <span class="text-xs font-medium text-muted-foreground">{{ t('endless.settings.threshold') }}</span>
          <input v-model.number="settings.refresh.threshold" type="number" min="0" max="100" :class="field">
        </label>
        <label v-if="settings.refresh.policy === 'every_n'" class="min-w-0 space-y-1">
          <span class="text-xs font-medium text-muted-foreground">{{ t('endless.settings.every') }}</span>
          <input v-model.number="settings.refresh.every" type="number" min="1" max="100" :class="field">
        </label>
        <!-- Applies whatever the policy: a frame this bad is not touched up,
             the scene is re-cut from a freshly made picture. -->
        <label class="min-w-0 space-y-1" :title="t('endless.settings.recutBelowHint')">
          <span class="text-xs font-medium text-muted-foreground">{{ t('endless.settings.recutBelow') }}</span>
          <input v-model.number="settings.refresh.recut_below" type="number" min="0" max="100" :class="field" data-testid="endless-recut-below">
        </label>
      </div>
      <p class="mt-2 text-xs text-muted-foreground">{{ t('endless.settings.recutBelowHint') }}</p>
    </fieldset>

    <!-- Style -->
    <label class="block min-w-0 space-y-1">
      <span class="text-sm font-semibold">{{ t('endless.settings.style') }}</span>
      <span class="block text-xs text-muted-foreground">{{ t('endless.settings.styleHint') }}</span>
      <input v-model="settings.style" type="text" :placeholder="t('endless.settings.stylePlaceholder')" :class="field">
    </label>

    <div class="flex justify-end">
      <Button type="button" variant="ghost" size="sm" class="gap-1.5" @click="emit('reset')">
        <RotateCcw class="size-3.5" /> {{ t('endless.settings.reset') }}
      </Button>
    </div>
  </div>
</template>
