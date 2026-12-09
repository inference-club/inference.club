<script setup lang="ts">
// Reads an artifact: its blocks in order, typeset as an article. Used by the
// editor's preview and the public page at /a/<id>.
import { ImageOff, Loader2 } from 'lucide-vue-next'
import type { ArtifactBlock } from '@/utils/artifactPrompts'

const props = defineProps<{
  title: string
  summary?: string
  blocks: ArtifactBlock[]
  /** Builds the full-window link for an HTML block. */
  artifactId?: string
  byline?: string
}>()

const { t } = useI18n()
const { open: openLightbox } = useImageLightbox()
const zoom = (b: ArtifactBlock) => openLightbox(b.url, { prompt: b.prompt, title: b.caption })
const playUrl = (b: ArtifactBlock) =>
  props.artifactId ? `/a/${props.artifactId}/play/${b.id}` : undefined
</script>

<template>
  <article class="mx-auto w-full max-w-3xl" data-testid="artifact-view">
    <header class="mb-8">
      <h1 class="break-words text-3xl font-bold tracking-tight sm:text-4xl">
        {{ title || t('artifacts.untitled') }}
      </h1>
      <p v-if="summary" class="mt-3 text-lg text-muted-foreground">{{ summary }}</p>
      <p v-if="byline" class="mt-3 text-sm text-muted-foreground">{{ byline }}</p>
    </header>

    <div class="space-y-8">
      <template v-for="b in blocks" :key="b.id">
        <MarkdownRenderer v-if="b.type === 'text'" :content="b.markdown" size="article" />

        <figure v-else-if="b.type === 'image'" class="space-y-2">
          <button
            v-if="b.url"
            type="button"
            class="block w-full overflow-hidden rounded-xl border"
            @click="zoom(b)"
          >
            <img :src="b.url" :alt="b.alt || b.prompt || ''" class="h-auto w-full" loading="lazy">
          </button>
          <div v-else class="flex aspect-video items-center justify-center rounded-xl border border-dashed text-muted-foreground">
            <ImageOff class="size-6" />
          </div>
          <figcaption v-if="b.caption" class="text-center text-sm text-muted-foreground">{{ b.caption }}</figcaption>
        </figure>

        <figure v-else-if="b.type === 'video'" class="space-y-2">
          <video
            v-if="b.url"
            :src="b.url"
            :poster="b.poster"
            controls
            playsinline
            loop
            class="w-full rounded-xl border bg-black"
          />
          <div v-else class="flex aspect-video items-center justify-center gap-2 rounded-xl border border-dashed text-sm text-muted-foreground">
            <Loader2 v-if="b.job_id" class="size-4 animate-spin" />
            {{ b.job_id ? t('artifacts.video.rendering') : t('artifacts.video.none') }}
          </div>
          <figcaption v-if="b.caption" class="text-center text-sm text-muted-foreground">{{ b.caption }}</figcaption>
        </figure>

        <figure v-else-if="b.type === 'audio' && b.url" class="space-y-2 rounded-xl border p-3">
          <p v-if="b.title" class="truncate text-sm font-medium">{{ b.title }}</p>
          <audio :src="b.url" controls class="w-full" />
          <figcaption v-if="b.caption" class="text-sm text-muted-foreground">{{ b.caption }}</figcaption>
        </figure>

        <figure v-else-if="b.type === 'html'" class="space-y-2">
          <ArtifactHtmlFrame
            v-if="b.html"
            :html="b.html"
            :aspect="b.aspect"
            :title="b.title || b.prompt"
            :play-url="playUrl(b)"
          />
          <figcaption v-if="b.caption" class="text-center text-sm text-muted-foreground">{{ b.caption }}</figcaption>
        </figure>
      </template>
    </div>
  </article>
</template>
