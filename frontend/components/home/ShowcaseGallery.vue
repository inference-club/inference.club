<script setup lang="ts">
// "Made here": the club's own work, served as static files so the homepage
// shows the same pieces on every deployment. The list comes from
// public/showcase/index.json, written by scripts/showcase/generate.py; each
// entry carries the model, GPU, time taken and seed that made it.
//
// The pictures drift past in two rows. Pointing at a row holds it; clicking a
// picture opens it large, with a panel that says how it was made. The rows
// stay still while that is open.
import { computed } from 'vue'
import index from '~/public/showcase/index.json'
import { prettyGpuModel } from '@/composables/useMachineForm'
import type { LightboxDetails } from '@/composables/useImageLightbox'

interface Piece {
  id: string
  kind: 'image' | 'music' | 'video' | 'speech' | 'chat'
  title: string
  model: string
  prompt?: string
  seed?: number | null
  gpu?: string | null
  seconds?: number | null
  length?: number | null
  src?: string
  thumb?: string
  size?: string
  cover?: string
}

const { t } = useI18n()
const lightbox = useImageLightbox()
const url = (f?: string) => (f ? `/showcase/${f}` : '')
// Width and height reserve the picture's space, so nothing jumps as it loads.
const dims = (p: Piece) => (p.size || '1024x1024').split('x').map(Number)

const pieces = index.items as Piece[]
// Covers belong to their songs, not to the picture wall.
const pictures = pieces.filter((p) => p.kind === 'image' && !p.id.startsWith('cover-'))
const songs = pieces.filter((p) => p.kind === 'music')
const voice = pieces.find((p) => p.kind === 'speech')
const hasVideo = pieces.some((p) => p.kind === 'video')

// Two rows; a picture keeps its place in the whole list for the lightbox.
const numbered = pictures.map((p, i) => ({ p, i }))
const rows = [numbered.filter((_, k) => k % 2 === 0), numbered.filter((_, k) => k % 2 === 1)]
const urls = pictures.map((p) => url(p.src))
const details = computed<LightboxDetails[]>(() =>
  pictures.map((p) => ({
    title: p.title,
    prompt: p.prompt,
    facts: [
      { label: t('landing.gallery.facts.model'), value: p.model },
      ...(p.seed != null ? [{ label: t('landing.gallery.facts.seed'), value: String(p.seed) }] : []),
      ...(p.gpu ? [{ label: t('landing.gallery.facts.gpu'), value: prettyGpuModel(p.gpu) }] : []),
      ...(p.seconds ? [{ label: t('landing.gallery.facts.time'), value: t('landing.gallery.seconds', { n: p.seconds }) }] : []),
      ...(p.size ? [{ label: t('landing.gallery.facts.size'), value: p.size.replace('x', ' × ') }] : []),
    ],
  })),
)
const open = (i: number) => lightbox.openList(urls, i, details.value)
</script>

<template>
  <section id="made-here" class="scroll-mt-16 py-14 sm:py-20" data-testid="showcase-gallery">
    <div class="mx-auto max-w-6xl px-4 sm:px-6 lg:px-8">
      <div class="mb-8 max-w-2xl">
        <p class="mb-3 font-mono text-xs uppercase tracking-wider text-muted-foreground">{{ t('landing.gallery.eyebrow') }}</p>
        <h2 class="text-3xl font-bold tracking-tight sm:text-5xl">{{ t('landing.gallery.title') }}</h2>
        <p class="mt-4 text-muted-foreground">{{ t('landing.gallery.subtitle') }}</p>
      </div>
    </div>

    <!-- Pictures: two drifting rows, full width. -->
    <div
      class="picture-wall space-y-3 overflow-hidden"
      :class="lightbox.isOpen.value ? 'is-held' : ''"
      data-testid="picture-marquee"
    >
      <div v-for="(row, r) in rows" :key="r" class="picture-row flex w-max gap-3" :class="r % 2 ? 'is-reverse' : ''">
        <!-- Each row holds its pictures twice so the drift loops without a seam. -->
        <template v-for="pass in 2" :key="pass">
          <button
            v-for="{ p, i } in row"
            :key="`${pass}-${p.id}`"
            type="button"
            class="group relative shrink-0 cursor-zoom-in overflow-hidden rounded-xl border bg-muted focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
            :aria-label="`${t('landing.gallery.open')}: ${p.title}`"
            :aria-hidden="pass === 2 ? 'true' : undefined"
            :tabindex="pass === 2 ? -1 : undefined"
            @click="open(i)"
          >
            <img
              :src="url(p.thumb)"
              :alt="pass === 1 ? p.title : ''"
              :width="dims(p)[0]"
              :height="dims(p)[1]"
              :loading="pass === 1 ? 'eager' : 'lazy'"
              decoding="async"
              class="h-44 w-auto transition duration-500 group-hover:scale-[1.04] sm:h-60 lg:h-72"
            />
            <span class="pointer-events-none absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/75 to-transparent px-3 pb-2 pt-8 text-left text-sm font-medium text-white opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100">
              {{ p.title }}
            </span>
          </button>
        </template>
      </div>
    </div>

    <!-- Songs and a voice, small. -->
    <div class="mx-auto mt-8 max-w-6xl px-4 sm:px-6 lg:px-8">
      <div class="grid gap-3 sm:grid-cols-2 lg:grid-cols-4 *:min-w-0">
        <HomeListenTile
          v-for="s in songs"
          :key="s.id"
          :src="url(s.src)"
          :title="s.title"
          :subtitle="`${s.model}${s.gpu ? ' · ' + prettyGpuModel(s.gpu) : ''}`"
          :cover="s.cover ? url(s.cover.replace('.webp', '-sm.webp')) : undefined"
          :seconds="s.length"
        />
        <HomeListenTile
          v-if="voice"
          :src="url(voice.src)"
          :title="t('landing.gallery.voice')"
          :subtitle="`${voice.model}${voice.gpu ? ' · ' + prettyGpuModel(voice.gpu) : ''}`"
          :seconds="voice.length"
        />
      </div>
      <p v-if="!hasVideo" class="mt-5 text-sm text-muted-foreground">{{ t('landing.gallery.videoNote') }}</p>
    </div>
  </section>
</template>

<style scoped>
.picture-row {
  animation: picture-drift 90s linear infinite;
}
.picture-row.is-reverse {
  animation-direction: reverse;
}
/* Hold still while a row is pointed at, a picture has focus, or one is open. */
.picture-row:hover,
.picture-row:focus-within,
.picture-wall.is-held .picture-row {
  animation-play-state: paused;
}
@keyframes picture-drift {
  from { transform: translateX(0); }
  to { transform: translateX(calc(-50% - 0.375rem)); }
}
@media (prefers-reduced-motion: reduce) {
  .picture-wall { overflow-x: auto; }
  .picture-row { animation: none; }
}
</style>
