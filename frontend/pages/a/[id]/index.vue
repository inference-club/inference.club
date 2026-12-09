<script setup lang="ts">
// The page an artifact's link opens: the article, typeset for reading, with
// its live HTML pieces runnable in place or full screen.
import { computed, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { PenLine, Shapes } from 'lucide-vue-next'
import { useArtifacts } from '@/composables/useArtifacts'

const { t } = useI18n()
const route = useRoute()
const id = computed(() => String(route.params.id || ''))
const api = useArtifacts()

// SSR-fetch so link previews get the title and picture.
const { data: art, pending, error, refresh } = await useAsyncData(
  () => `artifact-${id.value}`,
  () => api.get(id.value),
)
// The server render has no session; ask again from the browser for
// members-only and only-me artifacts.
onMounted(() => {
  if (error.value) refresh()
})

const cover = computed(() => art.value?.blocks.find((b) => b.type === 'image' && b.url)?.url)
const byline = computed(() => (art.value?.owner ? t('artifacts.byline', { who: `@${art.value.owner}` }) : ''))

useSeoMeta({
  title: () => (art.value?.title ? `${art.value.title} · inference.club` : 'inference.club'),
  description: () => art.value?.summary || t('artifacts.shareFallback'),
  ogTitle: () => art.value?.title || 'inference.club',
  ogDescription: () => art.value?.summary || t('artifacts.shareFallback'),
  ogSiteName: 'inference.club',
  ogType: 'article',
  ogImage: () => cover.value,
  twitterCard: () => (cover.value ? 'summary_large_image' : 'summary'),
})
</script>

<template>
  <div class="w-full px-4 py-8 sm:px-6 sm:py-12">
    <div v-if="pending" class="mx-auto max-w-3xl space-y-4">
      <div class="h-10 w-2/3 animate-pulse rounded bg-muted" />
      <div class="h-72 animate-pulse rounded-2xl bg-muted" />
    </div>

    <div v-else-if="error || !art" class="py-20 text-center">
      <h1 class="mb-2 text-xl font-semibold">{{ t('artifacts.goneTitle') }}</h1>
      <p class="text-muted-foreground">{{ t('artifacts.goneBody') }}</p>
      <Button as-child variant="outline" class="mt-6">
        <NuxtLink to="/">{{ t('request.sharePage.home') }}</NuxtLink>
      </Button>
    </div>

    <template v-else>
      <div v-if="art.can_edit" class="mx-auto mb-6 flex max-w-3xl justify-end">
        <Button as-child size="sm" variant="outline" class="gap-1.5">
          <NuxtLink :to="`/dashboard/artifacts/${art.public_id}`"><PenLine class="size-4" /> {{ t('artifacts.edit') }}</NuxtLink>
        </Button>
      </div>
      <ArtifactView
        :title="art.title"
        :summary="art.summary"
        :blocks="art.blocks"
        :artifact-id="art.public_id"
        :byline="byline"
      />
      <footer class="mx-auto mt-16 flex max-w-3xl flex-wrap items-center gap-3 border-t pt-6 text-sm text-muted-foreground">
        <Shapes class="size-4" />
        <span class="min-w-0 flex-1">{{ t('artifacts.madeWith') }}</span>
        <Button as-child size="sm">
          <NuxtLink to="/dashboard/artifacts">{{ t('artifacts.makeYourOwn') }}</NuxtLink>
        </Button>
      </footer>
    </template>
  </div>
</template>
