<script setup lang="ts">
// Artifacts: articles made with the club's models — prose, generated images
// and video, and live HTML pieces that go full screen. This page lists yours
// and starts new ones.
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { toast } from 'vue-sonner'
import { Code2, Film, Image as ImageIcon, Loader2, Music, Plus, Shapes, Type } from 'lucide-vue-next'
import { errorText, useArtifacts, type ArtifactCard } from '@/composables/useArtifacts'
import { formatRelative } from '@/utils/inference'

definePageMeta({ layout: 'app', requireAuth: true, gateTitleKey: 'dashboard.items.artifacts' })
const { t } = useI18n()
useHead({ title: () => `${t('artifacts.title')} · inference.club` })
const router = useRouter()
const api = useArtifacts()
const items = ref<ArtifactCard[]>([])
const loading = ref(true)
const creating = ref(false)

const KIND_ICONS: Record<string, typeof Type> = { text: Type, image: ImageIcon, video: Film, audio: Music, html: Code2 }
const IDEAS = ['solar', 'svg', 'explainer', 'music'] as const

onMounted(async () => {
  try {
    items.value = await api.list()
  } catch {
    /* empty list is fine */
  } finally {
    loading.value = false
  }
})

const create = async (idea?: (typeof IDEAS)[number]) => {
  if (creating.value) return
  creating.value = true
  try {
    const a = await api.create({ title: '', blocks: [] })
    await router.push({
      path: `/dashboard/artifacts/${a.public_id}`,
      query: idea ? { brief: t(`artifacts.ideas.${idea}.brief`) } : {},
    })
  } catch (e) {
    toast.error(errorText(e, t('artifacts.createFailed')))
  } finally {
    creating.value = false
  }
}
</script>

<template>
  <div class="mx-auto w-full max-w-5xl px-3 py-6 sm:px-6 sm:py-10">
    <header class="mb-6 flex flex-wrap items-end gap-4">
      <div class="min-w-0 basis-full sm:basis-0 sm:flex-1">
        <h1 class="flex items-center gap-2 text-2xl font-bold tracking-tight sm:text-3xl">
          <Shapes class="size-7 shrink-0 text-primary" /> {{ t('artifacts.title') }}
        </h1>
        <p class="mt-2 max-w-2xl text-muted-foreground">{{ t('artifacts.subtitle') }}</p>
      </div>
      <Button class="gap-1.5" :disabled="creating" data-testid="artifact-new" @click="create()">
        <Loader2 v-if="creating" class="size-4 animate-spin" />
        <Plus v-else class="size-4" />
        {{ t('artifacts.new') }}
      </Button>
    </header>

    <!-- Starters -->
    <section class="mb-8">
      <h2 class="mb-3 text-sm font-medium text-muted-foreground">{{ t('artifacts.ideasTitle') }}</h2>
      <div class="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <button
          v-for="idea in IDEAS"
          :key="idea"
          type="button"
          class="min-w-0 rounded-xl border bg-card p-3 text-left text-sm shadow-sm transition-colors hover:bg-muted/50 disabled:opacity-60"
          :disabled="creating"
          @click="create(idea)"
        >
          <span class="block font-medium">{{ t(`artifacts.ideas.${idea}.title`) }}</span>
          <span class="mt-1 line-clamp-2 block text-muted-foreground">{{ t(`artifacts.ideas.${idea}.brief`) }}</span>
        </button>
      </div>
    </section>

    <h2 class="mb-3 text-lg font-semibold">{{ t('artifacts.yours') }}</h2>
    <div v-if="loading" class="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
      <div v-for="n in 3" :key="n" class="h-56 animate-pulse rounded-2xl bg-muted" />
    </div>
    <p v-else-if="!items.length" class="rounded-2xl border border-dashed px-4 py-10 text-center text-sm text-muted-foreground">
      {{ t('artifacts.empty') }}
    </p>
    <div v-else class="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
      <NuxtLink
        v-for="a in items"
        :key="a.public_id"
        :to="`/dashboard/artifacts/${a.public_id}`"
        class="group min-w-0 overflow-hidden rounded-2xl border bg-card shadow-sm transition-colors hover:border-primary/40"
        data-testid="artifact-card"
      >
        <div class="aspect-video overflow-hidden bg-muted">
          <img v-if="a.cover_url" :src="thumb(a.cover_url, 640)" alt="" class="h-full w-full object-cover transition-transform group-hover:scale-[1.02]" loading="lazy">
          <div v-else class="flex h-full items-center justify-center bg-gradient-to-br from-primary/15 via-muted to-muted">
            <Shapes class="size-8 text-muted-foreground/60" />
          </div>
        </div>
        <div class="space-y-1.5 p-3">
          <p class="truncate font-medium">{{ a.title || t('artifacts.untitled') }}</p>
          <p v-if="a.summary" class="line-clamp-2 text-sm text-muted-foreground">{{ a.summary }}</p>
          <div class="flex items-center gap-2 text-xs text-muted-foreground">
            <span class="flex items-center gap-1">
              <component :is="KIND_ICONS[k]" v-for="k in a.kinds" :key="k" class="size-3.5" />
            </span>
            <VisibilityBadge :visibility="a.visibility" icon-only />
            <span class="ml-auto shrink-0">{{ formatRelative(a.modified_on) }}</span>
          </div>
        </div>
      </NuxtLink>
    </div>
  </div>
</template>
