<script setup lang="ts">
// Signed in, this is the machine map (components/fleet). Signed out, a short
// welcome that points at the public pages.
import {
  AudioLines, Boxes, Clapperboard, Cpu, FolderOpen, Github, Images, Infinity as InfinityIcon,
  Loader2, MessageSquare, Music, Trophy, Video,
} from 'lucide-vue-next'
import { useAuth } from '@/composables/useAuth'
import { useFleet } from '@/composables/useFleet'

definePageMeta({ layout: 'app' })

const { t } = useI18n()
const localePath = useLocalePath()
const { isAuthenticated } = useAuth()
const config = useRuntimeConfig()
const { machines, live, loaded, error, load, start } = useFleet()

const make = [
  { to: '/dashboard/playground', key: 'fleet.type.llm', icon: MessageSquare },
  { to: '/dashboard/playground/images', key: 'fleet.type.image', icon: Images },
  { to: '/dashboard/playground/videos', key: 'fleet.type.video', icon: Video },
  { to: '/dashboard/playground/music', key: 'fleet.type.music', icon: Music },
  { to: '/dashboard/narrate', key: 'dashboard.items.narrate', icon: AudioLines },
  { to: '/dashboard/endless', key: 'dashboard.items.endless', icon: InfinityIcon },
  { to: '/dashboard/media', key: 'dashboard.items.library', icon: FolderOpen },
]

// The server can't see the session, so it renders neither view; picking one
// there would flash the wrong page (and leave its classes behind).
const mounted = ref(false)
onMounted(() => {
  mounted.value = true
  if (isAuthenticated.value) start()
})

const signIn = () => {
  window.location.href = `${config.public.apiBase}/oauth/login/github/`
}

// Public surfaces a logged-out visitor can explore right now.
const exploreLinks = [
  { to: '/dashboard/inference/gallery', icon: Images, title: 'Gallery', desc: 'Every image generated on the network' },
  { to: '/dashboard/music', icon: Music, title: 'Music', desc: 'Songs the club is generating' },
  { to: '/dashboard/watch', icon: Clapperboard, title: 'Videos', desc: 'Watch what the club is making' },
  { to: '/dashboard/models', icon: Cpu, title: 'Models', desc: 'The live model catalog' },
  { to: '/dashboard/leaderboard', icon: Trophy, title: 'Leaderboard', desc: 'Top token consumers' },
  { to: '/dashboard/cluster', icon: Boxes, title: 'Cluster', desc: 'The living compute network' },
]
</script>

<template>
  <div class="mx-auto w-full space-y-4 px-3 py-4 sm:px-6" :class="mounted && isAuthenticated ? 'max-w-[1800px]' : 'max-w-6xl'">
    <div v-if="!mounted" class="grid h-72 place-items-center text-muted-foreground"><Loader2 class="size-6 animate-spin" /></div>
    <template v-else-if="!isAuthenticated">
      <section class="rounded-xl border bg-gradient-to-b from-muted/40 to-transparent p-6 sm:p-8">
        <h1 class="text-2xl font-bold sm:text-3xl">Welcome to inference.club</h1>
        <p class="mt-2 max-w-2xl text-sm text-muted-foreground sm:text-base">
          A community network of GPUs running open models — image, video, music,
          speech, 3D and chat. Browse what the club is making below, then sign in
          to generate your own and serve from your own hardware.
        </p>
        <div class="mt-4 flex flex-wrap items-center gap-2">
          <Button class="gap-2" @click="signIn">
            <Github class="size-4" /> {{ $t('gate.continueGithub') }}
          </Button>
          <NuxtLink to="/login" class="text-sm text-muted-foreground underline hover:text-foreground">
            {{ $t('loggedOutBanner.otherOptions') }}
          </NuxtLink>
        </div>
      </section>

      <section class="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <NuxtLink v-for="link in exploreLinks" :key="link.to" :to="link.to" class="group">
          <Card class="h-full p-5 transition-colors group-hover:border-primary/40 group-hover:bg-accent/30">
            <component :is="link.icon" class="size-6 text-muted-foreground" />
            <h3 class="mt-3 font-semibold">{{ link.title }}</h3>
            <p class="mt-0.5 text-sm text-muted-foreground">{{ link.desc }}</p>
          </Card>
        </NuxtLink>
      </section>
    </template>

    <template v-else>
      <nav class="flex flex-wrap gap-1.5 sm:gap-2" :aria-label="t('fleet.make')" data-testid="quick-start">
        <NuxtLink
          v-for="q in make" :key="q.to" :to="localePath(q.to)"
          class="inline-flex min-h-10 items-center gap-1.5 rounded-full border bg-card px-2.5 text-xs sm:px-3 sm:text-sm font-medium transition-colors hover:border-foreground/30 hover:bg-accent"
        >
          <component :is="q.icon" class="size-4 text-muted-foreground" />{{ t(q.key) }}
        </NuxtLink>
      </nav>

      <FleetHome v-if="machines.length" :machines="machines" :live="live" @changed="load" />
      <div v-else-if="!loaded" class="grid h-72 place-items-center text-muted-foreground"><Loader2 class="size-6 animate-spin" /></div>
      <div v-else-if="error" class="rounded-xl border border-destructive/40 bg-destructive/10 p-4 text-sm">
        {{ t('fleet.loadFailed') }}
        <button type="button" class="ml-1 font-medium underline underline-offset-4" @click="load">{{ t('fleet.retry') }}</button>
      </div>
      <template v-else>
        <Card class="p-6">
          <h1 class="text-lg font-semibold">{{ t('fleet.none.title') }}</h1>
          <p class="mt-1 max-w-prose text-sm text-muted-foreground">{{ t('fleet.none.body') }}</p>
          <div class="mt-4 flex flex-wrap gap-2">
            <Button as-child><NuxtLink :to="localePath('/docs/providers/run-an-agent')">{{ t('fleet.none.guide') }}</NuxtLink></Button>
            <Button as-child variant="outline"><NuxtLink :to="localePath('/dashboard/settings/token')">{{ t('fleet.none.token') }}</NuxtLink></Button>
          </div>
        </Card>
        <OnboardingChecklist />
      </template>
    </template>
  </div>
</template>
