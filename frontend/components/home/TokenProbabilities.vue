<script setup lang="ts">
// A model writing one sentence, with its odds showing. For every word it
// produced, the API also returns how likely that word was and what else it
// weighed; this plays them back one word at a time. The data is a real answer
// saved by scripts/showcase/generate.py (the "probabilities" item), not a mock.
//
// It plays by itself while on screen. Pointing at a token (or tapping it)
// stops the playback and shows what else the model weighed for it. The panel
// is the same in both themes: a deep blue-green, like a terminal at night.
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { RotateCcw } from 'lucide-vue-next'
import showcase from '~/public/showcase/index.json'
import { prettyGpuModel } from '@/composables/useMachineForm'

interface Tok { t: string; p: number; alts: Array<{ t: string; p: number }> }
interface Piece { id: string; kind: string; model: string; prompt?: string; gpu?: string | null; tokens?: Tok[] }

const { t } = useI18n()

const piece = (showcase.items as Piece[]).find((p) => p.kind === 'logprobs')
const tokens = piece?.tokens ?? []

const shown = ref(tokens.length) // how many words are on the page (all, until it starts playing)
const focus = ref(Math.max(0, tokens.length - 1)) // whose alternatives are showing
const playing = ref(false)
const root = ref<HTMLElement | null>(null)
let timer: ReturnType<typeof setTimeout> | null = null
let io: IntersectionObserver | null = null

const current = computed(() => tokens[focus.value])
const pct = (p: number) => (p >= 0.995 ? '100%' : p < 0.005 ? '<1%' : `${Math.round(p * 100)}%`)
// The same colouring as the playground's viewer: a sure token is almost
// clear green, an unsure one glows amber, then red.
const bg = (p: number) => `hsla(${Math.round(p * 120)}, 85%, 52%, ${(0.1 + (1 - p) * 0.5).toFixed(3)})`
// Leading spaces are part of a token; show them as a real gap in the sentence
// and as a visible mark in the list of alternatives.
const visible = (s: string) => s.replace(/^ /, '␣').replace(/\n/g, '↵')

const stop = () => {
  playing.value = false
  if (timer) clearTimeout(timer)
  timer = null
}
const step = () => {
  if (!playing.value) return
  if (shown.value >= tokens.length) {
    // Rest on the finished sentence, then start over.
    timer = setTimeout(() => { shown.value = 0; step() }, 4500)
    return
  }
  shown.value += 1
  focus.value = shown.value - 1
  // Linger on the words where the model was unsure: they are the interesting ones.
  timer = setTimeout(step, tokens[focus.value].p < 0.5 ? 1100 : 320)
}
const play = () => {
  stop()
  playing.value = true
  shown.value = 0
  step()
}
const inspect = (i: number) => {
  stop()
  shown.value = tokens.length
  focus.value = i
}

