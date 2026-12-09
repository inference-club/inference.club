<script setup lang="ts">
// One block in the Artifacts editor. Text is Markdown; media blocks are made
// from a prompt or picked from earlier generations; an HTML block is written
// by an LLM, previewed live in a sandbox, refined, or edited by hand.
import { computed, inject, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import {
  ArrowDown, ArrowUp, Code2, Eye, Film, FolderOpen, Image as ImageIcon, Loader2, Music,
  RefreshCw, Sparkles, Square, Trash2, Type, Wand2,
} from 'lucide-vue-next'
import { ARTIFACT_EDITOR } from '@/composables/useArtifactEditor'
import type { ArtifactBlock, HtmlAspect } from '@/utils/artifactPrompts'

// Takes the block's id and edits the live block in the editor's document, so
// generations that finish later land on the same object.
const props = defineProps<{ blockId: string; index: number; count: number }>()
const ed = inject(ARTIFACT_EDITOR)!
const { t } = useI18n()

const EMPTY: ArtifactBlock = { id: '', type: 'text' }
const block = computed<ArtifactBlock>(() => ed.blocks.value.find((x) => x.id === props.blockId) ?? EMPTY)
const b = block
const run = computed(() => ed.runs.get(b.value.id))
const error = computed(() => {
  const e = ed.errors.get(b.value.id)
  if (!e) return ''
  return ['noWriter', 'noImageModel', 'noVideoModel'].includes(e) ? t(`artifacts.errors.${e}`) : e
})

const ICONS = { text: Type, image: ImageIcon, video: Film, audio: Music, html: Code2 }

// Elapsed seconds while something runs.
const now = ref(Date.now())
let tick: ReturnType<typeof setInterval> | null = null
watch(run, (r) => {
  if (r && !tick) tick = setInterval(() => (now.value = Date.now()), 1000)
  if (!r && tick) {
    clearInterval(tick)
    tick = null
  }
}, { immediate: true })
onBeforeUnmount(() => tick && clearInterval(tick))
const elapsed = computed(() => (run.value ? Math.max(0, Math.round((now.value - run.value.started) / 1000)) : 0))

const rows = (s: string | undefined, min = 3, max = 24) =>
  Math.min(max, Math.max(min, (s || '').split('\n').length + 1))

// --- HTML ---------------------------------------------------------------
const showCode = ref(false)
const change = ref('')
const codeEl = ref<HTMLElement | null>(null)
watch(() => run.value?.stream, async () => {
  await nextTick()
  if (codeEl.value) codeEl.value.scrollTop = codeEl.value.scrollHeight
})
const applyChange = async () => {
  const c = change.value.trim()
  if (!c) return
  await ed.generateHtml(b.value.id, c)
  if (!ed.errors.has(b.value.id)) change.value = ''
}
const ASPECTS: HtmlAspect[] = ['16/9', '4/3', '1/1', '3/4', 'tall']
const streamLines = computed(() => (run.value?.stream || '').split('\n').length)

// --- media picking ------------------------------------------------------
const picking = ref(false)
const pickKind = computed(() => (b.value.type === 'image' ? 'image' : b.value.type === 'video' ? 'video' : 'audio'))
const onPick = (p: { ref: string; url: string; label: string }) => {
  const blk = b.value
  blk.url = p.url
  blk.asset_id = p.ref.replace(/^asset:/, '')
  blk.job_id = undefined
  if (blk.type === 'audio') blk.title ||= p.label
  if (blk.type === 'image') blk.alt ||= p.label
  if (blk.type !== 'audio' && !blk.prompt) blk.prompt = p.label
}
const clearMedia = () => {
  b.value.url = undefined
  b.value.asset_id = undefined
}

const generate = () => {
  if (b.value.type === 'image') ed.generateImage(b.value.id)
  else if (b.value.type === 'video') ed.generateVideo(b.value.id)
  else if (b.value.type === 'html') ed.generateHtml(b.value.id)
}
const hasResult = computed(() => !!(b.value.url || b.value.html || b.value.job_id))
const modelFor = computed(() =>
  b.value.type === 'image' ? ed.imageModel.value : b.value.type === 'video' ? ed.videoModel.value : ed.writer.value,
)
</script>

<template>
  <section
    class="rounded-2xl border bg-card shadow-sm"
    :data-testid="`artifact-block-${block.type}`"
  >
    <!-- Header -->
    <div class="flex items-center gap-2 border-b px-3 py-2">
      <component :is="ICONS[block.type]" class="size-4 shrink-0 text-muted-foreground" />
      <span class="min-w-0 truncate text-sm font-medium">{{ t(`artifacts.blocks.${block.type}.name`) }}</span>
      <span v-if="run" class="inline-flex shrink-0 items-center gap-1 text-xs text-muted-foreground">
        <Loader2 class="size-3.5 animate-spin" />
        {{ t(`artifacts.running.${run.kind}`) }} · {{ elapsed }}s
      </span>
      <div class="ml-auto flex shrink-0 items-center">
        <Button variant="ghost" size="icon" class="size-8" :disabled="index === 0" :aria-label="t('artifacts.moveUp')" @click="ed.moveBlock(block.id, -1)">
          <ArrowUp class="size-4" />
        </Button>
        <Button variant="ghost" size="icon" class="size-8" :disabled="index === count - 1" :aria-label="t('artifacts.moveDown')" @click="ed.moveBlock(block.id, 1)">
          <ArrowDown class="size-4" />
        </Button>
        <Button variant="ghost" size="icon" class="size-8 text-muted-foreground hover:text-destructive" :aria-label="t('artifacts.removeBlock')" @click="ed.removeBlock(block.id)">
          <Trash2 class="size-4" />
        </Button>
      </div>
    </div>

    <div class="space-y-3 p-3">
      <!-- Text -->
      <textarea
        v-if="block.type === 'text'"
        v-model="block.markdown"
        :rows="rows(block.markdown, 4, 30)"
        class="block w-full resize-y rounded-lg border bg-background p-3 text-sm leading-relaxed outline-none focus-visible:ring-2 focus-visible:ring-ring"
        :placeholder="t('artifacts.blocks.text.placeholder')"
        :aria-label="t('artifacts.blocks.text.name')"
      />

      <template v-else>
        <!-- Result -->
        <template v-if="block.type === 'html'">
          <div v-if="run?.kind === 'html'" class="overflow-hidden rounded-xl border bg-zinc-950">
            <div class="flex items-center justify-between border-b border-white/10 px-3 py-1.5 text-xs text-zinc-400">
              <span>{{ t('artifacts.html.writing', { n: streamLines }) }}</span>
              <span class="truncate pl-2">{{ ed.writer.value }}</span>
            </div>
            <pre
              ref="codeEl"
              class="m-0 max-h-72 overflow-auto whitespace-pre-wrap break-all p-3 font-mono text-[11px] leading-snug text-zinc-200"
            >{{ run.stream || '…' }}</pre>
          </div>
          <template v-else-if="block.html">
            <ArtifactHtmlFrame v-if="!showCode" :html="block.html" :aspect="block.aspect" :title="block.title || block.prompt" />
            <textarea
              v-else
              v-model="block.html"
              rows="18"
              spellcheck="false"
              class="block w-full resize-y rounded-lg border bg-zinc-950 p-3 font-mono text-xs leading-snug text-zinc-100 outline-none"
              :aria-label="t('artifacts.html.code')"
            />
            <div class="flex flex-wrap items-center gap-2">
              <Button variant="outline" size="sm" class="gap-1.5" @click="showCode = !showCode">
                <component :is="showCode ? Eye : Code2" class="size-4" />
                {{ showCode ? t('artifacts.html.preview') : t('artifacts.html.code') }}
              </Button>
              <label class="inline-flex items-center gap-1.5 text-sm text-muted-foreground">
                {{ t('artifacts.html.shape') }}
                <select v-model="block.aspect" class="h-8 rounded-md border bg-background px-2 text-sm text-foreground">
                  <option v-for="a in ASPECTS" :key="a" :value="a">{{ t(`artifacts.html.aspects.${a.replace('/', 'x')}`) }}</option>
                </select>
              </label>
              <span v-if="block.model" class="ml-auto truncate text-xs text-muted-foreground">{{ block.model }}</span>
            </div>
            <form class="flex gap-2" @submit.prevent="applyChange">
              <input
                v-model="change"
                class="h-9 min-w-0 flex-1 rounded-md border bg-background px-3 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
                :placeholder="t('artifacts.html.changePlaceholder')"
                :aria-label="t('artifacts.html.change')"
                data-testid="artifact-html-change"
              >
              <Button type="submit" size="sm" class="h-9 shrink-0 gap-1.5" :disabled="!change.trim() || !!run">
                <Wand2 class="size-4" /> <span class="hidden sm:inline">{{ t('artifacts.html.change') }}</span>
              </Button>
            </form>
          </template>
        </template>

        <template v-else-if="block.type === 'image'">
          <div v-if="run" class="flex aspect-video animate-pulse items-center justify-center rounded-xl border bg-muted text-sm text-muted-foreground">
            <Loader2 class="mr-2 size-4 animate-spin" /> {{ t('artifacts.running.image') }}
          </div>
          <img v-else-if="block.url" :src="block.url" :alt="block.alt || block.prompt || ''" class="w-full rounded-xl border">
        </template>

        <template v-else-if="block.type === 'video'">
          <div v-if="block.job_id || run" class="flex aspect-video items-center justify-center rounded-xl border bg-muted text-center text-sm text-muted-foreground">
            <Loader2 class="mr-2 size-4 shrink-0 animate-spin" /> {{ t('artifacts.video.rendering') }}
          </div>
          <video v-else-if="block.url" :src="block.url" controls playsinline class="w-full rounded-xl border bg-black" />
        </template>

        <template v-else-if="block.type === 'audio'">
          <div v-if="block.url" class="space-y-2">
            <input
              v-model="block.title"
              class="h-9 w-full rounded-md border bg-background px-3 text-sm outline-none"
              :placeholder="t('artifacts.blocks.audio.titlePlaceholder')"
              :aria-label="t('artifacts.blocks.audio.titlePlaceholder')"
            >
            <audio :src="block.url" controls class="w-full" />
          </div>
          <p v-else class="text-sm text-muted-foreground">{{ t('artifacts.blocks.audio.empty') }}</p>
        </template>

        <!-- Prompt -->
        <div v-if="block.type !== 'audio'" class="space-y-2">
          <textarea
            v-model="block.prompt"
            :rows="rows(block.prompt, 2, 8)"
            class="block w-full resize-y rounded-lg border bg-background p-3 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
            :placeholder="t(`artifacts.blocks.${block.type}.placeholder`)"
            :aria-label="t('artifacts.prompt')"
            :data-testid="`artifact-prompt-${block.type}`"
            @keydown.meta.enter.prevent="generate"
            @keydown.ctrl.enter.prevent="generate"
          />
        </div>

        <!-- Actions -->
        <div class="flex flex-wrap items-center gap-2">
          <template v-if="block.type !== 'audio'">
            <Button
              v-if="run && run.kind !== 'video'"
              size="sm"
              variant="secondary"
              class="gap-1.5"
              @click="ed.stop(block.id)"
            >
              <Square class="size-3.5" /> {{ t('artifacts.stop') }}
            </Button>
            <Button
              v-else
              size="sm"
              class="gap-1.5"
              :disabled="!block.prompt?.trim() || !!run || !!block.job_id"
              :data-testid="`artifact-generate-${block.type}`"
              @click="generate"
            >
              <component :is="hasResult ? RefreshCw : Sparkles" class="size-4" />
              {{ hasResult ? t(`artifacts.blocks.${block.type}.redo`) : t(`artifacts.blocks.${block.type}.make`) }}
            </Button>
          </template>
          <Button
            v-if="block.type !== 'html'"
            size="sm"
            variant="outline"
            class="gap-1.5"
            :disabled="!!run"
            @click="picking = true"
          >
            <FolderOpen class="size-4" /> {{ t('artifacts.pick') }}
          </Button>
          <Button v-if="block.url && block.type !== 'html'" size="sm" variant="ghost" class="text-muted-foreground" @click="clearMedia">
            {{ t('artifacts.clearMedia') }}
          </Button>
          <span v-if="block.type !== 'audio' && modelFor" class="ml-auto min-w-0 truncate text-xs text-muted-foreground">
            {{ modelFor }}
          </span>
        </div>

        <p v-if="error" class="text-sm text-destructive" role="alert">{{ error }}</p>

        <input
          v-model="block.caption"
          class="h-9 w-full rounded-md border bg-background px-3 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
          :placeholder="t('artifacts.caption')"
          :aria-label="t('artifacts.caption')"
        >
      </template>
    </div>

    <MediaAssetPicker
      v-if="block.type !== 'html' && block.type !== 'text'"
      v-model:open="picking"
      :kind="pickKind"
      @select="onPick"
    />
  </section>
</template>
