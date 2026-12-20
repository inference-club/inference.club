<script setup lang="ts">
// Everything you can do to a run while it plays: steer it with a note, pause,
// resume or stop it, add scenes, cut the clips into one film (optionally over a
// song), choose who can see it, or delete it.
import { computed, ref } from 'vue'
import {
  ChevronRight, CircleStop, Download, Film, Loader2, MessageSquareText, Music, Pause, Play, Plus, Send, Trash2, X,
} from 'lucide-vue-next'
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger,
} from '@/components/ui/alert-dialog'
import type { Visibility } from '@/types'
import type { EndlessRunDetail } from '@/types/endless'
import { endlessIsActive } from '@/composables/useEndless'
import { formatRelative } from '@/utils/inference'

const props = withDefaults(defineProps<{ run: EndlessRunDetail; assembling?: boolean; busy?: string }>(), {
  assembling: false,
  busy: '',
})
const emit = defineEmits<{
  (e: 'pause' | 'resume' | 'stop' | 'delete'): void
  (e: 'extend', scenes: number): void
  (e: 'steer', text: string): void
  (e: 'assemble', music: string | null): void
  (e: 'visibility', v: Visibility): void
}>()
const { t } = useI18n()

const live = computed(() => endlessIsActive(props.run))
const note = ref('')
const more = ref(6)
const song = ref<{ ref: string; label: string } | null>(null)
const songPicker = ref(false)
const showLog = ref(false)

const sendNote = () => {
  const text = note.value.trim()
  if (!text) return
  emit('steer', text)
  note.value = ''
}
const addScenes = () => {
  const n = Math.max(1, Math.min(500, Math.round(Number(more.value) || 0)))
  emit('extend', n)
}
const VIS: Visibility[] = ['PUBLIC', 'UNLISTED', 'PRIVATE', 'SECRET']
const events = computed(() => [...(props.run.events ?? [])].reverse())
const eventText = (e: { message?: string; text?: string }) => e.message || e.text || ''
const field = 'h-9 min-w-0 rounded-md border bg-background px-2 text-sm dark:bg-input/30'
</script>

