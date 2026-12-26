<script setup lang="ts">
// Dress a machine to look like the real one, or give it a picture of its own.
import { Download, ImageUp, Upload } from 'lucide-vue-next'
import { toast } from 'vue-sonner'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { HARDWARE, type Appearance, type HardwareModel, type PanelKind } from '@/lib/fleet/hardware'
import { lookFor, machineName, useFleet, type FleetMachine } from '@/composables/useFleet'

const props = defineProps<{ machine: FleetMachine | null }>()
const open = defineModel<boolean>('open', { required: true })
const { t } = useI18n()
const { saveLook, uploadPicture, exportSetup, importSetup, load } = useFleet()

const draft = ref<Appearance>({})
const busy = ref(false)
watch([open, () => props.machine?.id], () => {
  if (open.value && props.machine) draft.value = { ...lookFor(props.machine) }
}, { immediate: true })

const models = Object.keys(HARDWARE) as Array<Exclude<HardwareModel, 'picture'>>
const panels: PanelKind[] = ['glass', 'open', 'solid']
const color = computed(() => draft.value.color || HARDWARE[draft.value.model as 'tower']?.color || '#8d96a8')

const run = async (fn: () => Promise<unknown>, done: string) => {
  busy.value = true
  try { await fn(); await load(); toast.success(done); return true }
  catch (e) { toast.error(e instanceof Error ? e.message : t('fleet.edit.failed')); return false }
  finally { busy.value = false }
}
const save = async () => {
  const { picture_url: _, ...look } = draft.value
  if (props.machine && await run(() => saveLook(props.machine!, look), t('fleet.edit.saved'))) open.value = false
}
const onPicture = async (e: Event) => {
  const el = e.target as HTMLInputElement
  const file = el.files?.[0]
  el.value = ''
  if (!file || !props.machine) return
  await run(async () => {
    const r = await uploadPicture(props.machine!, file)
    draft.value = { ...draft.value, model: 'picture', picture_url: r.picture_url }
  }, t('fleet.edit.saved'))
}
const saveFile = async () => {
  const blob = new Blob([JSON.stringify(await exportSetup(), null, 2)], { type: 'application/json' })
  const a = Object.assign(document.createElement('a'), { href: URL.createObjectURL(blob), download: 'fleet-setup.json' })
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 1000)
}
const onFile = async (e: Event) => {
  const el = e.target as HTMLInputElement
  const file = el.files?.[0]
  el.value = ''
  if (!file) return
  if (await run(async () => importSetup(JSON.parse(await file.text())), t('fleet.edit.imported'))) open.value = false
}
</script>

<template>
  <Dialog v-model:open="open">
    <DialogContent v-if="machine" class="max-h-[92dvh] sm:max-w-2xl overflow-y-auto">
      <DialogHeader>
        <DialogTitle>{{ t('fleet.edit.title', { name: machineName(machine) }) }}</DialogTitle>
        <DialogDescription>{{ t('fleet.edit.desc') }}</DialogDescription>
      </DialogHeader>
      <div class="grid gap-5 sm:grid-cols-[220px_minmax(0,1fr)]">
        <div class="grid h-52 place-items-center rounded-2xl border bg-muted/50 p-4 sm:h-full"><FleetIsoMachine :look="draft" class="max-h-44 sm:max-h-56" /></div>
        <div class="min-w-0 space-y-4">
          <fieldset>
            <legend class="mb-1.5 text-sm font-medium">{{ t('fleet.edit.shape') }}</legend>
            <div class="grid grid-cols-3 gap-2">
              <button v-for="k in models" :key="k" type="button" class="flex min-w-0 flex-col items-center gap-1 rounded-xl border p-1.5 text-2xs" :class="draft.model === k ? 'border-primary bg-accent' : 'hover:bg-accent/50'" :aria-pressed="draft.model === k" @click="draft = { ...draft, model: k }">
                <span class="h-12 w-full"><FleetIsoMachine :look="{ model: k, color: draft.color, panel: draft.panel, glow: draft.glow }" /></span>{{ t(`fleet.edit.models.${k}`) }}
              </button>
            </div>
          </fieldset>
          <fieldset v-if="draft.model === 'tower'">
            <legend class="mb-1.5 text-sm font-medium">{{ t('fleet.edit.panel') }}</legend>
            <div class="grid grid-cols-3 gap-2">
              <button v-for="p in panels" :key="p" type="button" class="min-h-10 rounded-lg border px-2 text-sm" :class="(draft.panel ?? 'glass') === p ? 'border-primary bg-accent font-medium' : 'hover:bg-accent/50'" :aria-pressed="(draft.panel ?? 'glass') === p" @click="draft = { ...draft, panel: p }">{{ t(`fleet.edit.panels.${p}`) }}</button>
            </div>
          </fieldset>
          <div class="grid grid-cols-2 gap-3">
            <label class="text-sm font-medium">{{ t('fleet.edit.color') }}
              <input :value="color" type="color" class="mt-1.5 h-10 w-full cursor-pointer rounded-lg border bg-transparent p-1" @input="draft = { ...draft, color: ($event.target as HTMLInputElement).value }">
            </label>
            <div class="text-sm font-medium">
              <label class="flex items-center gap-2"><input type="checkbox" class="size-4" :checked="!!draft.glow" @change="draft = { ...draft, glow: draft.glow ? '' : '#6ee7ff' }">{{ t('fleet.edit.glow') }}</label>
              <input :value="draft.glow || '#6ee7ff'" type="color" :disabled="!draft.glow" :aria-label="t('fleet.edit.glow')" class="mt-1.5 h-10 w-full cursor-pointer rounded-lg border bg-transparent p-1 disabled:opacity-40" @input="draft = { ...draft, glow: ($event.target as HTMLInputElement).value }">
            </div>
          </div>
          <label class="block text-sm font-medium">{{ t('fleet.edit.name') }}<Input v-model="draft.label" maxlength="40" :placeholder="machine.id" class="mt-1.5" /></label>
          <label class="block text-sm font-medium">{{ t('fleet.edit.caption') }}<Input v-model="draft.caption" maxlength="80" class="mt-1.5" /></label>
          <label class="flex min-h-10 cursor-pointer items-center gap-2 rounded-lg border border-dashed px-3 text-sm hover:bg-accent/50">
            <ImageUp class="size-4 shrink-0" /> {{ t('fleet.edit.picture') }}
            <input type="file" accept="image/png,image/webp,image/jpeg" class="sr-only" @change="onPicture">
          </label>
        </div>
      </div>
      <div class="flex flex-wrap items-center gap-2 border-t pt-4">
        <Button variant="ghost" size="sm" class="h-10 gap-2" @click="saveFile"><Download class="size-4" />{{ t('fleet.edit.export') }}</Button>
        <label class="inline-flex h-10 cursor-pointer items-center gap-2 rounded-md px-3 text-sm font-medium hover:bg-accent"><Upload class="size-4" />{{ t('fleet.edit.import') }}<input type="file" accept="application/json,.json" class="sr-only" @change="onFile"></label>
        <Button class="ml-auto h-10" :disabled="busy" @click="save">{{ t('fleet.edit.save') }}</Button>
      </div>
    </DialogContent>
  </Dialog>
</template>
