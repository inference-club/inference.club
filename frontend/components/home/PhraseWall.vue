<script setup lang="ts">
// The top of the homepage: a wall of short phrases about what the club is,
// in rows that drift past each other, with the headline held still in the
// middle. Every phrase has its own colour and type style and can be read at
// rest; pointing at one (or tapping it) stops its row and sets it off in its
// own way: bolder, italic, underlined or boxed. Moving the pointer slides the
// rows against each other, so what you point at drifts toward the middle.
//
// A phrase marks its emphasised words with asterisks: "Your GPUs. *One API.*"
import { computed, ref } from 'vue'

const props = defineProps<{
  /** Phrases for the rows, in order; they are dealt out row by row. */
  phrases: string[]
  /** How many rows sit above the headline; the rest go below. */
  above?: number
  rows?: number
}>()

const ROWS = computed(() => props.rows ?? 5)
const ABOVE = computed(() => props.above ?? 2)

// Eight looks, cycled. Each is a resting style and what changes when chosen.
const LOOKS = [
  { rest: 'font-sans font-medium tracking-tight', hue: 'violet', on: 'bold' },
  { rest: 'font-serif italic', hue: 'amber', on: 'underline' },
  { rest: 'font-mono uppercase tracking-widest text-[0.72em]', hue: 'teal', on: 'box' },
  { rest: 'font-sans font-light tracking-tight', hue: 'pink', on: 'bold-italic' },
  { rest: 'font-sans font-semibold uppercase tracking-wide text-[0.8em]', hue: 'sky', on: 'underline' },
  { rest: 'font-serif', hue: 'lime', on: 'bold' },
  { rest: 'font-mono text-[0.82em]', hue: 'coral', on: 'box' },
  { rest: 'font-sans font-normal italic tracking-tight', hue: 'indigo', on: 'bold-underline' },
] as const

interface Part { text: string; strong: boolean }
const parse = (s: string): Part[] =>
  s.split('*').map((text, i) => ({ text, strong: i % 2 === 1 })).filter((p) => p.text)

const rowsOf = computed(() => {
  const out: Array<Array<{ parts: Part[]; plain: string; look: (typeof LOOKS)[number]; key: number }>> =
    Array.from({ length: ROWS.value }, () => [])
  props.phrases.forEach((p, i) => {
    // Offset the look by row so neighbours above and below differ too.
    const row = i % ROWS.value
    out[row].push({ parts: parse(p), plain: p.replaceAll('*', ''), look: LOOKS[(i + row * 3) % LOOKS.length], key: i })
  })
  return out
})

// Pointer position across the wall, -1 (left edge) to 1 (right edge).
const wall = ref<HTMLElement | null>(null)
const px = ref(0)
const onMove = (e: PointerEvent) => {
  if (e.pointerType === 'touch' || !wall.value) return
  const r = wall.value.getBoundingClientRect()
  px.value = Math.max(-1, Math.min(1, ((e.clientX - r.left) / r.width) * 2 - 1))
}
const onLeave = () => { px.value = 0 }

// On touch screens a tap picks a phrase; tapping it again lets it go.
const picked = ref<number | null>(null)
const pick = (key: number) => { picked.value = picked.value === key ? null : key }
</script>

<template>
  <div
    ref="wall"
    class="phrase-wall relative select-none"
    :style="{ '--px': px }"
    data-testid="phrase-wall"
    @pointermove="onMove"
    @pointerleave="onLeave"
  >
    <template v-for="(row, r) in rowsOf" :key="r">
      <!-- The headline sits between the rows above and the rows below. -->
      <div v-if="r === ABOVE" class="relative z-10 px-4 py-5 text-center sm:py-7">
        <slot />
      </div>
      <div
        class="phrase-row"
        :class="r % 2 ? 'is-reverse' : ''"
        :style="{ '--shift': `${(r % 2 ? 1 : -1) * (26 + r * 9)}px`, '--speed': `${64 + ((r * 17) % 40)}s` }"
      >
        <!-- Each row holds its phrases twice, so the drift loops without a seam. -->
        <ul class="phrase-track">
          <template v-for="pass in 2" :key="pass">
            <li
              v-for="p in row"
              :key="`${pass}-${p.key}`"
              class="phrase"
              :class="[p.look.rest, `hue-${p.look.hue}`, `on-${p.look.on}`, picked === p.key ? 'is-picked' : '']"
              :aria-hidden="pass === 2 ? 'true' : undefined"
              @click="pick(p.key)"
            >
              <!-- The widest form of the phrase holds its space, so nothing
                   shifts when the weight changes. -->
              <span class="phrase-ghost" aria-hidden="true">{{ p.plain }}</span>
              <span class="phrase-text"><template v-for="(part, k) in p.parts" :key="k"><em v-if="part.strong" class="phrase-strong">{{ part.text }}</em><template v-else>{{ part.text }}</template></template></span>
            </li>
          </template>
        </ul>
      </div>
    </template>
  </div>
