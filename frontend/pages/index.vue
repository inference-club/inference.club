<script setup lang="ts">
import { onMounted, ref, computed } from 'vue'
import { Button } from '@/components/ui/button'
import {
  ArrowRight, ArrowDown, Server, Check, MessageCircle, Code2, Bot, CircleCheck, Hammer, Telescope,
} from 'lucide-vue-next'
import { useAuth } from '@/composables/useAuth'
import { useProviders } from '@/composables/useProviders'
import CodeTabs from '@/components/CodeTabs.vue'
import SceneStage from '@/components/scenes/SceneStage.vue'
import showcase from '~/public/showcase/index.json'
import models from '~/public/scenes/models/index.json'
import speech from '~/public/scenes/speech-peaks.json'

const { t, tm, rt, locale } = useI18n()
const localePath = useLocalePath()
const { isAuthenticated } = useAuth()
const list = (key: string) => (tm(key) as unknown[]).map((m) => rt(m as never))

// Nudge signed-in members who haven't put a model-serving node on the network yet.
const { providers, fetchProviders } = useProviders()
const nodesChecked = ref(false)
onMounted(async () => {
  if (!isAuthenticated.value) return
  await fetchProviders()
  nodesChecked.value = true
})
const needsNode = computed(
  () =>
    isAuthenticated.value &&
    nodesChecked.value &&
    !providers.value.some(p => p.models.some(m => m.is_active)),
)

// Newest posts, in the active locale with English as the fallback.
const { listMerged } = useLocalizedContent()
const { data: posts } = await useAsyncData(
  'home:posts',
  async () => (await listMerged('blog', q => q.order('publishedAt', 'DESC'))).slice(0, 3),
  { watch: [locale] },
)

// Real generations (static files, see scripts/showcase).
type Piece = { id: string; kind: string; title: string; thumb?: string; size?: string; gpu?: string | null }
type Model = { id: string; src: string; wire?: string; image?: string | null; triangles: number; model: string; gpu?: string | null; seconds?: number | null }
const pictures = (showcase.items as Piece[]).filter((p) => p.kind === 'image' && p.thumb)
// The scenes (see frontend/lib/scenes/README.md). Each is loaded on demand.
const loadSignals = () => import('@/lib/scenes/scenes/signals')
const loadExchange = () => import('@/lib/scenes/scenes/exchange')
const loadNetwork = () => import('@/lib/scenes/scenes/network')
// Real things for the signals scene: generated pictures, one generated 3D
// model as a light mesh, and the waveform of the spoken clip. A constant, so
// the scene is not rebuilt on every render.
const mesh = (models.models as Model[])[0]
const signalsOptions = {
  art: pictures.filter((p) => !p.id.startsWith('cover-')).map((p) => `/showcase/${p.thumb}`),
  mesh: mesh ? `/scenes/models/${mesh.src}` : undefined,
  wire: mesh?.wire ? `/scenes/models/${mesh.wire}` : undefined,
  peaks: speech.peaks as number[],
}
// Lane names, top to bottom. The picture lane is named for how pictures are made.
const lanes = ['text', 'diffusion', 'speech', 'music', 'video', 'shape']
// Posters for the room in the home-lab scene: two tall pictures, two wide.
const labArt = ['cathedral-of-compute', 'neon-jellyfish', 'koi-crossing', 'rooftop-8bit'].map((id) => `/showcase/${id}-sm.webp`)
// The exchange scene says where its labels belong; they are drawn here in
// HTML so they stay sharp and translatable. Positions change every frame, so
// they are written straight to the elements rather than through Vue.
const exchangeOptions = {
  art: pictures.filter((p) => !p.id.startsWith('cover-')).map((p) => `/showcase/${p.thumb}`),
  mesh: mesh?.wire ? `/scenes/models/${mesh.wire}` : undefined,
}
const FIXED_LABELS = ['club', 'machine', 'private', 'person', 'agent']
const JOB_LABELS = 9
const labelEls = new Map<string, HTMLElement>()
const setLabelEl = (key: string, el: unknown) => {
  if (el) labelEls.set(key, el as HTMLElement)
  else labelEls.delete(key)
}
const jobKinds = ref<string[]>(Array.from({ length: JOB_LABELS }, () => 'text'))
const onExchangeState = (name: string, value: unknown) => {
  if (name === 'labels') {
    for (const l of value as Array<{ key: string; x: number; y: number; show: boolean }>) {
      const el = labelEls.get(l.key)
      if (!el) continue
      el.style.left = `${(l.x * 100).toFixed(2)}%`
      el.style.top = `${(l.y * 100).toFixed(2)}%`
      el.style.opacity = l.show ? '1' : '0'
    }
  } else if (name === 'kinds') {
    const kinds = value as string[]
    if (kinds.some((k, i) => k !== jobKinds.value[i])) jobKinds.value = [...kinds]
  }
}
const households = ref(1)
const onNetworkState = (name: string, value: unknown) => {
  if (name === 'count') households.value = Number(value)
}

