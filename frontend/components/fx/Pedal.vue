<script setup lang="ts">
// One stage of the chain, drawn as a stompbox: its knobs (or selects for
// choices), a footswitch to bypass it, and buttons to move or remove it.
import { computed } from 'vue'
import { ChevronLeft, ChevronRight, Power, X } from 'lucide-vue-next'
import type { EffectType, Stage } from '@/utils/audioEffects'
import { groupStyle } from '@/utils/audioEffects'

const props = defineProps<{
  stage: Stage
  effect: EffectType
  index: number
  count: number
}>()
const emit = defineEmits<{
  (e: 'change', stage: Stage): void
  (e: 'remove'): void
  (e: 'move', dir: -1 | 1): void
}>()

const { fxEffectLabel, fxEffectSummary, fxParamLabel, fxOptionLabel } = useFxText()
const style = computed(() => groupStyle(props.effect.group))

const setParam = (key: string, v: number | string) =>
  emit('change', { ...props.stage, params: { ...props.stage.params, [key]: v } })
const toggle = () => emit('change', { ...props.stage, bypass: !props.stage.bypass })
const { t } = useI18n()
</script>

<template>
  <div
    class="flex w-full min-w-0 flex-col rounded-2xl border bg-gradient-to-b p-3 transition sm:w-auto sm:min-w-[9.5rem]"
    :class="[style.pedal, stage.bypass ? 'opacity-55 saturate-50' : '']"
  >
    <div class="flex min-w-0 items-start gap-1">
      <div class="min-w-0 flex-1">
        <p class="text-[10px] font-mono text-muted-foreground">{{ index + 1 }}</p>
        <p class="truncate text-sm font-semibold" :class="style.text" :title="fxEffectSummary(effect)">{{ fxEffectLabel(effect) }}</p>
      </div>
      <div class="flex shrink-0 items-center">
        <button
          type="button"
          class="rounded p-0.5 text-muted-foreground hover:bg-background/60 hover:text-foreground disabled:opacity-30"
          :disabled="index === 0"
          :aria-label="t('audioFx.moveEarlier')"
          @click="emit('move', -1)"
        ><ChevronLeft class="size-3.5" /></button>
        <button
          type="button"
          class="rounded p-0.5 text-muted-foreground hover:bg-background/60 hover:text-foreground disabled:opacity-30"
          :disabled="index === count - 1"
          :aria-label="t('audioFx.moveLater')"
          @click="emit('move', 1)"
        ><ChevronRight class="size-3.5" /></button>
        <button
          type="button"
          class="rounded p-0.5 text-muted-foreground hover:bg-background/60 hover:text-destructive"
          :aria-label="t('audioFx.removeStage')"
          @click="emit('remove')"
        ><X class="size-3.5" /></button>
      </div>
    </div>

    <div class="mt-2 flex flex-1 flex-wrap justify-center gap-x-1 gap-y-2">
      <template v-for="p in effect.params" :key="p.key">
        <FxKnob
          v-if="p.kind === 'number'"
          :param="p"
          :label="fxParamLabel(p)"
          :model-value="Number(stage.params[p.key])"
          :color="style.hex"
          :disabled="stage.bypass"
          @update:model-value="(v: number) => setParam(p.key, v)"
        />
        <label v-else class="flex w-full min-w-0 flex-col gap-1 text-[10px] font-medium sm:w-32">
          {{ fxParamLabel(p) }}
          <select
            class="h-8 w-full min-w-0 rounded-md border bg-background px-2 text-xs"
            :value="String(stage.params[p.key])"
            :disabled="stage.bypass"
            @change="(e) => setParam(p.key, (e.target as HTMLSelectElement).value)"
          >
            <option v-for="o in p.options" :key="o" :value="o">{{ fxOptionLabel(o) }}</option>
          </select>
        </label>
      </template>
      <p v-if="!effect.params.length" class="py-3 text-center text-[11px] text-muted-foreground">{{ t('audioFx.noKnobs') }}</p>
    </div>

    <button
      type="button"
      class="mx-auto mt-3 flex size-9 items-center justify-center rounded-full border-2 bg-background shadow-inner transition active:scale-95"
      :class="stage.bypass ? 'border-border text-muted-foreground' : 'border-current ' + style.text"
      :aria-pressed="!stage.bypass"
      :aria-label="stage.bypass ? t('audioFx.enableStage') : t('audioFx.bypassStage')"
      @click="toggle"
    >
      <Power class="size-4" />
    </button>
  </div>
</template>