</template>

<style scoped>
.phrase-wall {
  --violet: #8b5cf6; --amber: #f59e0b; --teal: #14b8a6; --pink: #ec4899;
  --sky: #0ea5e9; --lime: #65a30d; --coral: #f43f5e; --indigo: #6366f1;
  overflow: hidden;
  /* Rows fade out at both edges. */
  mask-image: linear-gradient(to right, transparent, #000 7%, #000 93%, transparent);
}
:global(.dark) .phrase-wall {
  --violet: #a78bfa; --amber: #fbbf24; --teal: #2dd4bf; --pink: #f472b6;
  --sky: #38bdf8; --lime: #a3e635; --coral: #fb7185; --indigo: #818cf8;
}
.phrase-row {
  /* The pointer slides alternate rows in opposite directions. */
  transform: translateX(calc(var(--px, 0) * var(--shift)));
  transition: transform 0.9s cubic-bezier(0.2, 0.7, 0.2, 1);
}
.phrase-track {
  display: flex;
  width: max-content;
  align-items: baseline;
  gap: 2.25rem;
  padding: 0.3rem 1.125rem;
  font-size: clamp(1.05rem, 2.1vw, 1.7rem);
  line-height: 1.5;
  white-space: nowrap;
  animation: phrase-drift var(--speed, 70s) linear infinite;
}
.is-reverse .phrase-track { animation-direction: reverse; }
/* Pointing at a row holds it still so it can be read. */
.phrase-row:hover .phrase-track { animation-play-state: paused; }
@keyframes phrase-drift {
  from { transform: translateX(0); }
  to { transform: translateX(-50%); }
}

.phrase {
  position: relative;
  display: inline-grid;
  cursor: default;
  color: var(--c);
  opacity: 0.78;
  transition: opacity 0.25s, transform 0.35s cubic-bezier(0.2, 0.7, 0.2, 1);
}
.phrase-ghost,
.phrase-text { grid-area: 1 / 1; }
.phrase-ghost { visibility: hidden; font-weight: 800; font-style: italic; letter-spacing: 0.01em; }
.phrase-text { text-align: center; transition: font-weight 0.2s; }
.phrase-strong {
  font-style: inherit;
  font-weight: 700;
  background: linear-gradient(90deg, var(--c), var(--c2));
  -webkit-background-clip: text;
  background-clip: text;
  color: transparent;
}
.hue-violet { --c: var(--violet); --c2: var(--pink); }
.hue-amber { --c: var(--amber); --c2: var(--coral); }
.hue-teal { --c: var(--teal); --c2: var(--sky); }
.hue-pink { --c: var(--pink); --c2: var(--amber); }
.hue-sky { --c: var(--sky); --c2: var(--violet); }
.hue-lime { --c: var(--lime); --c2: var(--teal); }
.hue-coral { --c: var(--coral); --c2: var(--amber); }
.hue-indigo { --c: var(--indigo); --c2: var(--teal); }

/* A row that is being read dims everything in it but the chosen phrase. */
.phrase-row:hover .phrase { opacity: 0.5; }
.phrase-row .phrase:hover,
.phrase.is-picked { opacity: 1; transform: scale(1.07); }

.on-bold:hover .phrase-text, .on-bold.is-picked .phrase-text { font-weight: 800; }
.on-bold-italic:hover .phrase-text, .on-bold-italic.is-picked .phrase-text { font-weight: 800; font-style: italic; }
.on-underline:hover .phrase-text, .on-underline.is-picked .phrase-text,
.on-bold-underline:hover .phrase-text, .on-bold-underline.is-picked .phrase-text {
  text-decoration: underline;
  text-decoration-color: var(--c2);
  text-decoration-thickness: 0.09em;
  text-underline-offset: 0.2em;
}
.on-bold-underline:hover .phrase-text, .on-bold-underline.is-picked .phrase-text { font-weight: 800; }
.on-box:hover .phrase-text, .on-box.is-picked .phrase-text {
  font-weight: 700;
  border-radius: 0.4em;
  box-shadow: 0 0 0 0.3em color-mix(in oklab, var(--c) 16%, transparent), 0 0 0 calc(0.3em + 1.5px) color-mix(in oklab, var(--c) 55%, transparent);
  background: color-mix(in oklab, var(--c) 16%, transparent);
}

/* Without motion: the same phrases as a still, wrapped cloud. */
@media (prefers-reduced-motion: reduce) {
  .phrase-wall { mask-image: none; }
  .phrase-row { transform: none; }
  .phrase-track { animation: none; width: auto; flex-wrap: wrap; justify-content: center; row-gap: 0.1rem; }
  .phrase[aria-hidden='true'] { display: none; }
}
</style>
