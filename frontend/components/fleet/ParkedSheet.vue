<script setup lang="ts">
// What a parked model is, what it needs, whether it fits, and the button to
// bring it back. Starting goes through the same owner-only route as the
// control center.
import { Loader2, Play } from 'lucide-vue-next'
import { toast } from 'vue-sonner'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { describeService, gb, machineName, type FleetMachine, type FleetService } from '@/composables/useFleet'

const props = defineProps<{ machine: FleetMachine | null; service: FleetService | null }>()
const open = defineModel<boolean>('open', { required: true })
const emit = defineEmits<{ changed: [] }>()
const { t } = useI18n()
const { scale } = useControlCenter()
const busy = ref(false)
const about = computed(() => (props.service ? describeService(props.service) : null))
const shortBy = computed(() => (props.service?.memory_gb ?? 0) - (props.machine?.memory.free_gb ?? 0))
const items = computed(() => props.service?.latest.map(c => ({ ...c, service: props.service! })) ?? [])
const verdict = computed(() => {
  const s = props.service
  if (!s || !props.machine) return ''
  const free = gb(props.machine.memory.free_gb)
  if (s.fits === true) return t('fleet.sheet.fits', { gb: gb(s.memory_gb), free, name: machineName(props.machine) })
  if (s.fits === false) return t('fleet.sheet.noFit', { gb: gb(s.memory_gb), free, short: gb(shortBy.value) })
  return t('fleet.sheet.unknown')
})

const start = async () => {
  const { machine: m, service: s } = props
  if (!m || !s?.deployment) return
  busy.value = true
  try {
    await scale(m.provider_id, s.deployment, 1)
    toast.success(t('fleet.sheet.started', { name: about.value?.title }))
    open.value = false
    emit('changed')
  }
  catch (e) { toast.error(e instanceof Error ? e.message : t('fleet.sheet.failed')) }
  finally { busy.value = false }
}
</script>

<template>
  <Sheet v-model:open="open">
    <SheetContent v-if="service && machine && about" side="right" class="w-full gap-4 overflow-y-auto p-5 sm:max-w-md">
      <SheetHeader class="flex-row items-center gap-3 p-0 pr-8 text-left">
        <FleetBrandLogo :src="about.logo" :alt="about.maker" :size="48" />
        <div class="min-w-0">
          <SheetTitle class="truncate text-lg">{{ about.title }}</SheetTitle>
          <SheetDescription class="truncate">{{ t(`fleet.type.${service.type || 'other'}`) }}<template v-if="about.maker"> · {{ about.maker }}</template></SheetDescription>
        </div>
      </SheetHeader>
      <p class="rounded-xl border p-3 text-sm" :class="service.fits === false ? 'border-amber-500/50 bg-amber-500/10' : service.fits ? 'border-emerald-500/50 bg-emerald-500/10' : 'bg-muted'">{{ verdict }}</p>
      <Button v-if="machine.can_control && service.deployment && machine.online" class="h-11 gap-2" :variant="service.fits === false ? 'outline' : 'default'" :disabled="busy" @click="start">
        <Loader2 v-if="busy" class="size-4 animate-spin" /><Play v-else class="size-4" />
        {{ service.fits === false ? t('fleet.sheet.startAnyway') : t('fleet.sheet.start', { name: machineName(machine) }) }}
      </Button>
      <div v-if="items.length">
        <h3 class="mb-2 text-sm font-medium">{{ t('fleet.sheet.made') }}</h3>
        <FleetScreen :items="items" :online="true" />
      </div>
    </SheetContent>
  </Sheet>
</template>