onMounted(() => {
  if (!tokens.length || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
  io = new IntersectionObserver(([entry]) => {
    if (entry.isIntersecting && !playing.value && !timer) play()
    else if (!entry.isIntersecting) stop()
  }, { threshold: 0.4 })
  if (root.value) io.observe(root.value)
})
onBeforeUnmount(() => { stop(); io?.disconnect() })
</script>

<template>
  <div
    v-if="tokens.length"
    ref="root"
    class="token-odds relative overflow-hidden rounded-3xl p-5 sm:p-8"
    data-testid="token-probabilities"
  >
    <div class="relative grid gap-6 lg:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)] lg:gap-10">
      <!-- The conversation -->
      <div class="min-w-0">
        <p class="ml-auto w-fit max-w-[92%] rounded-2xl rounded-br-sm bg-white/10 px-4 py-2.5 text-sm text-white/90 ring-1 ring-white/10">
          {{ piece?.prompt }}
        </p>
        <!-- The answer, one token at a time, each tinted by how sure it was. -->
        <p class="mt-5 min-h-[13.5rem] text-lg leading-[1.9] sm:min-h-[11.5rem] sm:text-2xl sm:leading-[1.8]" aria-live="off">
          <button
            v-for="(tok, i) in tokens.slice(0, shown)"
            :key="i"
            type="button"
            class="token"
            :class="i === focus ? 'is-focus' : ''"
            :style="{ backgroundColor: bg(tok.p), marginLeft: tok.t.startsWith(' ') && i ? '0.26em' : '0' }"
            :aria-label="`${tok.t.trim()} ${pct(tok.p)}`"
            @mouseenter="inspect(i)"
            @focus="inspect(i)"
            @click="inspect(i)"
          >{{ tok.t.trim() }}</button><span v-if="playing && shown < tokens.length" class="caret" />
        </p>
        <div class="mt-4 flex items-center gap-2 text-[11px] text-white/60 select-none">
          <span>{{ t('landing.scenes.thinking.lessLikely') }}</span>
          <span class="h-2 w-28 rounded-full" style="background: linear-gradient(to right, hsla(0,85%,52%,.6), hsla(60,85%,52%,.38), hsla(120,85%,52%,.14))" />
          <span>{{ t('landing.scenes.thinking.moreLikely') }}</span>
        </div>
      </div>

      <!-- What else it weighed for the token in focus. -->
      <div class="min-w-0 rounded-2xl bg-black/25 p-4 ring-1 ring-white/10 sm:p-5">
        <div class="flex items-baseline justify-between gap-3">
          <p class="font-mono text-[11px] uppercase tracking-wider text-white/55">{{ t('landing.scenes.thinking.considered') }}</p>
          <p v-if="current" class="font-mono text-sm tabular-nums text-emerald-300">{{ pct(current.p) }}</p>
        </div>
        <!-- Five rows are always reserved, so the page below never jumps. -->
        <ul class="mt-3 min-h-[9.25rem] space-y-2">
          <li
            v-for="(alt, k) in current?.alts ?? []"
            :key="`${focus}-${k}`"
            class="flex min-w-0 items-center gap-3 text-sm"
          >
            <span
              class="w-24 shrink-0 truncate font-mono sm:w-28"
              :class="alt.t === current?.t ? 'font-bold text-white' : 'text-white/60'"
            >{{ visible(alt.t) }}</span>
            <span class="h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-white/10">
              <span
                class="bar block h-full rounded-full"
                :class="alt.t === current?.t ? 'is-chosen' : ''"
                :style="{ width: `${Math.max(1, alt.p * 100)}%` }"
              />
            </span>
            <span class="w-11 shrink-0 text-right font-mono tabular-nums text-white/60">{{ pct(alt.p) }}</span>
          </li>
        </ul>
        <div class="mt-4 flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-t border-white/10 pt-3 text-xs text-white/55">
          <span class="min-w-0 break-words">
            {{ piece?.model }}<template v-if="piece?.gpu"> · {{ prettyGpuModel(piece.gpu) }}</template>
          </span>
          <button
            type="button"
            class="inline-flex shrink-0 items-center gap-1.5 rounded-full border border-white/20 px-3 py-1 text-white/85 transition-colors hover:bg-white/10"
            @click="play"
          >
            <RotateCcw class="size-3" /> {{ t('landing.scenes.thinking.replay') }}
          </button>
        </div>
      </div>
    </div>
    <p class="relative mt-4 text-xs text-white/50">{{ t('landing.scenes.thinking.hint') }}</p>
  </div>
</template>

<style scoped>
.token-odds {
  color: #eafff7;
  border: 1px solid rgb(94 234 212 / 0.18);
  background:
    radial-gradient(70% 90% at 0% 0%, rgb(14 165 233 / 0.42), transparent 60%),
    radial-gradient(70% 90% at 100% 100%, rgb(16 185 129 / 0.38), transparent 62%),
    radial-gradient(50% 60% at 60% 10%, rgb(45 212 191 / 0.2), transparent 70%),
    linear-gradient(135deg, #061a2e 0%, #052a33 55%, #06281f 100%);
}
.token {
  cursor: pointer;
  border-radius: 0.2em;
  padding: 0 0.08em;
  transition: box-shadow 0.15s;
}
.token:hover,
.token.is-focus {
  box-shadow: 0 0 0 2px rgb(94 234 212 / 0.85);
}
.caret {
  display: inline-block;
  width: 0.5em;
  height: 0.95em;
  margin-left: 0.18em;
  vertical-align: -0.1em;
  background: #5eead4;
  animation: blink 0.9s steps(2) infinite;
}
.bar {
  background: rgb(255 255 255 / 0.3);
  animation: grow 0.45s ease-out;
  transform-origin: left;
}
.bar.is-chosen {
  background: linear-gradient(90deg, #38bdf8, #34d399);
}
@keyframes blink { 50% { opacity: 0; } }
@keyframes grow { from { transform: scaleX(0); } }
@media (prefers-reduced-motion: reduce) {
  .caret, .bar { animation: none; }
}
</style>
