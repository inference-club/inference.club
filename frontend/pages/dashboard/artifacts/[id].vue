<script setup lang="ts">
// The Artifacts editor: write an article with the club's models. Describe it
// and let an LLM draft it (text plus image / video / live-HTML slots that then
// fill themselves), or build it block by block. Saves as you go.
import { computed, onBeforeUnmount, onMounted, provide, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { toast } from 'vue-sonner'
import {
  ArrowLeft, Check, ExternalLink, Eye, Link2, Loader2, PenLine, Sparkles, Square, Trash2, TriangleAlert,
} from 'lucide-vue-next'
import { ARTIFACT_EDITOR, useArtifactEditor } from '@/composables/useArtifactEditor'
import { useArtifacts } from '@/composables/useArtifacts'
import { VISIBILITY_ORDER } from '@/utils/visibility'
import type { BlockType } from '@/utils/artifactPrompts'

definePageMeta({ layout: 'app', requireAuth: true, gateTitleKey: 'dashboard.items.artifacts' })

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const id = String(route.params.id)
const ed = useArtifactEditor(id)
provide(ARTIFACT_EDITOR, ed)
const { doc, draft } = ed

const mode = ref<'edit' | 'preview'>('edit')
const brief = ref('')
const counts = ref({ images: 2, html: 1, video: 0 })
const showDraft = ref(false)

onMounted(async () => {
  await Promise.all([ed.load(), ed.loadModels()])
  showDraft.value = !!doc.value && doc.value.blocks.length === 0
  if (typeof route.query.brief === 'string' && route.query.brief) {
    brief.value = route.query.brief
    showDraft.value = true
    router.replace({ query: {} })
  }
  if (doc.value && !doc.value.can_edit) router.replace(`/a/${id}`)
})
// Don't lose the last keystrokes when leaving.
onBeforeUnmount(() => {
  ed.flush()
})

useHead({ title: () => `${doc.value?.title || t('artifacts.untitled')} · ${t('artifacts.title')}` })

const shareUrl = computed(() => (import.meta.client ? `${window.location.origin}/a/${id}` : `/a/${id}`))
const copyLink = async () => {
  await ed.flush()
  try {
    await navigator.clipboard.writeText(shareUrl.value)
    toast.success(t('artifacts.linkCopied'))
  } catch {
    toast.message(shareUrl.value)
  }
}

const add = (type: BlockType, after?: string) => ed.addBlock(type, after)

const startDraft = async () => {
  if (doc.value?.blocks.length && !window.confirm(t('artifacts.draft.replaceConfirm'))) return
  await ed.runDraft(brief.value, counts.value)
  if (!draft.error) showDraft.value = false
}
const draftError = computed(() =>
  draft.error === 'noWriter' ? t('artifacts.errors.noWriter') : draft.error,
)
const pendingMedia = computed(
  () => doc.value?.blocks.filter((b) => (b.type === 'image' || b.type === 'html' || b.type === 'video') && b.prompt && !b.url && !b.html && !b.job_id).length ?? 0,
)

const api = useArtifacts()
const remove = async () => {
  if (!window.confirm(t('artifacts.deleteConfirm'))) return
  try {
    await api.remove(id)
    router.push('/dashboard/artifacts')
  } catch {
    toast.error(t('artifacts.deleteFailed'))
  }
}
</script>

<template>
  <div class="mx-auto w-full max-w-4xl px-3 py-4 sm:px-6 sm:py-8">
    <div v-if="ed.loadError.value" class="py-20 text-center">
      <p class="text-muted-foreground">{{ ed.loadError.value }}</p>
      <Button as-child variant="outline" class="mt-6">
        <NuxtLink to="/dashboard/artifacts">{{ t('artifacts.backToList') }}</NuxtLink>
      </Button>
    </div>

    <div v-else-if="!doc" class="space-y-4">
      <div class="h-10 w-2/3 animate-pulse rounded bg-muted" />
      <div class="h-64 animate-pulse rounded-2xl bg-muted" />
    </div>

    <template v-else>
      <!-- Toolbar -->
      <div class="sticky top-0 z-20 -mx-3 mb-4 flex flex-wrap items-center gap-2 border-b bg-background/90 px-3 py-2 backdrop-blur sm:-mx-6 sm:px-6">
        <Button as-child variant="ghost" size="icon" class="size-8 shrink-0">
          <NuxtLink to="/dashboard/artifacts" :aria-label="t('artifacts.backToList')"><ArrowLeft class="size-4" /></NuxtLink>
        </Button>
        <div class="inline-flex shrink-0 rounded-lg border p-0.5" role="tablist">
          <button
            type="button"
            role="tab"
            :aria-selected="mode === 'edit'"
            class="inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-sm"
            :class="mode === 'edit' ? 'bg-muted font-medium' : 'text-muted-foreground'"
            @click="mode = 'edit'"
          >
            <PenLine class="size-3.5" /> {{ t('artifacts.edit') }}
          </button>
          <button
            type="button"
            role="tab"
            :aria-selected="mode === 'preview'"
            class="inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-sm"
            :class="mode === 'preview' ? 'bg-muted font-medium' : 'text-muted-foreground'"
            data-testid="artifact-preview-tab"
            @click="mode = 'preview'"
          >
            <Eye class="size-3.5" /> {{ t('artifacts.preview') }}
          </button>
        </div>
        <span class="inline-flex min-w-0 items-center gap-1 text-xs text-muted-foreground" aria-live="polite">
          <Loader2 v-if="ed.saveState.value === 'saving'" class="size-3 animate-spin" />
          <Check v-else-if="ed.saveState.value === 'saved'" class="size-3" />
          <TriangleAlert v-else-if="ed.saveState.value === 'error'" class="size-3 text-destructive" />
          <span class="truncate">{{ ed.saveState.value === 'error' ? ed.saveError.value : ed.saveState.value === 'idle' ? '' : t(`artifacts.save.${ed.saveState.value}`) }}</span>
        </span>
        <div class="ml-auto flex shrink-0 items-center gap-1.5">
          <select
            v-model="doc.visibility"
            class="h-8 max-w-[9.5rem] rounded-md border bg-background px-2 text-sm sm:max-w-[13rem]"
            :aria-label="t('artifacts.visibility')"
            data-testid="artifact-visibility"
          >
            <option v-for="v in VISIBILITY_ORDER" :key="v" :value="v">{{ t(`artifacts.visibilityOptions.${v}`) }}</option>
          </select>
          <Button variant="outline" size="icon" class="size-8" :title="t('artifacts.copyLink')" :aria-label="t('artifacts.copyLink')" @click="copyLink">
            <Link2 class="size-4" />
          </Button>
          <Button as-child variant="outline" size="icon" class="size-8">
            <a :href="`/a/${id}`" target="_blank" rel="noopener" :title="t('artifacts.openPage')" :aria-label="t('artifacts.openPage')"><ExternalLink class="size-4" /></a>
          </Button>
          <Button variant="ghost" size="icon" class="size-8 text-muted-foreground hover:text-destructive" :aria-label="t('artifacts.delete')" @click="remove">
            <Trash2 class="size-4" />
          </Button>
        </div>
      </div>

      <!-- Media an audience would not see -->
      <div
        v-if="ed.warnings.value.length"
        class="mb-4 flex gap-2 rounded-xl border border-amber-500/40 bg-amber-500/10 p-3 text-sm"
        role="status"
      >
        <TriangleAlert class="mt-0.5 size-4 shrink-0 text-amber-600 dark:text-amber-400" />
        <div class="min-w-0">
          <p>{{ t('artifacts.mediaWarning', { n: ed.warnings.value.length }, ed.warnings.value.length) }}</p>
          <p class="mt-1 flex flex-wrap gap-x-3">
            <NuxtLink
              v-for="w in ed.warnings.value.filter((x) => x.request_id)"
              :key="w.asset_id"
              :to="`/dashboard/inference/requests/${w.request_id}`"
              class="underline underline-offset-2"
            >{{ t('artifacts.openGeneration') }}</NuxtLink>
          </p>
        </div>
      </div>

      <!-- Preview -->
      <div v-if="mode === 'preview'" class="py-4">
        <ArtifactView :title="doc.title" :summary="doc.summary" :blocks="doc.blocks" :artifact-id="id" />
      </div>

      <!-- Edit -->
      <div v-else class="space-y-4">
        <input
          v-model="doc.title"
          class="w-full bg-transparent text-2xl font-bold tracking-tight outline-none placeholder:text-muted-foreground/50 sm:text-3xl"
          :placeholder="t('artifacts.titlePlaceholder')"
          :aria-label="t('artifacts.titleLabel')"
          maxlength="200"
          data-testid="artifact-title"
        >
        <input
          v-model="doc.summary"
          class="w-full bg-transparent text-base text-muted-foreground outline-none placeholder:text-muted-foreground/50"
          :placeholder="t('artifacts.summaryPlaceholder')"
          :aria-label="t('artifacts.summaryLabel')"
          maxlength="500"
        >

        <!-- Models -->
        <div class="grid gap-2 rounded-2xl border bg-muted/30 p-3 sm:grid-cols-3">
          <label class="min-w-0 space-y-1">
            <span class="text-xs font-medium text-muted-foreground">{{ t('artifacts.models.writer') }}</span>
            <ModelPicker v-model="ed.writer.value" :models="ed.llms.value" :loading="ed.modelsLoading.value" block />
          </label>
          <label class="min-w-0 space-y-1">
            <span class="text-xs font-medium text-muted-foreground">{{ t('artifacts.models.image') }}</span>
            <ModelPicker v-model="ed.imageModel.value" :models="ed.imageModels.value" :loading="ed.modelsLoading.value" block />
          </label>
          <label class="min-w-0 space-y-1">
            <span class="text-xs font-medium text-muted-foreground">{{ t('artifacts.models.video') }}</span>
            <ModelPicker v-model="ed.videoModel.value" :models="ed.videoModels.value" :loading="ed.modelsLoading.value" block />
          </label>
          <p v-if="!ed.modelsLoading.value && !ed.llms.value.length" class="text-sm text-muted-foreground sm:col-span-3">
            {{ t('artifacts.errors.noWriter') }}
          </p>
        </div>

        <!-- Draft with AI -->
        <section class="rounded-2xl border bg-card p-3 shadow-sm sm:p-4" data-testid="artifact-draft">
          <button
            v-if="!showDraft && !draft.running"
            type="button"
            class="flex w-full items-center gap-2 text-left text-sm font-medium"
            @click="showDraft = true"
          >
            <Sparkles class="size-4 text-primary" /> {{ t('artifacts.draft.open') }}
          </button>
          <template v-else>
            <h2 class="flex items-center gap-2 font-semibold">
              <Sparkles class="size-4 text-primary" /> {{ t('artifacts.draft.title') }}
            </h2>
            <p class="mt-1 text-sm text-muted-foreground">{{ t('artifacts.draft.body') }}</p>
            <textarea
              v-model="brief"
              rows="3"
              class="mt-3 block w-full resize-y rounded-lg border bg-background p-3 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
              :placeholder="t('artifacts.draft.placeholder')"
              :aria-label="t('artifacts.draft.title')"
              :disabled="draft.running"
              data-testid="artifact-brief"
              @keydown.meta.enter.prevent="startDraft"
              @keydown.ctrl.enter.prevent="startDraft"
            />
            <div class="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
              <label class="inline-flex items-center gap-1.5">
                {{ t('artifacts.draft.images') }}
                <select v-model.number="counts.images" class="h-8 rounded-md border bg-background px-2" :disabled="draft.running">
                  <option v-for="n in [0, 1, 2, 3, 4]" :key="n" :value="n">{{ n }}</option>
                </select>
              </label>
              <label class="inline-flex items-center gap-1.5">
                {{ t('artifacts.draft.html') }}
                <select v-model.number="counts.html" class="h-8 rounded-md border bg-background px-2" :disabled="draft.running">
                  <option v-for="n in [0, 1, 2, 3]" :key="n" :value="n">{{ n }}</option>
                </select>
              </label>
              <label class="inline-flex items-center gap-1.5">
                {{ t('artifacts.draft.video') }}
                <select v-model.number="counts.video" class="h-8 rounded-md border bg-background px-2" :disabled="draft.running || !ed.videoModels.value.length">
                  <option v-for="n in [0, 1]" :key="n" :value="n">{{ n }}</option>
                </select>
              </label>
              <div class="ml-auto flex gap-2">
                <Button v-if="draft.running" variant="secondary" size="sm" class="gap-1.5" @click="ed.stopDraft">
                  <Square class="size-3.5" /> {{ t('artifacts.stop') }}
                </Button>
                <Button
                  v-else
                  size="sm"
                  class="gap-1.5"
                  :disabled="!brief.trim() || !ed.writer.value"
                  data-testid="artifact-draft-go"
                  @click="startDraft"
                >
                  <Sparkles class="size-4" /> {{ t('artifacts.draft.go') }}
                </Button>
              </div>
            </div>
            <p v-if="draftError" class="mt-2 text-sm text-destructive" role="alert">{{ draftError }}</p>
            <div v-if="draft.running" class="mt-3 max-h-80 overflow-auto rounded-lg border bg-muted/40 p-3">
              <p class="mb-2 inline-flex items-center gap-1.5 text-xs text-muted-foreground">
                <Loader2 class="size-3 animate-spin" /> {{ t('artifacts.draft.writing') }}
              </p>
              <MarkdownRenderer :content="draft.text || '…'" />
            </div>
          </template>
        </section>

        <div v-if="pendingMedia && !draft.filling" class="flex flex-wrap items-center gap-2 rounded-xl border border-dashed p-3 text-sm">
          <span class="text-muted-foreground">{{ t('artifacts.pending', { n: pendingMedia }, pendingMedia) }}</span>
          <Button size="sm" variant="outline" class="ml-auto gap-1.5" @click="ed.fillAll">
            <Sparkles class="size-4" /> {{ t('artifacts.fillAll') }}
          </Button>
        </div>

        <!-- Blocks -->
        <template v-for="(b, i) in doc.blocks" :key="b.id">
          <ArtifactBlockEditor :block-id="b.id" :index="i" :count="doc.blocks.length" />
          <div class="flex justify-center">
            <ArtifactAddBlockMenu @add="(type) => add(type, b.id)" />
          </div>
        </template>

        <div v-if="!doc.blocks.length" class="flex flex-col items-center gap-3 rounded-2xl border border-dashed px-4 py-10 text-center">
          <p class="text-sm text-muted-foreground">{{ t('artifacts.emptyBlocks') }}</p>
          <ArtifactAddBlockMenu label @add="(type) => add(type)" />
        </div>
      </div>
    </template>
  </div>
</template>
