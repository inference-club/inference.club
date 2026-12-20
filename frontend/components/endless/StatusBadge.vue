<script setup lang="ts">
// Where a run stands: queued, running, paused, stopped, done or error.
import { Loader2 } from 'lucide-vue-next'
import { ENDLESS_STATUS_CLASS } from '@/composables/useEndless'

defineProps<{ status: string }>()
const { t } = useI18n()
</script>

<template>
  <span
    class="inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium"
    :class="ENDLESS_STATUS_CLASS[status] ?? 'bg-muted text-muted-foreground'"
    data-testid="endless-status"
  >
    <Loader2 v-if="status === 'running'" class="size-3 animate-spin" />
    {{ t(`endless.status.${status}`) }}
  </span>
</template>
