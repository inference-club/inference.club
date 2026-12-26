<script setup lang="ts">
// Lost in Description: give it a picture, a vision model writes down
// everything it sees, and an image model paints a new picture from the words
// alone. This page starts a round and lists the ones you've played.
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { toast } from 'vue-sonner'
import { ImagePlus, Images, Loader2, ScanEye, Upload } from 'lucide-vue-next'
import { errorText } from '@/composables/useArtifacts'
import { useReimaginings, useReimagineModels, type Reimagining } from '@/composables/useReimagine'
import { assetIdFromUrl } from '@/utils/reimagine'
import { formatRelative } from '@/utils/inference'

definePageMeta({ layout: 'app', requireAuth: true, gateTitleKey: 'dashboard.items.reimagine' })
const { t } = useI18n()
useHead({ title: () => `${t('reimagine.title')} · inference.club` })
const router = useRouter()
const api = useReimaginings()
const models = useReimagineModels()
const { uploadFile } = useUploads()

const rounds = ref<Reimagining[]>([])
const loading = ref(true)
const busy = ref(false)
const over = ref(false)
const picker = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)

const ready = computed(() => !!models.describer.value && !!models.painter.value)

const start = async (source: { url: string; assetId?: string; width?: number; height?: number }) => {
  const r = await api.create({
    source_url: source.url,
    source_asset_id: source.assetId || assetIdFromUrl(source.url),
    source_width: source.width ?? null,
    source_height: source.height ?? null,
    describer: models.describer.value,
    painter: models.painter.value,
  })
  await router.push({ path: `/dashboard/reimagine/${r.public_id}`, query: { go: '1' } })
}

const useFile = async (file: File | undefined | null) => {
  if (!file || busy.value) return
  if (!file.type.startsWith('image/')) {
    toast.error(t('reimagine.errors.notImage'))
    return
  }
  busy.value = true
  try {
    let width: number | undefined
    let height: number | undefined
    try {
      const bmp = await createImageBitmap(file)
      ;({ width, height } = bmp)
      bmp.close()
    } catch {
      /* the runner measures it later */
    }
    const up = await uploadFile(file, { kind: 'INPUT_IMAGE' })
    await start({ url: up.url, assetId: up.public_id, width, height })
  } catch (e) {
    toast.error(errorText(e, t('reimagine.errors.upload')))
  } finally {
    busy.value = false
  }
}

const fromLibrary = async (pick: { url: string }) => {
  picker.value = false
  if (busy.value) return
  busy.value = true
  try {
    await start({ url: pick.url })
  } catch (e) {
    toast.error(errorText(e, t('reimagine.errors.start')))
  } finally {
    busy.value = false
  }
}

const drop = (e: DragEvent) => {
  over.value = false
  void useFile(e.dataTransfer?.files?.[0])
}
const paste = (e: ClipboardEvent) => {
  const item = [...(e.clipboardData?.items ?? [])].find((i) => i.type.startsWith('image/'))
  if (item) void useFile(item.getAsFile())
}

onMounted(async () => {
  window.addEventListener('paste', paste)
  void models.load()
  try {
    rounds.value = await api.list()
  } catch {
    /* empty is fine */
  } finally {
    loading.value = false
  }
})
onBeforeUnmount(() => window.removeEventListener('paste', paste))

const STATUS_DONE = 'done'
</script>

