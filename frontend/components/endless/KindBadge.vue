<script setup lang="ts">
// What kind of thing a scene does next, as the dice drew it.
import { computed } from 'vue'
import { Camera, CornerDownRight, Repeat2, Scissors } from 'lucide-vue-next'
import { ENDLESS_KIND_CLASS } from '@/composables/useEndless'

const props = withDefaults(defineProps<{ kind?: string | null; compact?: boolean }>(), { kind: null, compact: false })
const { t } = useI18n()
const ICONS = { continue: CornerDownRight, camera: Camera, cut: Scissors, callback: Repeat2 } as const
const icon = computed(() => (props.kind ? ICONS[props.kind as keyof typeof ICONS] : null))
</script>

<template>
  <span
    v-if="kind"
    class="inline-flex shrink-0 items-center gap-1 rounded-full border font-medium"
    :class="[ENDLESS_KIND_CLASS[kind] ?? 'bg-muted text-muted-foreground', compact ? 'px-1.5 py-0 text-[10px]' : 'px-2 py-0.5 text-xs']"
    :title="t(`endless.kind.${kind}.hint`)"
  >
    <component :is="icon" v-if="icon" :class="compact ? 'size-2.5' : 'size-3'" />
    {{ t(`endless.kind.${kind}.label`) }}
  </span>
</template>
