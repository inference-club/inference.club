<script setup lang="ts">
// Endless: say what the video is about and how many scenes, and walk away.
// The club makes a picture, films it, looks at the clip's last frame, rolls
// dice over a pile of ideas for what happens next, and carries on from that
// frame. This page starts a run and shows the ones you have.
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { toast } from 'vue-sonner'
import { ChevronDown, Images, Infinity as InfinityIcon, Loader2, Settings2, Upload, X } from 'lucide-vue-next'
import { errorText } from '@/composables/useArtifacts'
import {
  cloneSettings,
  ENDLESS_FALLBACK_SETTINGS,
  endlessSettingsDiff,
  useEndless,
  useEndlessDefaults,
  useEndlessList,
} from '@/composables/useEndless'
import type { ModelInfo } from '@/composables/usePlayground'
import type { EndlessCreate, EndlessSettings } from '@/types/endless'

definePageMeta({ layout: 'app', requireAuth: true, gateTitleKey: 'dashboard.items.endless' })
const { t } = useI18n()
useHead({ title: () => `${t('endless.title')} · inference.club` })
const router = useRouter()
const api = useEndless()
const defaults = useEndlessDefaults()
const list = useEndlessList()
const { listModels } = usePlayground()
const { uploadFile } = useUploads()

// ---- the form ---------------------------------------------------------------
const brief = ref('')
const title = ref('')
const scenes = ref(12)
const SCENE_PICKS = [6, 12, 24, 48]
const start = ref<{ ref: string; url: string } | null>(null)
const picker = ref(false)
const uploading = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)
const starting = ref(false)
const error = ref('')

const showSettings = ref(false)
const settings = ref<EndlessSettings>(cloneSettings(defaults.settings.value ?? ENDLESS_FALLBACK_SETTINGS))
const seed = ref('')
const touched = ref(false)
const resetSettings = () => {
  settings.value = cloneSettings(defaults.settings.value)
  seed.value = ''
  touched.value = false
}
// Take the server's defaults once they arrive, unless the member already edited.
watch(
  () => defaults.data.value,
  (d) => {
    if (d && !touched.value) settings.value = cloneSettings(d.settings)
  },
)
watch(settings, () => (touched.value = true), { deep: true, flush: 'sync' })
const changed = computed(() => Object.keys(endlessSettingsDiff(defaults.settings.value, settings.value)).length)

const models = ref<ModelInfo[]>([])
const loadingModels = ref(false)
watch(showSettings, async (open) => {
  if (!open || models.value.length || loadingModels.value) return
  loadingModels.value = true
  try {
    models.value = await listModels()
  } catch {
    /* the selects fall back to "automatic" */
  } finally {
    loadingModels.value = false
  }
})

const sceneCount = computed(() => Math.max(1, Math.min(500, Math.round(Number(scenes.value) || 1))))
const ready = computed(() => !!brief.value.trim() && !starting.value && !uploading.value)

const pickFromLibrary = (pick: { ref: string; url: string }) => {
  start.value = { ref: pick.ref, url: pick.url }
}
const upload = async (file: File | undefined | null) => {
  if (!file) return
  if (!file.type.startsWith('image/')) {
    toast.error(t('endless.errors.notImage'))
    return
  }
  uploading.value = true
  try {
    const up = await uploadFile(file, { kind: 'INPUT_IMAGE' })
    start.value = { ref: `asset:${up.public_id}`, url: up.url }
  } catch (e) {
    toast.error(errorText(e, t('endless.errors.upload')))
  } finally {
    uploading.value = false
  }
}

const go = async () => {
  if (!ready.value) return
  starting.value = true
  error.value = ''
  try {
    const body: EndlessCreate = { brief: brief.value.trim(), scenes: sceneCount.value }
    if (title.value.trim()) body.title = title.value.trim()
    if (start.value) body.start_image = start.value.ref
    const s = seed.value.trim()
    if (s && /^\d+$/.test(s)) body.seed = Number(s)
    const diff = endlessSettingsDiff(defaults.settings.value, settings.value)
    if (Object.keys(diff).length) body.settings = diff
    const run = await api.create(body)
    await router.push(`/dashboard/endless/${run.id}`)
  } catch (e) {
    error.value = errorText(e, t('endless.errors.start'))
    starting.value = false
  }
}

const EXAMPLES = ['lighthouse', 'market', 'forest'] as const
const useExample = (k: (typeof EXAMPLES)[number]) => {
  brief.value = t(`endless.examples.${k}`)
}

