<script setup lang="ts">
// The monitor beside each machine: shows, plays or spins the last things that
// machine made. Loads a small preview first; the full file only on play.
import { Box, ChevronLeft, ChevronRight, Expand, ExternalLink, Pause, Play } from 'lucide-vue-next'
import { describeService, type Creation, type FleetService } from '@/composables/useFleet'
import { nowPlaying } from '@/lib/fleet/now-playing'

type Item = Creation & { service: FleetService }
const props = defineProps<{ items: Item[]; online: boolean; bare?: boolean }>()
const { t, locale } = useI18n()
const localePath = useLocalePath()
const lightbox = useImageLightbox()

const at = ref(0)
const item = computed<Item | undefined>(() => props.items[at.value])
const started = ref(false)
const playing = ref(false)
const player = ref<HTMLMediaElement | null>(null)
const failed = ref(false)

const kind = computed(() => {
  const c = item.value
  if (!c) return 'none'
  if (c.video_url) return 'video'
  if (c.model_url) return 'model'
  if (c.image_url) return 'image'
  return c.audio_url ? 'audio' : 'text'
})
const still = computed(() => {
  const c = item.value
  if (!c) return ''
  return thumb(kind.value === 'video' ? c.video_url : c.image_url || c.cover_url, 640)
})
const brand = computed(() => (item.value ? describeService(item.value.service) : null))
const caption = computed(() => item.value?.title || item.value?.text || t('fleet.screen.untitled'))
const ago = (iso: string) => {
  const s = (new Date(iso).getTime() - Date.now()) / 1000
  const [n, unit] = (-s < 60 ? [1, 'second'] : -s < 3600 ? [60, 'minute'] : -s < 86400 ? [3600, 'hour'] : [86400, 'day']) as [number, Intl.RelativeTimeFormatUnit]
  if (s < -30 * 86400) return new Date(iso).toLocaleDateString(locale.value, { month: 'short', day: 'numeric', year: 'numeric' })
  return new Intl.RelativeTimeFormat(locale.value, { numeric: 'auto', style: 'short' }).format(Math.round(s / n), unit)
}
const audioCors = computed(() =>
  ['PRIVATE', 'SECRET'].includes(item.value?.visibility ?? '') ? 'use-credentials' : 'anonymous')

const stop = () => {
  player.value?.pause()
  started.value = false
  playing.value = false
  failed.value = false
}
// The list refreshes under us; keep showing the same thing if it's still there.
const currentId = ref<string | null>(null)
watch(() => props.items.map(i => i.id).join(), () => {
  const i = props.items.findIndex(x => x.id === currentId.value)
  if (i >= 0) at.value = i
  else { stop(); at.value = 0; currentId.value = props.items[0]?.id ?? null }
}, { immediate: true })

const go = (step: number) => {
  stop()
  at.value = (at.value + step + props.items.length) % props.items.length
  currentId.value = item.value?.id ?? null
}
const uid = useId()
const play = async () => {
  nowPlaying.value = uid // everything else on the map goes quiet
  started.value = true
  await nextTick()
  if (kind.value !== 'model') player.value?.play().catch(() => { playing.value = false })
}
const toggle = () => {
  if (!started.value || player.value?.paused) void play()
  else player.value?.pause()
}
watch(nowPlaying, (who) => { if (who !== uid) player.value?.pause() })

const show = (id: string) => {
  const i = props.items.findIndex(x => x.id === id)
  if (i < 0) return
  stop()
  at.value = i
  currentId.value = id
  if (kind.value !== 'image' && kind.value !== 'text') void play()
}
defineExpose({ show })

// A cheap, steady waveform per clip: nothing is decoded until you press play.
const bars = computed(() => {
  let h = 7
  for (const ch of item.value?.id ?? '') h = (h * 31 + ch.charCodeAt(0)) >>> 0
  return Array.from({ length: 28 }, () => {
    h = (h * 1103515245 + 12345) >>> 0
    return 18 + ((h >> 16) % 72)
  })
})
const openFull = () => lightbox.open(item.value?.image_url, { title: brand.value?.title, prompt: item.value?.text })
</script>