<template>
  <div class="min-w-0 space-y-4" data-testid="endless-controls">
    <!-- Run state -->
    <section class="rounded-2xl border bg-card p-4">
      <div class="flex flex-wrap items-center gap-2">
        <EndlessStatusBadge :status="run.status" />
        <span class="text-sm tabular-nums text-muted-foreground">
          {{ t('endless.card.scenes', { done: run.scenes_done, total: run.target_scenes }) }}
        </span>
      </div>
      <div class="mt-3 h-1.5 overflow-hidden rounded-full bg-muted">
        <div
          class="h-full rounded-full bg-primary transition-[width] duration-700"
          :style="{ width: `${run.target_scenes ? Math.min(100, (run.scenes_done / run.target_scenes) * 100) : 0}%` }"
        />
      </div>
      <p v-if="live && run.current?.scene != null" class="mt-2 flex min-w-0 items-center gap-1.5 text-sm" aria-live="polite">
        <Loader2 class="size-3.5 shrink-0 animate-spin text-primary" />
        <span class="min-w-0 truncate">
          {{ t('endless.sceneN', { n: run.current.scene + 1 }) }}<template v-if="run.current.step"> · {{ t(`endless.step.${run.current.step}`) }}</template>
        </span>
      </p>
      <p v-else-if="run.status === 'paused'" class="mt-2 text-sm text-muted-foreground">{{ t('endless.controls.pausedHint') }}</p>
      <p v-if="run.error" class="mt-2 break-words text-sm text-destructive">{{ run.error }}</p>

      <div class="mt-3 flex flex-wrap gap-2">
        <Button
          v-if="run.status === 'running' || run.status === 'queued'"
          variant="outline"
          size="sm"
          class="gap-1.5"
          :disabled="!!busy"
          data-testid="endless-pause"
          @click="emit('pause')"
        >
          <Pause class="size-3.5" /> {{ t('endless.controls.pause') }}
        </Button>
        <Button v-if="run.status === 'paused'" size="sm" class="gap-1.5" :disabled="!!busy" data-testid="endless-resume" @click="emit('resume')">
          <Play class="size-3.5" /> {{ t('endless.controls.resume') }}
        </Button>
        <Button
          v-if="['running', 'queued', 'paused'].includes(run.status)"
          variant="outline"
          size="sm"
          class="gap-1.5"
          :disabled="!!busy"
          data-testid="endless-stop"
          @click="emit('stop')"
        >
          <CircleStop class="size-3.5" /> {{ t('endless.controls.stop') }}
        </Button>
      </div>

      <!-- Add scenes -->
      <form class="mt-4 flex flex-wrap items-end gap-2 border-t pt-3" @submit.prevent="addScenes">
        <label class="min-w-0 space-y-1">
          <span class="block text-xs font-medium text-muted-foreground">{{ t('endless.controls.addScenes') }}</span>
          <input v-model.number="more" type="number" min="1" max="500" :class="field" class="w-20 tabular-nums" data-testid="endless-extend-count">
        </label>
        <Button type="submit" variant="secondary" size="sm" class="h-9 gap-1.5" :disabled="busy === 'extend'" data-testid="endless-extend">
          <Loader2 v-if="busy === 'extend'" class="size-3.5 animate-spin" />
          <Plus v-else class="size-3.5" />
          {{ t('endless.controls.add', { n: Math.max(1, Math.round(Number(more) || 1)) }) }}
        </Button>
      </form>
    </section>

    <!-- Steer -->
    <section class="rounded-2xl border bg-card p-4">
      <h2 class="mb-1 flex items-center gap-1.5 text-sm font-semibold"><MessageSquareText class="size-4 text-muted-foreground" /> {{ t('endless.controls.steer') }}</h2>
      <p class="mb-2 text-xs text-muted-foreground">{{ t('endless.controls.steerHint') }}</p>
      <form class="space-y-2" @submit.prevent="sendNote">
        <textarea
          v-model="note"
          rows="2"
          class="block w-full resize-y rounded-md border bg-background px-2.5 py-2 text-sm outline-none placeholder:text-muted-foreground/70 focus-visible:ring-2 focus-visible:ring-ring/50 dark:bg-input/30"
          :placeholder="t('endless.controls.steerPlaceholder')"
          data-testid="endless-steer"
          @keydown.meta.enter.prevent="sendNote"
          @keydown.ctrl.enter.prevent="sendNote"
        />
        <div class="flex justify-end">
          <Button type="submit" size="sm" class="gap-1.5" :disabled="!note.trim() || busy === 'steer'">
            <Loader2 v-if="busy === 'steer'" class="size-3.5 animate-spin" />
            <Send v-else class="size-3.5" />
            {{ t('endless.controls.send') }}
          </Button>
        </div>
      </form>
      <ol v-if="run.notes?.length" class="mt-3 space-y-1.5 border-t pt-3">
        <li v-for="(n, i) in run.notes" :key="i" class="min-w-0 text-sm">
          <p class="break-words">{{ n.text }}</p>
          <p class="text-xs text-muted-foreground">
            {{ t('endless.controls.fromScene', { n: (n.from_scene ?? 0) + 1 }) }}<template v-if="n.at"> · {{ formatRelative(n.at) }}</template>
          </p>
        </li>
      </ol>
    </section>

    <!-- The film -->
    <section class="rounded-2xl border bg-card p-4">
      <h2 class="mb-1 flex items-center gap-1.5 text-sm font-semibold"><Film class="size-4 text-muted-foreground" /> {{ t('endless.controls.film') }}</h2>
      <p class="mb-3 text-xs text-muted-foreground">{{ run.film_url ? t('endless.controls.filmReady') : t('endless.controls.filmHint') }}</p>
      <div class="flex min-w-0 flex-wrap items-center gap-2">
        <div v-if="song" class="flex min-w-0 max-w-full items-center gap-1.5 rounded-full border bg-muted/30 py-0.5 pl-2.5 pr-1 text-xs">
          <Music class="size-3 shrink-0 text-muted-foreground" />
          <span class="min-w-0 truncate">{{ song.label }}</span>
          <button type="button" class="shrink-0 rounded-full p-0.5 hover:bg-accent" :aria-label="t('endless.controls.noSong')" @click="song = null">
            <X class="size-3" />
          </button>
        </div>
        <Button v-else type="button" variant="ghost" size="sm" class="gap-1.5" @click="songPicker = true">
          <Music class="size-3.5" /> {{ t('endless.controls.pickSong') }}
        </Button>
        <Button
          size="sm"
          class="ml-auto gap-1.5"
          :disabled="assembling || !run.scenes_done"
          data-testid="endless-assemble"
          @click="emit('assemble', song?.ref ?? null)"
        >
          <Loader2 v-if="assembling" class="size-3.5 animate-spin" />
          <Film v-else class="size-3.5" />
          {{ assembling ? t('endless.controls.assembling') : run.film_url ? t('endless.controls.reassemble') : t('endless.controls.assemble') }}
        </Button>
      </div>
      <p v-if="run.assemble_error && !assembling" class="mt-2 break-words text-sm text-destructive">{{ run.assemble_error }}</p>
      <a
        v-if="run.film_url"
        :href="run.film_url"
        :download="`${run.title || 'endless'}.mp4`"
        class="mt-3 inline-flex items-center gap-1.5 text-sm text-primary underline-offset-2 hover:underline"
      >
        <Download class="size-3.5" /> {{ t('endless.controls.download') }}
      </a>
    </section>

    <!-- Sharing and deleting -->
    <section class="flex flex-wrap items-end gap-3 rounded-2xl border bg-card p-4">
      <label class="min-w-0 flex-1 space-y-1">
        <span class="block text-xs font-medium text-muted-foreground">{{ t('endless.controls.visibility') }}</span>
        <select
          :value="run.visibility ?? 'SECRET'"
          :class="field"
          class="w-full"
          data-testid="endless-visibility"
          @change="emit('visibility', ($event.target as HTMLSelectElement).value as Visibility)"
        >
          <option v-for="v in VIS" :key="v" :value="v">{{ t(`endless.visibility.${v}`) }}</option>
        </select>
      </label>
      <AlertDialog>
        <AlertDialogTrigger as-child>
          <Button variant="ghost" size="sm" class="h-9 gap-1.5 text-muted-foreground hover:text-destructive" data-testid="endless-delete">
            <Trash2 class="size-3.5" /> {{ t('endless.controls.delete') }}
          </Button>
        </AlertDialogTrigger>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{{ t('endless.controls.deleteTitle') }}</AlertDialogTitle>
            <AlertDialogDescription>{{ t('endless.controls.deleteBody') }}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{{ t('endless.controls.cancel') }}</AlertDialogCancel>
            <AlertDialogAction class="bg-destructive text-white hover:bg-destructive/90" @click="emit('delete')">
              {{ t('endless.controls.deleteConfirm') }}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>

    <!-- What has happened -->
    <section v-if="events.length" class="rounded-2xl border bg-card p-4">
      <button type="button" class="flex w-full items-center gap-1.5 text-left text-sm font-semibold" :aria-expanded="showLog" @click="showLog = !showLog">
        <ChevronRight class="size-4 text-muted-foreground transition-transform" :class="showLog ? 'rotate-90' : ''" />
        {{ t('endless.controls.log', { n: events.length }) }}
      </button>
      <p v-if="!showLog && eventText(events[0])" class="mt-1 truncate pl-5.5 text-xs text-muted-foreground">{{ eventText(events[0]) }}</p>
      <ol v-if="showLog" class="mt-2 max-h-80 space-y-1 overflow-y-auto text-xs text-muted-foreground">
        <li v-for="(e, i) in events" :key="i" class="flex min-w-0 gap-2">
          <time v-if="e.at" class="shrink-0 font-mono tabular-nums">
            {{ new Date(e.at).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' }) }}
          </time>
          <span class="min-w-0 break-words">{{ eventText(e) }}</span>
        </li>
      </ol>
    </section>

    <MediaAssetPicker
      :open="songPicker"
      kind="audio"
      @update:open="songPicker = $event"
      @select="song = { ref: $event.ref, label: $event.label }"
    />
  </div>
</template>
