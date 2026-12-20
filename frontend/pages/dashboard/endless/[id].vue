<script setup lang="ts">
// One Endless run: the clips playing back to back as one video (or the
// assembled film), a film strip of every scene, the controls to steer and
// extend it, and below, the whole trace of the scene you pick: what the model
// saw, what the dice drew, every idea on the table, the prompts, the frames
// and each step with its request.
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { toast } from 'vue-sonner'
import { ArrowLeft, Infinity as InfinityIcon, LocateFixed, Pencil } from 'lucide-vue-next'
import { errorText } from '@/composables/useArtifacts'
import { endlessClock, useEndlessRun } from '@/composables/useEndless'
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
const player = ref<{ playScene: (i: number) => boolean } | null>(null)
const playing = ref<number | null>(null)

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
    <NuxtLink to="/dashboard/endless" class="mb-4 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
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
      <header class="mb-5 min-w-0">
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

      <div class="grid min-w-0 gap-5 lg:grid-cols-[minmax(0,1fr)_20rem] xl:grid-cols-[minmax(0,1fr)_22rem]">
        <!-- The video and its scenes -->
        <div class="min-w-0 space-y-4">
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
              <h2 class="text-sm font-semibold">{{ t('endless.strip.title') }}</h2>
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
      <div class="mt-6">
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
