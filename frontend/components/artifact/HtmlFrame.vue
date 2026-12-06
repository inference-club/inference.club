<script setup lang="ts">
// A model-written HTML page, run safely. The iframe gets `allow-scripts` but
// NOT `allow-same-origin`, so the page has an opaque origin: no cookies, no
// session, no reach into this app's DOM or API. It can load libraries from
// public CDNs and go full screen.
import { computed, ref, watch } from 'vue'
import { ExternalLink, Maximize2, RotateCcw } from 'lucide-vue-next'
import { ASPECT_STYLE, type HtmlAspect } from '@/utils/artifactPrompts'

const props = withDefaults(
  defineProps<{
    html: string
    aspect?: HtmlAspect
    title?: string
    /** Link to the block's own full-window page, when it has one. */
    playUrl?: string
    /** Fill the parent instead of keeping an aspect ratio (the play page). */
    fill?: boolean
    controls?: boolean
  }>(),
  { aspect: '16/9', controls: true, title: '', playUrl: '' },
)

const { t } = useI18n()
const wrap = ref<HTMLElement | null>(null)
const key = ref(0)
const doc = computed(() => props.html)
watch(doc, () => key.value++)

const reload = () => key.value++
const fullscreen = async () => {
  const el = wrap.value
  if (!el) return
  try {
    if (document.fullscreenElement) await document.exitFullscreen()
    else await el.requestFullscreen()
  } catch {
    /* iOS Safari has no element fullscreen; the play page is the fallback */
    if (props.playUrl) window.open(props.playUrl, '_blank')
  }
}
</script>

<template>
  <div
    ref="wrap"
    class="group relative w-full overflow-hidden bg-black [&:fullscreen]:rounded-none"
    :class="fill ? 'h-full' : 'rounded-xl border'"
    :style="fill ? undefined : ASPECT_STYLE[aspect]"
  >
    <iframe
      :key="key"
      :srcdoc="doc"
      :title="title || t('artifacts.html.frameTitle')"
      sandbox="allow-scripts allow-pointer-lock allow-popups allow-modals"
      allow="fullscreen; autoplay; gamepad; xr-spatial-tracking; accelerometer; gyroscope"
      referrerpolicy="no-referrer"
      loading="lazy"
      class="absolute inset-0 h-full w-full border-0"
      data-testid="artifact-frame"
    />
    <div
      v-if="controls"
      class="absolute right-2 top-2 flex gap-1 opacity-100 transition-opacity sm:opacity-0 sm:group-hover:opacity-100 sm:focus-within:opacity-100"
    >
      <button
        type="button"
        class="rounded-md bg-black/60 p-1.5 text-white backdrop-blur hover:bg-black/80"
        :title="t('artifacts.html.reload')"
        :aria-label="t('artifacts.html.reload')"
        @click="reload"
      >
        <RotateCcw class="size-4" />
      </button>
      <a
        v-if="playUrl"
        :href="playUrl"
        target="_blank"
        rel="noopener"
        class="rounded-md bg-black/60 p-1.5 text-white backdrop-blur hover:bg-black/80"
        :title="t('artifacts.html.openPage')"
        :aria-label="t('artifacts.html.openPage')"
      >
        <ExternalLink class="size-4" />
      </a>
      <button
        type="button"
        class="rounded-md bg-black/60 p-1.5 text-white backdrop-blur hover:bg-black/80"
        :title="t('artifacts.html.fullscreen')"
        :aria-label="t('artifacts.html.fullscreen')"
        data-testid="artifact-fullscreen"
        @click="fullscreen"
      >
        <Maximize2 class="size-4" />
      </button>
    </div>
  </div>
</template>