const apiSnippets = [
  {
    label: 'curl',
    lang: 'bash',
    code: `curl https://api.inference.club/v1/images/generations \\
  -H "Authorization: Bearer $INFERENCE_CLUB_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{
    "model": "flux-3-image-klein-fp8",
    "prompt": "a lighthouse in a storm, oil painting",
    "seed": 27015
  }'`,
  },
  {
    label: 'Python',
    lang: 'python',
    code: `from openai import OpenAI

client = OpenAI(
    api_key="ic_xxxxxxxxxxxxxxxxxxxx",
    base_url="https://api.inference.club/v1",
)

resp = client.chat.completions.create(
    model="nvidia/nvidia-nemotron-3.5-lightning-30b-a3b-nvfp4",
    messages=[{"role": "user", "content": "four lines about a porch light"}],
)
print(resp.choices[0].message.content)`,
  },
]

const agentSnippets = [
  {
    label: 'MCP',
    lang: 'json',
    code: `{
  "mcpServers": {
    "inference-club": {
      "type": "http",
      "url": "https://api.inference.club/mcp",
      "headers": { "Authorization": "Bearer ic_xxxxxxxxxxxxxxxxxxxx" }
    }
  }
}`,
  },
  {
    label: 'CLI',
    lang: 'bash',
    code: `# Say what you want; get back what was done.
ic.py do "make a 30 second lo-fi song and share it by link"

# Or call one tool directly.
ic.py tool search_library --query "lighthouse"`,
  },
]

const providerSnippets = [
  {
    label: 'docker',
    lang: 'bash',
    code: `# Already running vLLM, llama.cpp, or Ollama on your GPU?
# Point the agent at it and join the network.

export INFERENCE_CLUB_API_KEY=ic_xxxxxxxxxxxxxxxxxxxx
export OPENAI_BASE_URL=http://localhost:8000/v1
export OPENAI_API_KEY=local-key  # whatever your local server expects

docker run --rm -d --name club-agent --network host \\
  -e INFERENCE_CLUB_API_KEY \\
  -e OPENAI_BASE_URL \\
  -e OPENAI_API_KEY \\
  ghcr.io/inference-club/inference-club-agent:latest`,
  },
  {
    label: 'binary',
    lang: 'bash',
    code: `# Or just run the static binary — no Docker required.

export INFERENCE_CLUB_API_KEY=ic_xxxxxxxxxxxxxxxxxxxx
export OPENAI_BASE_URL=http://localhost:8000/v1
export OPENAI_API_KEY=local-key

./inference-club-agent

# The agent registers, joins the inference.club tailnet,
# advertises the models your local server is serving,
# and starts taking requests. That's it.`,
  },
]

const status = computed(() => [
  { key: 'now', icon: CircleCheck, tone: 'text-emerald-500', items: list('landing.status.nowItems') },
  { key: 'soon', icon: Hammer, tone: 'text-amber-500', items: list('landing.status.soonItems') },
  { key: 'next', icon: Telescope, tone: 'text-sky-500', items: list('landing.status.nextItems') },
])
</script>

