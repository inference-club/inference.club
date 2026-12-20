<script setup lang="ts">
// One Endless run: the clips playing back to back as one video (or the
// assembled film), a film strip of every scene, the controls to steer and
// extend it, and below, the whole trace of the scene you pick: what the model
// saw, what the dice drew, every idea on the table, the prompts, the frames
// and each step with its request.
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { toast } from 'vue-sonner'
import { ArrowLeft, Download, Film, Infinity as InfinityIcon, Loader2, LocateFixed, Pencil, Play } from 'lucide-vue-next'
import { errorText } from '@/composables/useArtifacts'
import { endlessClock, endlessIsActive, useEndlessRun } from '@/composables/useEndless'
import { formatRelative } from '@/utils/inference'
import type { Visibility } from '@/types'

definePageMeta({ layout: 'app', requireAuth: true, gateTitleKey: 'dashboard.items.endless' })
const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const id = computed(() => String(route.params.id))
const r = useEndlessRun(id)
const run = r.run
useHead({ title: () => `${run.value?.title || t('endless.title')} · inference.club` })

const scenes = computed(() => [...(run.value?.scenes ?? [])].sort((a, b) => a.index - b.index))
const player = ref<{ playScene: (i: number) => boolean; playFilm: () => Promise<void> } | null>(null)
const playing = ref<number | null>(null)
const playerEl = ref<HTMLElement | null>(null)

// The full film: the one thing people come back for, so it gets its own
// banner above the player — watch/download when it exists, a "make the film"
// call to action once the run has stopped making scenes, progress while it
// is being joined.
const filmState = computed<'none' | 'ready' | 'making' | 'makeable'>(() => {
  const x = run.value
  if (!x) return 'none'
  if (r.assembling.value || x.assembling || busy.value === 'assemble') return 'making'
  if (x.film_url) return 'ready'
  if (!endlessIsActive(x) && x.status !== 'queued' && x.scenes_done > 0) return 'makeable'
  return 'none'
})
const watchFilm = async () => {
  playerEl.value?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  await player.value?.playFilm()
}

// The trace follows playback (or the newest scene) until you pick one.
const pinned = ref<number | null>(null)
const newest = computed(() => {
  const list = scenes.value
  const working = list.find((s) => s.status === 'running')
  return working?.index ?? list.at(-1)?.index ?? null
})
const selectedIndex = computed(() => pinned.value ?? playing.value ?? newest.value)
const selected = computed(() => scenes.value.find((s) => s.index === selectedIndex.value) ?? null)
const lookedAt = computed(() => {
  const s = selected.value
  if (!s) return null
  return scenes.value.find((x) => x.index === s.index - 1)?.last_frame?.url ?? s.refreshed_from?.url ?? null
})
const select = (i: number) => {
  pinned.value = i
}
const playScene = (i: number) => {
  pinned.value = null
  player.value?.playScene(i)
}

// ---- actions ------------------------------------------------------------------
const busy = ref('')
const act = async (name: string, fn: () => Promise<unknown>, done?: string) => {
  if (busy.value) return
  busy.value = name
  try {
    await fn()
    if (done) toast.success(done)
  } catch (e) {
    toast.error(errorText(e, t('endless.errors.action')))
  } finally {
    busy.value = ''
  }
}
const onPause = () => act('pause', r.pause, t('endless.toast.paused'))
const onResume = () => act('resume', r.resume, t('endless.toast.resumed'))
const onStop = () => act('stop', r.stop, t('endless.toast.stopped'))
const onExtend = (n: number) => act('extend', () => r.extend(n), t('endless.toast.extended', { n }))
const onSteer = (text: string) => act('steer', () => r.steer(text), t('endless.toast.steered'))
const onAssemble = (music: string | null) => act('assemble', () => r.assemble(music), t('endless.toast.assembling'))
const onVisibility = (v: Visibility) => act('visibility', () => r.patch({ visibility: v }), t('endless.toast.saved'))
const onDelete = async () => {
  try {
    await r.remove()
    await router.push('/dashboard/endless')
  } catch (e) {
    toast.error(errorText(e, t('endless.errors.delete')))
  }
}