<template>
  <div class="mx-auto w-full max-w-5xl px-3 py-6 sm:px-6 sm:py-10">
    <header class="mb-6">
      <h1 class="flex items-center gap-2 text-2xl font-bold tracking-tight sm:text-3xl">
        <ScanEye class="size-7 shrink-0 text-primary" /> {{ t('reimagine.title') }}
      </h1>
      <p class="mt-2 max-w-2xl text-muted-foreground">{{ t('reimagine.subtitle') }}</p>
    </header>

    <!-- Start a round -->
    <section
      class="mb-4 rounded-2xl border-2 border-dashed p-5 text-center transition-colors sm:p-8"
      :class="over ? 'border-primary bg-primary/5' : 'border-border'"
      data-testid="reimagine-drop"
      @dragover.prevent="over = true"
      @dragleave.prevent="over = false"
      @drop.prevent="drop"
    >
      <div class="mx-auto flex size-12 items-center justify-center rounded-full bg-primary/10 text-primary">
        <Loader2 v-if="busy" class="size-6 animate-spin" />
        <ImagePlus v-else class="size-6" />
      </div>
      <p class="mt-3 font-medium">{{ busy ? t('reimagine.start.uploading') : t('reimagine.start.drop') }}</p>
      <p class="mt-1 text-sm text-muted-foreground">{{ t('reimagine.start.hint') }}</p>
      <div class="mt-4 flex flex-wrap justify-center gap-2">
        <Button class="gap-1.5" :disabled="busy || !ready" data-testid="reimagine-upload" @click="fileInput?.click()">
          <Upload class="size-4" /> {{ t('reimagine.start.upload') }}
        </Button>
        <Button variant="outline" class="gap-1.5" :disabled="busy || !ready" @click="picker = true">
          <Images class="size-4" /> {{ t('reimagine.start.library') }}
        </Button>
      </div>
      <input
        ref="fileInput"
        type="file"
        accept="image/*"
        class="hidden"
        @change="useFile(($event.target as HTMLInputElement).files?.[0]); ($event.target as HTMLInputElement).value = ''"
      >
    </section>

    <!-- Models -->
    <div class="mb-10 grid gap-3 sm:grid-cols-2">
      <label class="min-w-0 space-y-1">
        <span class="text-xs font-medium text-muted-foreground">{{ t('reimagine.models.describer') }}</span>
        <ModelPicker v-model="models.describer.value" :models="models.describers.value" :loading="models.loading.value" block />
      </label>
      <label class="min-w-0 space-y-1">
        <span class="text-xs font-medium text-muted-foreground">{{ t('reimagine.models.painter') }}</span>
        <ModelPicker v-model="models.painter.value" :models="models.painters.value" :loading="models.loading.value" block />
      </label>
      <p v-if="!models.loading.value && !ready" class="text-sm text-muted-foreground sm:col-span-2">
        {{ t('reimagine.errors.noModels') }}
      </p>
    </div>

    <!-- Played rounds -->
    <h2 class="mb-3 text-lg font-semibold">{{ t('reimagine.yours') }}</h2>
    <div v-if="loading" class="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
      <div v-for="n in 3" :key="n" class="h-56 animate-pulse rounded-2xl bg-muted" />
    </div>
    <p v-else-if="!rounds.length" class="rounded-2xl border border-dashed px-4 py-10 text-center text-sm text-muted-foreground">
      {{ t('reimagine.empty') }}
    </p>
    <div v-else class="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
      <NuxtLink
        v-for="r in rounds"
        :key="r.public_id"
        :to="`/dashboard/reimagine/${r.public_id}`"
        class="group min-w-0 overflow-hidden rounded-2xl border bg-card shadow-sm transition-colors hover:border-primary/40"
        data-testid="reimagine-card"
      >
        <div class="grid aspect-[2/1] grid-cols-2 gap-px overflow-hidden bg-border">
          <img :src="thumb(r.source_url, 640)" alt="" class="h-full w-full object-cover" loading="lazy">
          <img v-if="r.output_url" :src="thumb(r.output_url, 640)" alt="" class="h-full w-full object-cover" loading="lazy">
          <div v-else class="flex h-full items-center justify-center bg-muted text-xs text-muted-foreground">
            {{ t(`reimagine.status.${r.status}`) }}
          </div>
        </div>
        <div class="flex items-center gap-3 p-3">
          <div class="min-w-0 flex-1">
            <p class="truncate font-medium">{{ r.title || t('reimagine.untitled') }}</p>
            <p class="flex items-center gap-2 text-xs text-muted-foreground">
              <span v-if="r.round > 1" class="shrink-0 rounded bg-muted px-1.5 py-0.5">{{ t('reimagine.roundN', { n: r.round }) }}</span>
              <span v-if="r.status !== STATUS_DONE" class="shrink-0">{{ t(`reimagine.status.${r.status}`) }}</span>
              <span class="ml-auto shrink-0">{{ formatRelative(r.created_on) }}</span>
            </p>
          </div>
          <ReimagineScoreRing v-if="r.score !== null" :score="r.score" size="sm" />
        </div>
      </NuxtLink>
    </div>

    <MediaAssetPicker :open="picker" kind="image" @update:open="picker = $event" @select="fromLibrary" />
  </div>
</template>