<template>
  <div class="relative overflow-x-clip">
    <!-- Hero: a wall of phrases with the headline held in the middle -->
    <section class="relative pt-8 sm:pt-12">
      <div class="pointer-events-none absolute inset-x-0 top-0 -z-10 h-[760px] bg-[radial-gradient(ellipse_at_top,rgba(139,92,246,0.20),transparent_60%)]" />
      <HomePhraseWall :phrases="list('landing.hero.phrases')" :above="2" :rows="5">
        <h1 class="mx-auto max-w-5xl text-[2.4rem] font-bold leading-[1.05] tracking-tight sm:text-6xl md:text-7xl" data-testid="hero-title">
          {{ t('landing.hero.titleLead') }}
          <span class="block bg-gradient-to-r from-violet-500 via-fuchsia-500 to-amber-400 bg-clip-text pb-[0.08em] text-transparent">
            {{ t('landing.hero.titleHighlight') }}
          </span>
        </h1>
      </HomePhraseWall>

      <div class="mx-auto max-w-5xl px-4 text-center sm:px-6 lg:px-8">
        <p class="mx-auto mt-8 max-w-3xl text-base leading-relaxed text-muted-foreground sm:text-xl">
          {{ t('landing.hero.subtitle') }}
        </p>

        <div class="mt-8 flex flex-col justify-center gap-3 sm:flex-row">
          <NuxtLink :to="localePath(isAuthenticated ? '/dashboard' : '/login')">
            <Button size="lg" class="h-12 w-full px-6 text-base shadow-lg shadow-violet-500/20 sm:w-auto">
              {{ isAuthenticated ? t('landing.hero.primaryMember') : t('landing.hero.primary') }}
              <ArrowRight class="ml-2 size-4" />
            </Button>
          </NuxtLink>
          <a href="#home-lab">
            <Button size="lg" variant="outline" class="h-12 w-full px-6 text-base sm:w-auto">
              {{ t('landing.hero.secondary') }} <ArrowDown class="ml-2 size-4" />
            </Button>
          </a>
        </div>

        <ul class="mt-6 flex flex-wrap justify-center gap-x-5 gap-y-1.5 text-sm text-muted-foreground">
          <li v-for="p in list('landing.hero.points')" :key="p" class="inline-flex items-center gap-1.5">
            <Check class="size-3.5 text-emerald-500" /> {{ p }}
          </li>
        </ul>

        <NuxtLink
          v-if="needsNode"
          :to="localePath('/dashboard')"
          class="mt-6 inline-flex max-w-full items-center gap-2 rounded-full border border-primary/30 bg-primary/[0.06] px-4 py-1.5 text-sm transition-colors hover:bg-primary/10"
        >
          <Server class="size-4 shrink-0 text-primary" />
          <span class="min-w-0 truncate">{{ t('home.needsNode') }}</span>
          <ArrowRight class="size-3.5 shrink-0" />
        </NuxtLink>
      </div>
    </section>

    <!-- The home lab -->
    <HomeSceneSection
      id="home-lab"
      :eyebrow="t('landing.lab.eyebrow')"
      :title="t('landing.lab.title')"
      :body="t('landing.lab.body')"
    >
      <HomeLab :art="labArt" :figurine="mesh ? `/scenes/models/${mesh.src}` : undefined" class="h-[24rem] rounded-3xl border sm:h-[40rem]" />
      <template #notes>
        <ul class="grid gap-x-6 gap-y-2 text-sm text-muted-foreground sm:grid-cols-3 *:min-w-0">
          <li v-for="p in list('landing.lab.points')" :key="p" class="flex items-start gap-2">
            <Check class="mt-0.5 size-4 shrink-0 text-emerald-500" /> <span>{{ p }}</span>
          </li>
        </ul>
      </template>
    </HomeSceneSection>

    <!-- Made here -->
    <HomeShowcaseGallery />

    <!-- Picked by staff: renders nothing when nothing is featured. -->
    <FeaturedShowcase />

    <!-- Every kind of signal -->
    <HomeSceneSection
      id="signals"
      :eyebrow="t('landing.scenes.signals.eyebrow')"
      :title="t('landing.scenes.signals.title')"
      :body="t('landing.scenes.signals.body')"
    >
      <SceneStage
        :load="loadSignals"
        :options="signalsOptions"
        :label="t('landing.scenes.signals.label')"
        class="h-[34rem] rounded-3xl border sm:h-[36rem]"
      >
        <template #overlay>
          <!-- Lane names sit in HTML so they stay sharp and translatable. Six
               equal rows match the scene's six evenly spaced lanes. -->
          <ul class="absolute inset-y-0 left-0 grid grid-rows-6 pl-4 sm:pl-6">
            <li v-for="lane in lanes" :key="lane" class="flex items-start pt-2">
              <span class="rounded-full bg-[var(--scene-ground)]/70 px-2 py-0.5 font-mono text-[11px] uppercase tracking-wider backdrop-blur-sm">
                {{ t(`landing.kinds.${lane}`) }}
              </span>
            </li>
          </ul>
          <div class="absolute inset-y-0 left-0 w-10 bg-gradient-to-r from-[var(--scene-ground)] to-transparent sm:w-20" />
          <div class="absolute inset-y-0 right-0 w-10 bg-gradient-to-l from-[var(--scene-ground)] to-transparent sm:w-20" />
        </template>
      </SceneStage>
    </HomeSceneSection>

    <!-- Diffusion, step by step -->
    <HomeSceneSection
      :eyebrow="t('landing.scenes.diffusion.eyebrow')"
      :title="t('landing.scenes.diffusion.title')"
      :body="t('landing.scenes.diffusion.body')"
    >
      <HomeDiffusionDemo />
    </HomeSceneSection>

    <!-- Watch a model choose its words -->
    <HomeSceneSection
      :eyebrow="t('landing.scenes.thinking.eyebrow')"
      :title="t('landing.scenes.thinking.title')"
      :body="t('landing.scenes.thinking.body')"
    >
      <HomeTokenProbabilities />
    </HomeSceneSection>

    <!-- People and agents ask; machines answer -->
    <HomeSceneSection
      :eyebrow="t('landing.scenes.exchange.eyebrow')"
      :title="t('landing.scenes.exchange.title')"
      :body="t('landing.scenes.exchange.body')"
    >
      <SceneStage
        :load="loadExchange"
        :options="exchangeOptions"
        :label="t('landing.scenes.exchange.label')"
        class="aspect-square max-h-[44rem] w-full rounded-3xl border sm:aspect-[16/10]"
        @state="onExchangeState"
      >
        <template #overlay>
          <span
            v-for="key in FIXED_LABELS"
            :key="key"
            :ref="(el) => setLabelEl(key, el)"
            class="scene-label rounded-full bg-[var(--scene-ground)]/75 px-2.5 py-1 text-[11px] font-medium backdrop-blur-sm sm:text-xs"
            :class="key === 'club' ? 'font-semibold sm:text-sm' : ''"
          >{{ key === 'club' ? 'inference.club' : t(`landing.scenes.exchange.${key}`) }}</span>
          <span
            v-for="j in JOB_LABELS"
            :key="`job${j - 1}`"
            :ref="(el) => setLabelEl(`job${j - 1}`, el)"
            class="scene-label is-moving font-mono text-[10px] uppercase tracking-wider sm:text-[11px]"
          >{{ t(`landing.kinds.${jobKinds[j - 1] === 'image' ? 'image' : jobKinds[j - 1]}`) }}</span>
        </template>
      </SceneStage>
    </HomeSceneSection>

    <!-- Three ways in -->
    <section class="px-4 py-16 sm:px-6 sm:py-24 lg:px-8">
      <div class="mx-auto max-w-6xl">
        <div class="mb-10 max-w-2xl">
          <p class="mb-3 font-mono text-xs uppercase tracking-wider text-muted-foreground">{{ t('landing.ways.eyebrow') }}</p>
          <h2 class="text-3xl font-bold tracking-tight sm:text-5xl">{{ t('landing.ways.title') }}</h2>
        </div>
        <div class="grid gap-5 lg:grid-cols-3 *:min-w-0">
          <article class="flex flex-col rounded-2xl border bg-card p-5 sm:p-6">
            <span class="mb-4 flex size-10 items-center justify-center rounded-xl bg-fuchsia-500/10 text-fuchsia-500"><MessageCircle class="size-5" /></span>
            <h3 class="text-xl font-semibold">{{ t('landing.ways.ask.title') }}</h3>
            <p class="mt-2 text-sm leading-relaxed text-muted-foreground">{{ t('landing.ways.ask.body') }}</p>
            <p class="mt-4 rounded-xl rounded-bl-sm bg-primary px-4 py-3 text-sm text-primary-foreground">
              {{ t('landing.ways.ask.example') }}
            </p>
          </article>
          <article class="flex flex-col rounded-2xl border bg-card p-5 sm:p-6">
            <span class="mb-4 flex size-10 items-center justify-center rounded-xl bg-sky-500/10 text-sky-500"><Code2 class="size-5" /></span>
            <h3 class="text-xl font-semibold">{{ t('landing.ways.api.title') }}</h3>
            <p class="mt-2 text-sm leading-relaxed text-muted-foreground">{{ t('landing.ways.api.body') }}</p>
            <div class="mt-4 min-w-0"><CodeTabs :snippets="apiSnippets" /></div>
          </article>
          <article class="flex flex-col rounded-2xl border bg-card p-5 sm:p-6">
            <span class="mb-4 flex size-10 items-center justify-center rounded-xl bg-emerald-500/10 text-emerald-500"><Bot class="size-5" /></span>
            <h3 class="text-xl font-semibold">{{ t('landing.ways.agent.title') }}</h3>
            <p class="mt-2 text-sm leading-relaxed text-muted-foreground">{{ t('landing.ways.agent.body') }}</p>
            <div class="mt-4 min-w-0"><CodeTabs :snippets="agentSnippets" /></div>
          </article>
        </div>
      </div>
    </section>

    <!-- A network that grows -->
    <HomeSceneSection
      :eyebrow="t('landing.scenes.network.eyebrow')"
      :title="t('landing.scenes.network.title')"
      :body="t('landing.scenes.network.body')"
    >
      <SceneStage
        :load="loadNetwork"
        :label="t('landing.scenes.network.label')"
        class="h-[26rem] rounded-3xl border sm:h-[34rem]"
        @state="onNetworkState"
      >
        <template #overlay>
          <p class="absolute left-4 top-4 sm:left-6 sm:top-6">
            <span class="block text-4xl font-bold tabular-nums sm:text-6xl" data-testid="network-count">{{ households }}</span>
            <span class="font-mono text-[11px] uppercase tracking-wider opacity-70">{{ t('landing.scenes.network.count', households) }}</span>
          </p>
          <p class="absolute bottom-3 right-4 text-[11px] opacity-60 sm:right-6">{{ t('landing.scenes.network.note') }}</p>
        </template>
      </SceneStage>
    </HomeSceneSection>

    <!-- Bring a GPU -->
    <section class="border-y bg-muted/20 px-4 py-16 sm:px-6 sm:py-24 lg:px-8">
      <div class="mx-auto grid max-w-6xl items-center gap-10 lg:grid-cols-2 *:min-w-0">
        <div>
          <p class="mb-3 font-mono text-xs uppercase tracking-wider text-muted-foreground">{{ t('landing.host.eyebrow') }}</p>
          <h2 class="text-3xl font-bold tracking-tight sm:text-4xl">{{ t('landing.host.title') }}</h2>
          <p class="mt-4 leading-relaxed text-muted-foreground">{{ t('landing.host.body') }}</p>
          <ul class="mt-5 space-y-2 text-sm">
            <li v-for="p in list('landing.host.points')" :key="p" class="flex items-start gap-2">
              <Check class="mt-0.5 size-4 shrink-0 text-emerald-500" /> <span>{{ p }}</span>
            </li>
          </ul>
          <NuxtLink :to="localePath('/docs/providers/run-an-agent')" class="mt-6 inline-block">
            <Button variant="outline" class="gap-2">{{ t('landing.host.cta') }} <ArrowRight class="size-4" /></Button>
          </NuxtLink>
        </div>
        <CodeTabs :snippets="providerSnippets" />
      </div>
    </section>

    <!-- Where it stands -->
    <section class="px-4 py-16 sm:px-6 sm:py-24 lg:px-8" data-testid="status">
      <div class="mx-auto max-w-6xl">
        <div class="mb-10 max-w-2xl">
          <p class="mb-3 font-mono text-xs uppercase tracking-wider text-muted-foreground">{{ t('landing.status.eyebrow') }}</p>
          <h2 class="text-3xl font-bold tracking-tight sm:text-4xl">{{ t('landing.status.title') }}</h2>
        </div>
        <div class="grid gap-5 md:grid-cols-3 *:min-w-0">
          <article v-for="col in status" :key="col.key" class="rounded-2xl border bg-card p-5 sm:p-6">
            <h3 class="mb-4 flex items-center gap-2 font-semibold">
              <component :is="col.icon" class="size-5" :class="col.tone" /> {{ t(`landing.status.${col.key}`) }}
            </h3>
            <ul class="space-y-2.5 text-sm text-muted-foreground">
              <li v-for="item in col.items" :key="item" class="flex items-start gap-2">
                <span class="mt-2 size-1 shrink-0 rounded-full bg-current" /> <span>{{ item }}</span>
              </li>
            </ul>
          </article>
        </div>
      </div>
    </section>

    <!-- From the blog -->
    <section v-if="posts?.length" class="border-t px-4 py-16 sm:px-6 sm:py-20 lg:px-8">
      <div class="mx-auto max-w-6xl">
        <div class="mb-8 flex items-end justify-between gap-4">
          <h2 class="text-2xl font-bold tracking-tight sm:text-3xl">{{ t('landing.blog.title') }}</h2>
          <NuxtLink :to="localePath('/blog')" class="inline-flex shrink-0 items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
            {{ t('common.allPosts') }} <ArrowRight class="size-3.5" />
          </NuxtLink>
        </div>
        <div class="grid gap-5 md:grid-cols-3 *:min-w-0">
          <NuxtLink
            v-for="post in posts"
            :key="post.path"
            :to="localePath(post.path)"
            class="group flex flex-col overflow-hidden rounded-2xl border bg-card transition-all hover:border-primary/40 hover:shadow-lg"
          >
            <div class="relative aspect-[16/10] overflow-hidden bg-muted">
              <img
                v-if="post.image"
                :src="post.image"
                :alt="post.title"
                loading="lazy"
                class="absolute inset-0 size-full object-cover transition-transform duration-500 group-hover:scale-[1.03]"
              >
              <div v-else class="absolute inset-0 bg-gradient-to-br from-violet-500/30 via-fuchsia-500/20 to-cyan-500/30" />
            </div>
            <div class="flex flex-1 flex-col p-5">
              <h3 class="font-semibold tracking-tight group-hover:text-primary">{{ post.title }}</h3>
              <p v-if="post.description" class="mt-2 line-clamp-3 text-sm text-muted-foreground">{{ post.description }}</p>
              <span class="mt-auto inline-flex items-center gap-1 pt-4 text-sm font-medium text-primary">
                {{ t('common.readArticle') }} <ArrowRight class="size-4" />
              </span>
            </div>
          </NuxtLink>
        </div>
      </div>
    </section>

    <!-- Final call -->
    <section class="relative overflow-hidden border-t px-4 py-20 sm:px-6 sm:py-28 lg:px-8">
      <div class="pointer-events-none absolute inset-0 -z-10 bg-[radial-gradient(ellipse_at_bottom,rgba(217,70,239,0.16),transparent_60%)]" />
      <div class="mx-auto max-w-2xl text-center">
        <h2 class="text-4xl font-bold tracking-tight sm:text-5xl">{{ t('landing.cta.title') }}</h2>
        <p class="mt-4 text-muted-foreground">{{ t('landing.cta.body') }}</p>
        <div class="mt-8 flex flex-col justify-center gap-3 sm:flex-row">
          <NuxtLink :to="localePath(isAuthenticated ? '/dashboard' : '/login')">
            <Button size="lg" class="h-12 w-full px-6 text-base sm:w-auto">
              {{ isAuthenticated ? t('landing.hero.primaryMember') : t('landing.cta.primary') }} <ArrowRight class="ml-2 size-4" />
            </Button>
          </NuxtLink>
          <NuxtLink :to="localePath('/docs')">
            <Button size="lg" variant="outline" class="h-12 w-full px-6 text-base sm:w-auto">{{ t('landing.cta.secondary') }}</Button>
          </NuxtLink>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
/* A label pinned to a point in a scene: centred on it, and a little above. */
.scene-label {
  position: absolute;
  left: 0;
  top: 0;
  opacity: 0;
  white-space: nowrap;
  transform: translate(-50%, -100%);
  transition: opacity 0.25s;
}
.scene-label.is-moving {
  transform: translate(-50%, -190%);
  text-shadow: 0 1px 6px var(--scene-ground), 0 0 2px var(--scene-ground);
}
</style>