// ---- rename -------------------------------------------------------------------
const editing = ref(false)
const draft = ref('')
const titleInput = ref<HTMLInputElement | null>(null)
const startRename = async () => {
  draft.value = run.value?.title ?? ''
  editing.value = true
  await nextTick()
  titleInput.value?.focus()
  titleInput.value?.select()
}
const saveRename = async () => {
  if (!editing.value) return
  editing.value = false
  const next = draft.value.trim()
  if (!run.value || !next || next === run.value.title) return
  await act('rename', () => r.patch({ title: next }))
}

const showBrief = ref(false)
onMounted(() => void r.load())
</script>

<template>
  <div class="mx-auto w-full max-w-7xl px-3 py-5 sm:px-6 sm:py-8">
    <NuxtLink to="/dashboard/endless" class="mb-2 inline-flex sm:mb-4 items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
      <ArrowLeft class="size-4" /> {{ t('endless.back') }}
    </NuxtLink>

    <p v-if="r.missing.value" class="rounded-2xl border border-dashed px-4 py-10 text-center text-sm text-muted-foreground">
      {{ t('endless.notFound') }}
    </p>
    <div v-else-if="!run" class="grid gap-5 lg:grid-cols-[minmax(0,1fr)_20rem]">
      <div class="aspect-video animate-pulse rounded-xl bg-muted" />
      <div class="h-64 animate-pulse rounded-2xl bg-muted" />
    </div>

    <template v-else>
      <!-- Title and facts -->
      <header class="mb-3 min-w-0 sm:mb-5">
        <div class="flex min-w-0 items-center gap-2">
          <InfinityIcon class="size-7 shrink-0 text-primary" />
          <input
            v-if="editing"
            ref="titleInput"
            v-model="draft"
            type="text"
            maxlength="200"
            class="min-w-0 flex-1 rounded-md border bg-background px-2 py-1 text-xl font-bold tracking-tight sm:text-2xl dark:bg-input/30"
            :aria-label="t('endless.rename')"
            @keydown.enter.prevent="saveRename"
            @keydown.esc.prevent="editing = false"
            @blur="saveRename"
          >
          <template v-else>
            <h1 class="min-w-0 truncate text-2xl font-bold tracking-tight sm:text-3xl" data-testid="endless-title">
              {{ run.title || t('endless.untitled') }}
            </h1>
            <Button variant="ghost" size="icon" class="size-8 shrink-0" :aria-label="t('endless.rename')" :title="t('endless.rename')" @click="startRename">
              <Pencil class="size-4" />
            </Button>
          </template>
        </div>
        <p class="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted-foreground">
          <EndlessStatusBadge :status="run.status" />
          <span class="tabular-nums">{{ t('endless.card.scenes', { done: run.scenes_done, total: run.target_scenes }) }}</span>
          <span class="font-mono tabular-nums">{{ endlessClock(run.seconds) }}</span>
          <span>{{ formatRelative(run.created) }}</span>
          <span v-if="run.seed != null" class="min-w-0 break-all font-mono text-xs">{{ t('endless.seed', { n: run.seed }) }}</span>
        </p>
        <button
          v-if="run.brief"
          type="button"
          class="mt-2 block max-w-3xl text-left text-sm text-muted-foreground hover:text-foreground"
          :aria-expanded="showBrief"
          @click="showBrief = !showBrief"
        >
          <span class="break-words" :class="showBrief ? '' : 'line-clamp-2'">{{ run.brief }}</span>
        </button>
      </header>

      <!-- The full film -->
      <section
        v-if="filmState !== 'none'"
        class="mb-3 flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2 rounded-xl border p-3 sm:mb-5"
        :class="filmState === 'ready' ? 'border-primary/40 bg-primary/5' : 'bg-card'"
        data-testid="endless-film-banner"
        :data-state="filmState"
      >
        <span
          class="flex size-10 shrink-0 items-center justify-center rounded-full"
          :class="filmState === 'ready' ? 'bg-primary text-primary-foreground' : 'bg-muted text-muted-foreground'"
        >
          <Loader2 v-if="filmState === 'making'" class="size-5 animate-spin" />
          <Film v-else class="size-5" />
        </span>
        <div class="min-w-0 flex-1">
          <p class="text-sm font-semibold">
            {{ filmState === 'ready' ? t('endless.film.title') : filmState === 'making' ? t('endless.film.making') : t('endless.film.makeTitle') }}
          </p>
          <p class="text-xs text-muted-foreground">
            <template v-if="filmState === 'ready'">{{ t('endless.film.ready', { n: run.scenes_done, time: endlessClock(run.seconds) }) }}</template>
            <template v-else-if="filmState === 'making'">{{ t('endless.film.makingBody') }}</template>
            <template v-else>{{ t('endless.film.makeBody', { n: run.scenes_done }) }}</template>
          </p>
          <p v-if="run.assemble_error && filmState !== 'making'" class="mt-1 break-words text-xs text-destructive">{{ run.assemble_error }}</p>
        </div>
        <div v-if="filmState === 'ready'" class="flex w-full gap-2 sm:w-auto">
          <Button class="h-10 flex-1 gap-1.5 sm:flex-none" data-testid="endless-watch-film" @click="watchFilm">
            <Play class="size-4" /> {{ t('endless.film.watch') }}
          </Button>
          <Button variant="outline" class="h-10 gap-1.5" as-child>
            <a :href="run.film_url!" :download="`${run.title || 'endless'}.mp4`" data-testid="endless-download-film">
              <Download class="size-4" /> {{ t('endless.film.download') }}
            </a>
          </Button>
        </div>
        <Button
          v-else-if="filmState === 'makeable'"
          class="h-10 w-full gap-1.5 sm:w-auto"
          data-testid="endless-make-film"
          @click="onAssemble(null)"
        >
          <Film class="size-4" /> {{ t('endless.film.make') }}
        </Button>
      </section>

      <div class="grid min-w-0 gap-4 sm:gap-5 lg:grid-cols-[minmax(0,1fr)_20rem] xl:grid-cols-[minmax(0,1fr)_22rem]">
        <!-- The video and its scenes -->
        <div ref="playerEl" class="min-w-0 space-y-3 sm:space-y-4">
          <EndlessPlayer
            ref="player"
            :scenes="scenes"
            :film-url="run.film_url"
            :live="r.active.value"
            :poster="run.cover_url"
            @scene="playing = $event"
          />
          <div class="min-w-0">
            <div class="mb-2 flex items-center justify-between gap-2">
              <h2 class="text-sm font-semibold">
                {{ t('endless.strip.title') }}
                <span class="font-normal text-muted-foreground">· {{ t('endless.strip.clipsHint') }}</span>
              </h2>
              <Button v-if="pinned !== null" variant="ghost" size="sm" class="h-7 gap-1.5 text-xs" @click="pinned = null">
                <LocateFixed class="size-3.5" /> {{ t('endless.strip.follow') }}
              </Button>
            </div>
            <EndlessSceneStrip
              :scenes="scenes"
              :target="run.target_scenes"
              :playing="playing"
              :selected="selectedIndex"
              :current="run.current"
              :live="r.active.value"
              @select="select"
            />
          </div>
        </div>

        <!-- Controls -->
        <aside class="min-w-0">
          <EndlessControls
            :run="run"
            :assembling="!!r.assembling.value || !!run.assembling || busy === 'assemble'"
            :busy="busy"
            @pause="onPause"
            @resume="onResume"
            @stop="onStop"
            @extend="onExtend"
            @steer="onSteer"
            @assemble="onAssemble"
            @visibility="onVisibility"
            @delete="onDelete"
          />
        </aside>
      </div>

      <!-- The trace of one scene -->
      <div class="mt-4 sm:mt-6">
        <EndlessTrace
          v-if="selected"
          :key="selected.index"
          :scene="selected"
          :looked-at="lookedAt"
          :threshold="run.settings?.refresh?.threshold ?? null"
          :can-play="selected.status === 'done' && !!selected.clip?.url"
          @play="playScene"
          @select="select"
        />
        <p v-else class="rounded-2xl border border-dashed px-4 py-10 text-center text-sm text-muted-foreground">
          {{ t('endless.trace.empty') }}
        </p>
      </div>
    </template>
  </div>
</template>
