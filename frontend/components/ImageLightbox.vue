<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Check, ChevronLeft, ChevronRight, Copy, ExternalLink, Info, X } from 'lucide-vue-next'

const { t } = useI18n()
const { current, list, index, prev, next, close, hasNav, about } = useImageLightbox()

// The details panel (prompt, model, seed…). On a wide screen it slides out
// when the pointer reaches the right edge, and stays if pinned with the
// button or the "i" key. On a phone the button opens it as a sheet.
const pinned = ref(false)
const peek = ref(false)
const copied = ref(false)
const togglePinned = () => { pinned.value = !pinned.value }
const copy = async () => {
  if (!about.value?.prompt) return
  try {
    await navigator.clipboard.writeText(about.value.prompt)
    copied.value = true
    setTimeout(() => { copied.value = false }, 1600)
  } catch { /* clipboard not available: nothing to do */ }
}
watch(current, (v) => { if (!v) { peek.value = false; copied.value = false } })

const onKey = (e: KeyboardEvent) => {
  if (!current.value) return
  if (e.key === 'Escape') close()
  else if (e.key === 'ArrowLeft') prev()
  else if (e.key === 'ArrowRight') next()
  else if (e.key === 'i' && about.value) togglePinned()
}
onMounted(() => window.addEventListener('keydown', onKey))
onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
</script>

<template>
  <Teleport to="body">
    <Transition name="lb-fade">
      <div
        v-if="current"
        class="fixed inset-0 z-[100] flex bg-black/85 backdrop-blur-sm"
        data-testid="image-lightbox"
        @click="close"
      >
        <!-- Picture -->
        <div class="relative flex min-w-0 flex-1 items-center justify-center p-4">
          <img
            :src="current"
            :alt="about?.title || 'Generated image'"
            class="max-h-[92vh] max-w-full rounded-lg object-contain shadow-2xl"
            :class="about && (pinned || peek) ? 'max-sm:max-h-[48vh]' : ''"
            @click.stop
          />

          <!-- Prev / Next arrows -->
          <template v-if="hasNav">
            <button
              class="absolute left-3 top-1/2 flex size-11 -translate-y-1/2 items-center justify-center rounded-full bg-white/15 text-white transition-colors hover:bg-white/30"
              title="Previous (←)"
              @click.stop="prev"
            >
              <ChevronLeft class="size-6" />
            </button>
            <button
              class="absolute right-3 top-1/2 flex size-11 -translate-y-1/2 items-center justify-center rounded-full bg-white/15 text-white transition-colors hover:bg-white/30"
              title="Next (→)"
              @click.stop="next"
            >
              <ChevronRight class="size-6" />
            </button>
          </template>

          <!-- Top-right controls -->
          <div class="absolute right-4 top-4 flex items-center gap-2" @click.stop>
            <button
              v-if="about"
              class="flex h-9 items-center gap-1.5 rounded-full px-3 text-sm text-white transition-colors"
              :class="pinned ? 'bg-white/35' : 'bg-white/15 hover:bg-white/25'"
              :aria-pressed="pinned"
              :title="`${t('lightbox.details')} (i)`"
              data-testid="lightbox-details-toggle"
              @click="togglePinned"
            >
              <Info class="size-4" /> <span class="max-sm:sr-only">{{ t('lightbox.details') }}</span>
            </button>
            <a
              :href="current"
              target="_blank"
              rel="noopener"
              class="flex size-9 items-center justify-center rounded-full bg-white/15 text-white hover:bg-white/25"
              title="Open in new tab"
            >
              <ExternalLink class="size-4" />
            </a>
            <button
              class="flex size-9 items-center justify-center rounded-full bg-white/15 text-white hover:bg-white/25"
              title="Close (Esc)"
              @click="close"
            >
              <X class="size-5" />
            </button>
          </div>

          <!-- Position counter -->
          <div
            v-if="hasNav"
            class="absolute bottom-4 left-1/2 -translate-x-1/2 rounded-full bg-black/50 px-3 py-1 text-xs tabular-nums text-white/80"
            @click.stop
          >
            {{ index + 1 }} / {{ list.length }}
          </div>

          <!-- Pointing at the right edge brings the details out. -->
          <div
            v-if="about && !pinned"
            class="absolute inset-y-0 right-0 hidden w-10 sm:block"
            @mouseenter="peek = true"
            @click.stop
          />
        </div>

        <!-- Details: a side panel on wide screens, a sheet on phones. -->
        <Transition name="lb-panel">
          <aside
            v-if="about && (pinned || peek)"
            class="lb-panel fixed inset-x-0 bottom-0 z-10 max-h-[46vh] overflow-y-auto rounded-t-2xl border-t border-white/10 bg-neutral-950/95 p-5 text-white shadow-2xl sm:static sm:max-h-none sm:w-[22rem] sm:shrink-0 sm:rounded-none sm:border-l sm:border-t-0 sm:p-6"
            data-testid="lightbox-details"
            @click.stop
            @mouseleave="peek = false"
          >
            <h2 v-if="about.title" class="pr-8 text-lg font-semibold leading-snug">{{ about.title }}</h2>
            <template v-if="about.prompt">
              <div class="mt-4 flex items-center justify-between gap-3">
                <p class="font-mono text-[11px] uppercase tracking-wider text-white/55">{{ t('lightbox.prompt') }}</p>
                <button
                  class="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs text-white/70 transition-colors hover:bg-white/10 hover:text-white"
                  @click="copy"
                >
                  <component :is="copied ? Check : Copy" class="size-3.5" />
                  {{ copied ? t('lightbox.copied') : t('lightbox.copy') }}
                </button>
              </div>
              <p class="mt-1.5 break-words text-sm leading-relaxed text-white/90">{{ about.prompt }}</p>
            </template>
            <dl v-if="about.facts?.length" class="mt-5 grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
              <template v-for="f in about.facts" :key="f.label">
                <dt class="text-white/55">{{ f.label }}</dt>
                <dd class="min-w-0 break-words text-right font-mono text-[13px] text-white/90">{{ f.value }}</dd>
              </template>
            </dl>
          </aside>
        </Transition>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.lb-fade-enter-active,
.lb-fade-leave-active {
  transition: opacity 0.15s ease;
}
.lb-fade-enter-from,
.lb-fade-leave-to {
  opacity: 0;
}
.lb-panel-enter-active,
.lb-panel-leave-active {
  transition: transform 0.25s cubic-bezier(0.2, 0.7, 0.2, 1), opacity 0.2s;
}
.lb-panel-enter-from,
.lb-panel-leave-to {
  opacity: 0;
  transform: translateY(24px);
}
@media (min-width: 640px) {
  .lb-panel-enter-active,
  .lb-panel-leave-active {
    transition: margin-right 0.25s cubic-bezier(0.2, 0.7, 0.2, 1), opacity 0.2s;
  }
  .lb-panel-enter-from,
  .lb-panel-leave-to {
    transform: none;
    margin-right: -22rem;
  }
}
</style>