onMounted(() => {
  void defaults.load()
  void list.load()
})
</script>

<template>
  <div class="mx-auto w-full max-w-5xl px-3 py-6 sm:px-6 sm:py-10">
    <header class="mb-3 sm:mb-6">
      <h1 class="flex items-center gap-2 text-2xl font-bold tracking-tight sm:text-3xl">
        <InfinityIcon class="size-7 shrink-0 text-primary" /> {{ t('endless.title') }}
      </h1>
      <p class="mt-2 max-w-2xl text-muted-foreground max-sm:line-clamp-3">{{ t('endless.subtitle') }}</p>
    </header>

    <!-- Make one -->
    <form class="rounded-2xl border bg-card p-3 shadow-sm sm:p-4" data-testid="endless-form" @submit.prevent="go">
      <label for="endless-brief" class="sr-only">{{ t('endless.form.brief') }}</label>
      <textarea
        id="endless-brief"
        v-model="brief"
        rows="3"
        class="block w-full resize-y rounded-xl border-0 bg-transparent p-2 text-base outline-none placeholder:text-muted-foreground/70"
        :placeholder="t('endless.form.briefPlaceholder')"
        data-testid="endless-brief"
        @keydown.meta.enter.prevent="go"
        @keydown.ctrl.enter.prevent="go"
      />

      <div class="mt-2 grid gap-3 border-t pt-3 sm:grid-cols-[minmax(0,1fr)_auto]">
        <label class="min-w-0 space-y-1">
          <span class="text-xs font-medium text-muted-foreground">{{ t('endless.form.title') }}</span>
          <input
            v-model="title"
            type="text"
            maxlength="200"
            class="h-9 w-full min-w-0 rounded-md border bg-background px-2 text-sm dark:bg-input/30"
            :placeholder="t('endless.form.titlePlaceholder')"
          >
        </label>
        <div class="min-w-0 space-y-1">
          <span id="endless-scenes-label" class="text-xs font-medium text-muted-foreground">{{ t('endless.form.scenes') }}</span>
          <div class="flex flex-wrap items-center gap-1.5" role="group" aria-labelledby="endless-scenes-label">
            <button
              v-for="n in SCENE_PICKS"
              :key="n"
              type="button"
              class="h-9 min-w-10 rounded-md border px-2 text-sm tabular-nums transition-colors"
              :class="sceneCount === n ? 'border-primary bg-primary/10 font-medium text-primary' : 'hover:bg-accent'"
              @click="scenes = n"
            >
              {{ n }}
            </button>
            <input
              v-model.number="scenes"
              type="number"
              min="1"
              max="500"
              class="h-9 w-20 rounded-md border bg-background px-2 text-sm tabular-nums dark:bg-input/30"
              :aria-label="t('endless.form.scenes')"
              data-testid="endless-scenes"
            >
          </div>
        </div>
      </div>

      <!-- Optional start picture -->
      <div class="mt-3 flex min-w-0 flex-wrap items-center gap-2">
        <div v-if="start" class="flex min-w-0 items-center gap-2 rounded-lg border bg-muted/30 p-1 pr-2">
          <img :src="thumb(start.url, 160)" alt="" class="h-10 w-16 shrink-0 rounded object-cover">
          <span class="min-w-0 truncate text-sm">{{ t('endless.form.startPicked') }}</span>
          <button type="button" class="shrink-0 rounded p-1 text-muted-foreground hover:bg-accent hover:text-foreground" :aria-label="t('endless.form.startClear')" @click="start = null">
            <X class="size-4" />
          </button>
        </div>
        <template v-else>
          <span class="text-xs text-muted-foreground">{{ t('endless.form.start') }}</span>
          <Button type="button" variant="outline" size="sm" class="gap-1.5" :disabled="uploading" @click="fileInput?.click()">
            <Loader2 v-if="uploading" class="size-3.5 animate-spin" />
            <Upload v-else class="size-3.5" />
            {{ t('endless.form.upload') }}
          </Button>
          <Button type="button" variant="outline" size="sm" class="gap-1.5" @click="picker = true">
            <Images class="size-3.5" /> {{ t('endless.form.library') }}
          </Button>
        </template>
        <input
          ref="fileInput"
          type="file"
          accept="image/*"
          class="hidden"
          @change="upload(($event.target as HTMLInputElement).files?.[0]); ($event.target as HTMLInputElement).value = ''"
        >
      </div>

      <!-- Under the hood -->
      <Collapsible v-model:open="showSettings" class="mt-3 border-t pt-2">
        <div class="flex flex-wrap items-center gap-2">
          <CollapsibleTrigger as-child>
            <Button type="button" variant="ghost" size="sm" class="-ml-2 gap-1.5" data-testid="endless-under-the-hood">
              <Settings2 class="size-4" /> {{ t('endless.form.underTheHood') }}
              <span v-if="changed" class="rounded-full bg-primary/15 px-1.5 text-[11px] font-medium text-primary">{{ changed }}</span>
              <ChevronDown class="size-4 transition-transform" :class="showSettings ? 'rotate-180' : ''" />
            </Button>
          </CollapsibleTrigger>
          <Button type="submit" class="ml-auto gap-2" :disabled="!ready" data-testid="endless-start">
            <Loader2 v-if="starting" class="size-4 animate-spin" />
            <InfinityIcon v-else class="size-4" />
            {{ t('endless.form.go', { n: sceneCount }) }}
          </Button>
        </div>
        <CollapsibleContent>
          <div class="mt-3 rounded-xl border bg-muted/20 p-3 sm:p-4">
            <EndlessSettingsPanel
              v-model="settings"
              v-model:seed="seed"
              :models="models"
              :loading-models="loadingModels"
              @reset="resetSettings"
            />
          </div>
        </CollapsibleContent>
      </Collapsible>
    </form>
    <p v-if="error" class="mt-3 break-words text-sm text-destructive" role="alert">{{ error }}</p>

    <!-- Your runs -->
    <!-- Your runs come straight after the form: they are what people come
         back for, and "how it works" is for the first visit. -->
    <section class="mt-5 sm:mt-10" data-testid="endless-runs">
      <h2 class="mb-3 flex items-center gap-2 text-lg font-semibold">
        {{ t('endless.yours') }}
        <Loader2 v-if="list.anyActive.value" class="size-4 animate-spin text-muted-foreground" :aria-label="t('endless.refreshing')" />
      </h2>
      <div v-if="list.loading.value" class="grid gap-2 sm:grid-cols-2 sm:gap-4 lg:grid-cols-3">
        <div v-for="n in 3" :key="n" class="aspect-[4/3] animate-pulse rounded-2xl bg-muted" />
      </div>
      <div v-else-if="!list.runs.value.length" class="rounded-2xl border border-dashed px-4 py-10 text-center" data-testid="endless-empty">
        <div class="mx-auto flex size-12 items-center justify-center rounded-full bg-primary/10 text-primary">
          <InfinityIcon class="size-6" />
        </div>
        <p class="mt-3 font-medium">{{ t('endless.empty.title') }}</p>
        <p class="mx-auto mt-1 max-w-md text-sm text-muted-foreground">{{ t('endless.empty.body') }}</p>
        <div class="mt-4 flex flex-wrap justify-center gap-2">
          <button
            v-for="k in EXAMPLES"
            :key="k"
            type="button"
            class="max-w-full rounded-full border px-3 py-1 text-left text-xs hover:border-primary/50 hover:bg-primary/5"
            @click="useExample(k)"
          >
            <span class="line-clamp-2 break-words">{{ t(`endless.examples.${k}`) }}</span>
          </button>
        </div>
      </div>
      <div v-else class="grid gap-2 sm:grid-cols-2 sm:gap-4 lg:grid-cols-3">
        <EndlessRunCard v-for="r in list.runs.value" :key="r.id" :run="r" />
      </div>
    </section>

    <!-- How it works, in four words -->
    <ol class="mt-6 grid grid-cols-2 sm:mt-8 gap-2 text-sm sm:grid-cols-4">
      <li v-for="(s, i) in ['look', 'dice', 'film', 'again']" :key="s" class="min-w-0 rounded-xl border bg-muted/30 p-3">
        <span class="font-mono text-xs text-muted-foreground">{{ i + 1 }}</span>
        <p class="font-medium">{{ t(`endless.how.${s}.title`) }}</p>
        <p class="mt-0.5 text-xs text-muted-foreground">{{ t(`endless.how.${s}.body`) }}</p>
      </li>
    </ol>

    <MediaAssetPicker :open="picker" kind="image" @update:open="picker = $event" @select="pickFromLibrary" />
  </div>
</template>