<template>
  <div class="min-w-0" :class="bare ? 'bare' : ''">
    <div class="relative rounded-xl border-[5px] border-[#1b1e26] bg-[#0b0d12] shadow-md dark:border-[#363c4a]">
      <div class="relative aspect-video overflow-hidden rounded-[7px]">
        <template v-if="item">
          <button v-if="kind === 'image'" type="button" class="group/s block size-full" :aria-label="t('fleet.screen.enlarge')" @click="openFull">
            <img :src="still" alt="" loading="lazy" class="size-full object-cover">
            <Expand class="absolute right-2 top-2 size-4 text-white opacity-0 drop-shadow transition-opacity group-hover/s:opacity-100" />
          </button>

          <template v-else-if="kind === 'video'">
            <video
              v-if="started" ref="player" :src="item.video_url!" :poster="still" controls playsinline loop
              class="size-full bg-black object-contain" @play="playing = true" @pause="playing = false"
            />
            <template v-else>
              <img v-if="!failed" :src="still" alt="" loading="lazy" class="size-full object-cover" @error="failed = true">
              <button type="button" class="absolute inset-0 grid place-items-center bg-black/20 transition-colors hover:bg-black/5" :aria-label="t('fleet.screen.play')" @click="play">
                <span class="grid size-12 place-items-center rounded-full bg-white text-black shadow-lg"><Play class="size-5 translate-x-px fill-current" /></span>
              </button>
            </template>
          </template>

          <button v-else-if="kind === 'audio'" type="button" class="relative block size-full" :aria-label="playing ? t('fleet.screen.pause') : t('fleet.screen.play')" @click="toggle">
            <img v-if="still && !failed" :src="still" alt="" loading="lazy" class="size-full object-cover opacity-70" @error="failed = true">
            <span v-else class="absolute inset-0" :style="{ background: `linear-gradient(135deg, ${brand?.color}, #12141b 85%)` }" />
            <span class="absolute inset-x-4 bottom-3 flex h-9 items-end gap-[3px]" aria-hidden="true">
              <span v-for="(b, i) in bars" :key="i" class="flex-1 origin-bottom rounded-sm bg-white/85" :class="playing ? 'wave' : ''" :style="{ height: `${b}%`, animationDelay: `${(i % 7) * -0.13}s` }" />
            </span>
            <span class="absolute left-1/2 top-[38%] grid size-12 -translate-x-1/2 -translate-y-1/2 place-items-center rounded-full bg-white text-black shadow-lg">
              <Pause v-if="playing" class="size-5 fill-current" /><Play v-else class="size-5 translate-x-px fill-current" />
            </span>
            <audio v-if="started" ref="player" :src="item.audio_url!" :crossorigin="audioCors" @play="playing = true" @pause="playing = false" @ended="playing = false" />
          </button>

          <template v-else-if="kind === 'model'">
            <ModelViewer v-if="started" :src="item.model_url!" :poster-src="still || null" :downloadable="false" :badge="false" class="size-full" />
            <template v-else>
              <img v-if="still && !failed" :src="still" alt="" loading="lazy" class="size-full bg-white object-contain" @error="failed = true">
              <button type="button" class="absolute inset-0 grid place-items-center" :aria-label="t('fleet.screen.spin')" @click="play">
                <span class="grid size-12 place-items-center rounded-full bg-white text-black shadow-lg"><Box class="size-5" /></span>
              </button>
            </template>
          </template>

          <div v-else class="flex size-full items-center p-3">
            <p class="line-clamp-4 rounded-2xl rounded-bl-sm bg-white/10 px-3 py-2 text-left text-xs leading-relaxed text-white/90">{{ item.text || t('fleet.screen.untitled') }}</p>
          </div>
        </template>
        <div v-else class="grid size-full place-items-center px-4 text-center text-xs text-white/60">
          {{ online ? t('fleet.screen.empty') : t('fleet.screen.off') }}
        </div>
      </div>
    </div>
    <div class="mx-auto h-2 w-10 bg-[#1b1e26] dark:bg-[#363c4a]" />
    <div class="mx-auto h-1.5 w-20 rounded-full bg-[#1b1e26] dark:bg-[#363c4a]" />

    <div v-if="item && !bare" class="mt-1.5 flex items-center gap-1">
      <button v-if="items.length > 1" type="button" class="tv" :aria-label="t('fleet.screen.previous')" @click="go(-1)"><ChevronLeft class="size-4" /></button>
      <NuxtLink :to="localePath(`/dashboard/inference/requests/${item.request_id}`)" class="group/c min-w-0 flex-1 text-center" :title="caption">
        <span class="block truncate text-xs font-medium group-hover/c:underline">{{ caption }}</span>
        <span class="flex items-center justify-center gap-1 text-2xs text-muted-foreground"><span class="truncate">{{ brand?.title }} · {{ ago(item.created_on) }}</span><ExternalLink class="size-3 shrink-0" /></span>
      </NuxtLink>
      <button v-if="items.length > 1" type="button" class="tv" :aria-label="t('fleet.screen.next')" @click="go(1)"><ChevronRight class="size-4" /></button>
    </div>
  </div>
</template>

<style scoped>
/* On the map the play button has to read from far away. */
.bare .size-12 { scale: 1.35; }
.tv { display: grid; place-items: center; width: 36px; height: 36px; flex: none; border-radius: 9999px; color: var(--muted-foreground); }
.tv:hover { background: var(--muted); color: var(--foreground); }
.wave { animation: wave 0.9s ease-in-out infinite alternate; }
@keyframes wave { from { transform: scaleY(0.35); } to { transform: scaleY(1); } }
@media (prefers-reduced-motion: reduce) { .wave { animation: none; } }
</style>
